"""v1.1 Structural Entry Band (R1), Structural SL (R2 + I3), and Dynamic TP (R3)."""
from __future__ import annotations

from typing import Any

from engine.indicators.order_blocks import OrderBlock
from engine.indicators.sr_detector import PivotPoint, SRZone
from engine.strategies.risk_manager import TradePlan, get_idx_tick_size, round_market_price


def compute_idx_cost_pct(price: float, fees_cfg: dict[str, Any]) -> float:
    """I3: Round-trip IDX cost in % of price (buy + sell fee + 2 * slippage ticks)."""
    if price <= 0:
        return 0.0
    buy_fee = float(fees_cfg.get("idx_buy_fee_pct", 0.15))
    sell_fee = float(fees_cfg.get("idx_sell_fee_pct", 0.25))
    slip_ticks = float(fees_cfg.get("idx_slippage_ticks", 1))
    tick = get_idx_tick_size(price)
    return buy_fee + sell_fee + (2.0 * slip_ticks * tick / price) * 100.0


def compute_round_trip_cost_per_unit(
    market: str, entry_price: float, fees_cfg: dict[str, Any]
) -> float:
    """Computes round-trip fee + slippage in price units (consistent with compute_round_trip_fees_r)."""
    if entry_price <= 0:
        return 0.0
    if market == "crypto":
        taker = float(fees_cfg.get("crypto_perp_taker_pct", 0.05))
        slip = float(fees_cfg.get("crypto_slippage_pct", 0.02))
        return entry_price * (2.0 * (taker + slip) / 100.0)
    return entry_price * (compute_idx_cost_pct(entry_price, fees_cfg) / 100.0)


def build_trade_plan_v11(
    *,
    market: str,
    direction: str,
    close_trigger: float,
    atr_exec: float,
    zone_low: float,
    zone_high: float,
    params: dict[str, Any],
    strategy_type: str,
    tick_size: float | None = None,
    ob_low: float | None = None,
    ob_high: float | None = None,
    fib_invalidation: float | None = None,
    breakout_sl_anchor: float | None = None,
    opposing_sr_zones: list[SRZone] | None = None,
    opposing_obs: list[OrderBlock] | None = None,
    opposing_pivots: list[PivotPoint] | None = None,
    major_zones: list[SRZone] | None = None,
    entry_mode_override: str | None = None,
) -> tuple[TradePlan | None, dict[str, Any]]:
    """
    Builds a v1.1 TradePlan following PLAN_V1.1 §6.4 (R1–R3), B1, B3, and I3.
    Never clamps SL or TP to force an invalid setup to pass.
    Returns (TradePlan | None, metadata_dict).
    """
    meta: dict[str, Any] = {"reject_reason": None}
    if close_trigger <= 0 or atr_exec <= 0:
        meta["reject_reason"] = "invalid_price_or_atr"
        return None, meta
    if market == "idx" and direction != "LONG":
        meta["reject_reason"] = "idx_long_only"
        return None, meta

    general_cfg = params.get("general", {})
    strat_cfg = params.get("strategies", {}).get(strategy_type, {})
    fees_cfg = params.get("fees", {})
    entry_cfg = params.get("entry", {})
    sl_cfg = params.get("sl", {})
    tp_cfg = params.get("tp", {})

    entry_mode = entry_mode_override or str(entry_cfg.get("mode", "close_band"))
    band_atr = float(entry_cfg.get("band_atr", 0.5))
    sl_buf_mult = float(general_cfg.get("sl_buffer_atr_mult", 0.50))
    min_rr_tp1 = float(general_cfg.get("min_rr_tp1", 1.5))
    min_rr_tp1_net = float(general_cfg.get("min_rr_tp1_net", 1.15))
    min_sl_ticks = int(general_cfg.get("min_sl_ticks", 2))
    idx_sl_cost_mult = float(general_cfg.get("idx_min_sl_cost_multiple", 3.0))

    sl_min_pct = float(strat_cfg.get("sl_pct_min", 0.8))
    sl_max_pct = float(strat_cfg.get("sl_pct_max", 8.0))
    include_fib_inv = bool(sl_cfg.get("include_fib_invalidation", False))

    dynamic_tp = bool(tp_cfg.get("dynamic_enabled", True))
    front_run_atr = float(tp_cfg.get("front_run_atr", 0.25))
    tp1_max_r = float(tp_cfg.get("tp1_max_r", 2.0))
    min_gap_r = float(tp_cfg.get("min_gap_r", 0.5))
    tp2_fallback_r = float(tp_cfg.get("tp2_fallback_r", 2.5))
    tp3_fallback_r = float(tp_cfg.get("tp3_fallback_r", 4.0))
    tp3_cap_r = float(tp_cfg.get("tp3_cap_r", 5.0))

    sr_list = opposing_sr_zones or []
    ob_list = opposing_obs or []
    piv_list = opposing_pivots or []
    maj_list = major_zones if major_zones is not None else [z for z in sr_list if z.is_major]

    if direction == "LONG":
        # R1: Entry band
        if entry_mode == "zone_limit":
            raw_e_max = min(close_trigger, zone_high)
        else:
            raw_e_max = close_trigger
        raw_e_min = max(zone_low, raw_e_max - band_atr * atr_exec)
        if raw_e_min > raw_e_max:
            raw_e_min = raw_e_max

        # R2: Structural SL anchor (never clamp)
        if breakout_sl_anchor is not None:
            anchor = breakout_sl_anchor
        else:
            anchor = zone_low
            if ob_low is not None:
                anchor = min(anchor, ob_low)
            if include_fib_inv and fib_invalidation is not None:
                anchor = min(anchor, fib_invalidation)
        raw_sl = anchor - sl_buf_mult * atr_exec
        if raw_sl >= raw_e_min or raw_sl <= 0:
            meta["reject_reason"] = "sl_above_entry_or_nonpositive"
            return None, meta

        e_min = round_market_price(raw_e_min, market, "up", tick_size)
        e_max = round_market_price(raw_e_max, market, "down", tick_size)
        if e_min > e_max:
            e_min = e_max
        sl = round_market_price(raw_sl, market, "down", tick_size)

        r_unit = e_max - sl
        if r_unit <= 0:
            meta["reject_reason"] = "nonpositive_r"
            return None, meta
        sl_pct = (r_unit / e_max) * 100.0
        eff_min_sl_pct = sl_min_pct
        if market == "idx":
            idx_cost_pct = compute_idx_cost_pct(e_max, fees_cfg)
            eff_min_sl_pct = max(sl_min_pct, idx_sl_cost_mult * idx_cost_pct)
            meta["idx_cost_pct"] = round(idx_cost_pct, 4)
            meta["idx_min_sl_pct"] = round(eff_min_sl_pct, 4)
        if not (eff_min_sl_pct <= sl_pct <= sl_max_pct):
            meta["reject_reason"] = f"sl_pct_out_of_bounds({sl_pct:.2f}%)"
            return None, meta

        eff_tick = get_idx_tick_size(sl) if market == "idx" else (tick_size or 0.0)
        if eff_tick > 0 and r_unit < min_sl_ticks * eff_tick - 1e-12:
            meta["reject_reason"] = "sl_below_min_ticks"
            return None, meta

        # B3 / V1: Reject if price is inside Major Resistance or Major Resistance blocks min_rr_tp1
        for z in maj_list:
            if z.is_major and z.kind == "RESISTANCE" and z.low <= e_max < z.high:
                meta["reject_reason"] = "v1_inside_major_resistance"
                return None, meta

        # R3: Collect opposing target levels strictly above E_max with front-run buffer
        raw_targets: list[tuple[float, bool]] = []  # (front_run_level, is_major)
        for z in sr_list:
            if z.kind == "RESISTANCE" and z.low > e_max:
                raw_targets.append((z.low - front_run_atr * atr_exec, bool(z.is_major)))
        for ob in ob_list:
            if ob.direction == "SHORT" and ob.low > e_max:
                raw_targets.append((ob.low - front_run_atr * atr_exec, False))
        for p in piv_list:
            if p.kind == "HIGH" and p.price > e_max:
                raw_targets.append((p.price - front_run_atr * atr_exec, False))

        valid_targets = sorted([(t, is_maj) for t, is_maj in raw_targets if t > e_max], key=lambda x: x[0])
        headroom_known = bool(valid_targets)
        headroom_r = ((valid_targets[0][0] - e_max) / r_unit) if valid_targets else float("inf")

        tp1_tick_est = get_idx_tick_size(e_max + min_rr_tp1 * r_unit) if market == "idx" else (tick_size or 0.0)
        rr_tol = (tp1_tick_est / r_unit) if tp1_tick_est > 0 else 0.0

        if dynamic_tp:
            if valid_targets:
                l1 = valid_targets[0][0]
                if l1 < e_max + (min_rr_tp1 - rr_tol) * r_unit - 1e-9:
                    meta["reject_reason"] = f"r3_insufficient_headroom({headroom_r:.2f}R)"
                    return None, meta
                raw_tp1 = max(e_max + 1.5 * r_unit, min(l1, e_max + tp1_max_r * r_unit))
            else:
                raw_tp1 = e_max + 1.5 * r_unit

            tp2_candidates = [t for t, _ in valid_targets if t >= raw_tp1 + min_gap_r * r_unit - 1e-9]
            raw_tp2 = tp2_candidates[0] if tp2_candidates else max(e_max + tp2_fallback_r * r_unit, raw_tp1 + min_gap_r * r_unit)

            tp3_major = [t for t, is_maj in valid_targets if is_maj and t >= raw_tp2 + min_gap_r * r_unit - 1e-9]
            raw_tp3 = tp3_major[0] if tp3_major else max(e_max + tp3_fallback_r * r_unit, raw_tp2 + min_gap_r * r_unit)
            raw_tp3 = min(raw_tp3, e_max + tp3_cap_r * r_unit)
        else:
            # Fixed TP mode for U2 run g ablation
            if valid_targets and valid_targets[0][0] < e_max + (min_rr_tp1 - rr_tol) * r_unit - 1e-9:
                meta["reject_reason"] = f"r3_insufficient_headroom({headroom_r:.2f}R)"
                return None, meta
            raw_tp1 = e_max + 1.5 * r_unit
            raw_tp2 = e_max + tp2_fallback_r * r_unit
            raw_tp3 = e_max + tp3_fallback_r * r_unit

        tp1 = round_market_price(raw_tp1, market, "down", tick_size)
        tp2 = round_market_price(raw_tp2, market, "down", tick_size)
        tp3 = round_market_price(raw_tp3, market, "down", tick_size)
        initial_rr = (tp1 - e_max) / r_unit
        tp1_tick = get_idx_tick_size(tp1) if market == "idx" else (tick_size or 0.0)
        rr_tol_final = (tp1_tick / r_unit) if tp1_tick > 0 else 0.0
        if initial_rr < min_rr_tp1 - rr_tol_final - 1e-9 or not (tp1 < tp2 < tp3):
            meta["reject_reason"] = "tp_rounding_or_order_failed"
            return None, meta

        cost_unit = compute_round_trip_cost_per_unit(market, e_max, fees_cfg)
        rr_net = (tp1 - e_max - cost_unit) / r_unit
        if rr_net < min_rr_tp1_net - 1e-9:
            meta["reject_reason"] = f"r3_rr_net_below_min({rr_net:.2f})"
            return None, meta

    else:  # SHORT (Crypto only)
        if entry_mode == "zone_limit":
            raw_e_min = max(close_trigger, zone_low)
        else:
            raw_e_min = close_trigger
        raw_e_max = min(zone_high, raw_e_min + band_atr * atr_exec)
        if raw_e_max < raw_e_min:
            raw_e_max = raw_e_min

        if breakout_sl_anchor is not None:
            anchor = breakout_sl_anchor
        else:
            anchor = zone_high
            if ob_high is not None:
                anchor = max(anchor, ob_high)
            if include_fib_inv and fib_invalidation is not None:
                anchor = max(anchor, fib_invalidation)
        raw_sl = anchor + sl_buf_mult * atr_exec
        if raw_sl <= raw_e_max:
            meta["reject_reason"] = "sl_below_entry"
            return None, meta

        e_min = round_market_price(raw_e_min, market, "up", tick_size)
        e_max = round_market_price(raw_e_max, market, "down", tick_size)
        if e_min > e_max:
            e_max = e_min
        sl = round_market_price(raw_sl, market, "up", tick_size)

        r_unit = sl - e_min
        if r_unit <= 0:
            meta["reject_reason"] = "nonpositive_r"
            return None, meta
        sl_pct = (r_unit / e_min) * 100.0
        if not (sl_min_pct <= sl_pct <= sl_max_pct):
            meta["reject_reason"] = f"sl_pct_out_of_bounds({sl_pct:.2f}%)"
            return None, meta

        eff_tick = tick_size or 0.0
        if eff_tick > 0 and r_unit < min_sl_ticks * eff_tick - 1e-12:
            meta["reject_reason"] = "sl_below_min_ticks"
            return None, meta

        for z in maj_list:
            if z.is_major and z.kind == "SUPPORT" and z.low < e_min <= z.high:
                meta["reject_reason"] = "v1_inside_major_support"
                return None, meta

        raw_targets = []
        for z in sr_list:
            if z.kind == "SUPPORT" and z.high < e_min:
                raw_targets.append((z.high + front_run_atr * atr_exec, bool(z.is_major)))
        for ob in ob_list:
            if ob.direction == "LONG" and ob.high < e_min:
                raw_targets.append((ob.high + front_run_atr * atr_exec, False))
        for p in piv_list:
            if p.kind == "LOW" and p.price < e_min:
                raw_targets.append((p.price + front_run_atr * atr_exec, False))

        valid_targets = sorted([(t, is_maj) for t, is_maj in raw_targets if 0 < t < e_min], key=lambda x: x[0], reverse=True)
        headroom_known = bool(valid_targets)
        headroom_r = ((e_min - valid_targets[0][0]) / r_unit) if valid_targets else float("inf")
        rr_tol = (eff_tick / r_unit) if eff_tick > 0 else 0.0

        if dynamic_tp:
            if valid_targets:
                l1 = valid_targets[0][0]
                if l1 > e_min - (min_rr_tp1 - rr_tol) * r_unit + 1e-9:
                    meta["reject_reason"] = f"r3_insufficient_headroom({headroom_r:.2f}R)"
                    return None, meta
                raw_tp1 = min(e_min - 1.5 * r_unit, max(l1, e_min - tp1_max_r * r_unit))
            else:
                raw_tp1 = e_min - 1.5 * r_unit

            tp2_candidates = [t for t, _ in valid_targets if t <= raw_tp1 - min_gap_r * r_unit + 1e-9]
            raw_tp2 = tp2_candidates[0] if tp2_candidates else min(e_min - tp2_fallback_r * r_unit, raw_tp1 - min_gap_r * r_unit)

            tp3_major = [t for t, is_maj in valid_targets if is_maj and t <= raw_tp2 - min_gap_r * r_unit + 1e-9]
            raw_tp3 = tp3_major[0] if tp3_major else min(e_min - tp3_fallback_r * r_unit, raw_tp2 - min_gap_r * r_unit)
            raw_tp3 = max(raw_tp3, e_min - tp3_cap_r * r_unit)
        else:
            if valid_targets and valid_targets[0][0] > e_min - (min_rr_tp1 - rr_tol) * r_unit + 1e-9:
                meta["reject_reason"] = f"r3_insufficient_headroom({headroom_r:.2f}R)"
                return None, meta
            raw_tp1 = e_min - 1.5 * r_unit
            raw_tp2 = e_min - tp2_fallback_r * r_unit
            raw_tp3 = e_min - tp3_fallback_r * r_unit

        if raw_tp3 <= 0:
            meta["reject_reason"] = "nonpositive_tp3"
            return None, meta

        tp1 = round_market_price(raw_tp1, market, "up", tick_size)
        tp2 = round_market_price(raw_tp2, market, "up", tick_size)
        tp3 = round_market_price(raw_tp3, market, "up", tick_size)
        initial_rr = (e_min - tp1) / r_unit
        if initial_rr < min_rr_tp1 - rr_tol - 1e-9 or not (tp1 > tp2 > tp3 > 0):
            meta["reject_reason"] = "tp_rounding_or_order_failed"
            return None, meta

        cost_unit = compute_round_trip_cost_per_unit(market, e_min, fees_cfg)
        rr_net = (e_min - tp1 - cost_unit) / r_unit
        if rr_net < min_rr_tp1_net - 1e-9:
            meta["reject_reason"] = f"r3_rr_net_below_min({rr_net:.2f})"
            return None, meta

    meta.update(
        {
            "entry_mode": entry_mode,
            "sl_anchor": round(anchor, 8),
            "headroom_r": round(headroom_r, 4) if headroom_r != float("inf") else None,
            "headroom_known": headroom_known,
            "rr_net": round(rr_net, 4),
            "fees_r": round(cost_unit / r_unit, 4),
            "targets": [round(t, 8) for t, _ in valid_targets[:5]],
        }
    )
    plan = TradePlan(
        signal_close_price=round(close_trigger, 8),
        entry_min=e_min,
        entry_max=e_max,
        stop_loss=sl,
        tp1=tp1,
        tp2=tp2,
        tp3=tp3,
        risk_r=round(r_unit, 8),
        initial_rr=round(initial_rr, 2),
        sl_distance_pct=round(sl_pct, 2),
        headroom_r=round(headroom_r, 2) if headroom_r != float("inf") else 99.0,
        headroom_known=headroom_known,
    )
    return plan, meta
