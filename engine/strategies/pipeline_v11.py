"""Deterministic v1.1 Entry Pipeline (PLAN_V1.1 §6.2–§6.6: S1–S7, T1–T5, R1–R3, V1–V8, SC1–SC3)."""
from __future__ import annotations

from typing import Any

import pandas as pd

from engine.indicators.fibonacci import compute_fib_retracement
from engine.indicators.mtf_analyzer import get_tf_trend_status
from engine.indicators.order_blocks import detect_order_block, find_fresh_opposing_obs
from engine.indicators.sr_detector import build_sr_zones
from engine.indicators.structure import (
    bias_gate_passes,
    detect_bos_choch,
    detect_impulse,
    detect_structural_trend,
    get_pivot_window,
    get_role_pivots,
)
from engine.indicators.ta_core import add_core_indicators, linear_slope
from engine.indicators.zones import build_confluence_zones
from engine.strategies.multi_strategy import SignalDraft, apply_context
from engine.strategies.scorer_v11 import (
    compute_technical_score_v11,
    is_healthy_pullback_volume,
    score_momentum_v11,
    score_participation_v11,
    score_room_risk_v11,
    score_trend_mtf_v11,
    score_trigger_v11,
    score_zone_quality_v11,
)
from engine.strategies.targets import build_trade_plan_v11
from engine.strategies.triggers import (
    TriggerResult,
    detect_breakout_setup,
    evaluate_trigger_t1_t3,
    evaluate_watch_zone_limit,
    make_setup_set_id,
)
from engine.strategies.evidence_filters import evidence_filter_reject
from engine.strategies.vetoes import evaluate_vetoes


_MISS = object()


def _window_key(df: pd.DataFrame) -> tuple[int, int, int, float]:
    if df is None or len(df) == 0:
        return (0, 0, 0, 0.0)
    ts = df["ts_ms"].to_numpy()
    return (len(df), int(ts[0]), int(ts[-1]), float(df["close"].to_numpy()[-1]))


def _cached(cache: dict[str, Any] | None, key: tuple[Any, ...], compute: Any) -> Any:
    """Keeps only the LATEST value per slot (slot = key without the window part): O(1) memory."""
    if cache is None:
        return compute()
    slot = key[:-1]
    hit = cache.get(slot, _MISS)
    if hit is not _MISS and hit[0] == key[-1]:
        return hit[1]
    val = compute()
    cache[slot] = (key[-1], val)
    return val


def evaluate_strategy_v11(
    *,
    market: str,
    symbol: str,
    strategy_type: str,
    exec_df: pd.DataFrame,
    confirm_df: pd.DataFrame | None,
    bias_df: pd.DataFrame | None,
    params: dict[str, Any],
    tick_size: float | None = None,
    sentiment_data: dict[str, Any] | None = None,
    fundamental_data: dict[str, Any] | None = None,
    sector: str | None = None,
    btc_regime: str | None = None,
    ihsg_regime: str | None = None,
    latest_funding: float | None = None,
    funding_history_7d: list[float] | None = None,
    emitted_set_ids: set[str] | None = None,
    research_mode: bool = False,
    defer_board_gate: bool = False,
    htf_cache: dict[str, Any] | None = None,
) -> list[SignalDraft]:
    """
    v1.1 deterministic entry pipeline (Lapis 1–7).
    Coexists with v1.0 `evaluate_strategy` so backtester M6 can compare v1_0 vs v1_1.
    Enforces I2: market == 'idx' evaluates LONG only.

    `htf_cache` (research/backtest speed-up, never used live): a dict owned by ONE symbol's
    bar-by-bar loop. Results that depend only on the Setup/Bias windows (S/R zones, pivots, trends,
    BOS->impulse->OB->Fib->confluence chain) are reused while those windows are unchanged
    (e.g. 4 consecutive 15m bars share one closed 1h window). Output is identical with or without it.
    """
    if exec_df is None or len(exec_df) < 35:
        return []

    strat_cfg = params["strategies"][strategy_type]
    gen_cfg = params["general"]
    ind_cfg = params["indicators"]
    struct_cfg = params.get("structure", {})
    ob_cfg = params.get("ob", {})
    fib_cfg = params.get("fib", {})
    zone_cfg = params.get("zone", {})

    tf_cfg = strat_cfg["crypto_tf"] if market == "crypto" else strat_cfg["idx_tf"]
    is_delayed_beta = bool(tf_cfg.get("delayed_beta", False))
    min_tech_score = float(gen_cfg.get("min_tech_score_to_save", 60.0))
    min_board_score = float(gen_cfg.get("min_board_score", 65.0))

    edf = exec_df if "atr_14" in exec_df.columns else add_core_indicators(exec_df)
    sdf = (
        (confirm_df if "atr_14" in confirm_df.columns else add_core_indicators(confirm_df))
        if confirm_df is not None and len(confirm_df) >= 25
        else edf
    )
    bdf = (
        (bias_df if "atr_14" in bias_df.columns else add_core_indicators(bias_df))
        if bias_df is not None and len(bias_df) >= 25
        else sdf
    )

    last_e = edf.iloc[-1]
    prev_e = edf.iloc[-2]
    close_exec = float(last_e["close"])
    atr_exec = float(last_e["atr_14"]) if pd.notna(last_e["atr_14"]) else 0.0
    atr_setup = float(sdf["atr_14"].iloc[-1]) if pd.notna(sdf["atr_14"].iloc[-1]) else 0.0
    if atr_exec <= 0 or atr_setup <= 0:
        return []

    n_bias = get_pivot_window("bias", params)
    n_setup = get_pivot_window("setup", params)
    n_exec = get_pivot_window("exec", params)

    merge_mult = float(ind_cfg.get("sr_merge_atr_mult", 0.5))
    max_sr_w = float(ind_cfg.get("sr_max_zone_width_atr", 1.0))
    major_touches = int(ind_cfg.get("major_sr_min_touches", 3))

    use_long_proxy = str(tf_cfg.get("bias", "")) == "1d_ema50_200"
    setup_key = ("setup", market, strategy_type, _window_key(sdf))
    bias_key = ("bias", market, strategy_type, _window_key(bdf))

    def _compute_setup() -> tuple[Any, ...]:
        s300 = sdf.tail(300)
        return (
            tuple(build_sr_zones(s300, n_setup, merge_mult, major_touches, is_higher_tf=True, max_zone_width_atr=max_sr_w)),
            tuple(get_role_pivots(s300, "setup", params)),
            detect_structural_trend(s300, window_n=n_setup),
        )

    def _compute_bias() -> tuple[Any, ...]:
        b300 = bdf.tail(300)
        return (
            tuple(build_sr_zones(b300, n_bias, merge_mult, major_touches, is_higher_tf=True, max_zone_width_atr=max_sr_w)),
            tuple(get_role_pivots(b300, "bias", params)),
            get_tf_trend_status(bdf, long_term=use_long_proxy),
        )

    setup_sr_t, setup_pivots_t, setup_struct_trend = _cached(htf_cache, setup_key, _compute_setup)
    bias_sr_t, bias_pivots_t, bias_trend = _cached(htf_cache, bias_key, _compute_bias)
    setup_sr = list(setup_sr_t)
    bias_sr = list(bias_sr_t)
    setup_pivots = list(setup_pivots_t)
    bias_pivots = list(bias_pivots_t)
    all_htf_sr = setup_sr + bias_sr
    major_zones = [z for z in all_htf_sr if z.is_major]
    # Exec-TF pivots and OBV slope are only needed once a candidate reaches scoring (Lapis 6);
    # computed lazily (same inputs, same result) so bars rejected earlier skip the work.
    _exec_memo: dict[str, Any] = {}

    def _exec_features() -> tuple[list[Any], float]:
        if not _exec_memo:
            _exec_memo["pivots"] = get_role_pivots(edf.tail(100), "exec", params)
            _exec_memo["obv"] = linear_slope(edf["obv"], int(ind_cfg.get("obv_slope_bars", 10)))
        return _exec_memo["pivots"], _exec_memo["obv"]

    # I2: IDX is strictly LONG-only
    directions = ["LONG"] if market == "idx" else ["LONG", "SHORT"]
    drafts: list[SignalDraft] = []

    for direction in directions:
        # --- Lapis 1 (S1 / V3): Bias TF hard gate ---
        if not bias_gate_passes(direction, bias_trend):
            continue

        is_breakout = strategy_type == "breakout"
        structure_meta: dict[str, Any] = {}
        overlays: dict[str, Any] = {
            "support_zones": [z.to_overlay_dict() for z in setup_sr if z.kind == "SUPPORT"][:6],
            "resistance_zones": [z.to_overlay_dict() for z in setup_sr if z.kind == "RESISTANCE"][:6],
            "signal_candle_ts": int(last_e["ts_ms"]),
        }

        zone_low: float
        zone_high: float
        ob_low: float | None = None
        ob_high: float | None = None
        fib_inv: float | None = None
        breakout_sl_anchor: float | None = None
        event_ts_ms: int = int(sdf["ts_ms"].iloc[-1])
        has_aligned_event = False
        confluence_count = 0
        has_fresh_ob = False
        zone_width_atr = 0.0
        sr_touches = 0
        bos_vol_ratio = 0.0
        healthy_pb_vol = False
        fib_obj = None

        if is_breakout:
            # --- Lapis 2 (T5): Breakout = break & retest (or close mode for U2 run i) ---
            bo = _cached(
                htf_cache,
                ("bo", direction, setup_key),
                lambda: detect_breakout_setup(sdf, direction=direction, setup_sr_zones=setup_sr, params=params),
            )
            if bo is None:
                continue
            has_aligned_event = True
            event_ts_ms = bo.break_ts_ms
            zone_low, zone_high = bo.zone_low, bo.zone_high
            zone_width_atr = (zone_high - zone_low) / atr_setup
            sr_touches = bo.sr_touches
            bos_vol_ratio = bo.bos_vol_ratio
            healthy_pb_vol = is_healthy_pullback_volume(sdf, max(0, bo.break_idx - 1), bo.break_idx)
            structure_meta = {
                "mode": f"breakout_{bo.entry_mode}",
                "broken_level": round(bo.broken_level, 8),
                "zone_low": round(zone_low, 8),
                "zone_high": round(zone_high, 8),
                "sr_touches": sr_touches,
                "bos_body_ratio": bo.bos_body_ratio,
                "bos_vol_ratio": bo.bos_vol_ratio,
            }
            overlays["active_zone"] = {"low": round(zone_low, 8), "high": round(zone_high, 8), "kind": "retest"}

            if bo.entry_mode == "close":
                # Legacy breakout close entry (for U2 run i)
                body = abs(close_exec - float(last_e["open"]))
                rng = max(float(last_e["high"]) - float(last_e["low"]), 1e-12)
                c_loc = ((close_exec - float(last_e["low"])) / rng) if direction == "LONG" else ((float(last_e["high"]) - close_exec) / rng)
                trig = TriggerResult(
                    passed=True,
                    trigger_type="breakout_close",
                    body_atr=round(body / atr_exec, 4),
                    close_location=round(c_loc, 4),
                    vol_ratio=round(float(last_e["vol_ratio"]) if pd.notna(last_e["vol_ratio"]) else 0.0, 4),
                    touch_bar_offset=0,
                    retrace_depth=None,
                )
                breakout_sl_anchor = bo.zone_low if direction == "LONG" else bo.zone_high
            else:
                # Default retest mode: T1–T3 against retest zone, optional limit_watch fallback
                trig = evaluate_trigger_t1_t3(
                    edf,
                    direction=direction,
                    zone_low=zone_low,
                    zone_high=zone_high,
                    params=params,
                    fib=None,
                    require_retrace_depth=False,
                )
                if not trig.passed and bool(params.get("entry", {}).get("allow_watch_zone", False)):
                    trig = evaluate_watch_zone_limit(
                        edf,
                        direction=direction,
                        zone_low=zone_low,
                        zone_high=zone_high,
                        params=params,
                        fib=None,
                    )
                if not trig.passed:
                    continue
                breakout_sl_anchor = (
                    (bo.zone_low if trig.trigger_type == "limit_watch" else min(bo.zone_low, float(last_e["low"])))
                    if direction == "LONG"
                    else (bo.zone_high if trig.trigger_type == "limit_watch" else max(bo.zone_high, float(last_e["high"])))
                )
        else:
            # --- Lapis 2 (S2–S7): BOS/ChoCH -> Impulse -> OB -> Fib -> Confluence Zone ---
            def _compute_chain(direction: str = direction) -> tuple[Any, ...] | None:
                ev = detect_bos_choch(
                    sdf,
                    direction=direction,
                    window_n=n_setup,
                    max_event_age_bars=int(struct_cfg.get("max_event_age_bars", 30)),
                    allow_choch=bool(struct_cfg.get("allow_choch", True)),
                )
                if ev is None:
                    return None
                imp = detect_impulse(
                    sdf,
                    ev,
                    window_n=n_setup,
                    impulse_min_atr=float(struct_cfg.get("impulse_min_atr", 2.0)),
                    impulse_min_vol_ratio=float(struct_cfg.get("impulse_min_vol_ratio", 1.5)),
                )
                if not imp.valid:
                    return None
                ob = detect_order_block(
                    sdf,
                    imp,
                    lookback_bars=int(ob_cfg.get("lookback_bars", 5)),
                    zone_mode=str(ob_cfg.get("zone_mode", "full")),
                    require_fresh=bool(ob_cfg.get("require_fresh", True)),
                )
                fib_c = compute_fib_retracement(
                    sdf,
                    imp,
                    golden_low_ratio=float(fib_cfg.get("golden_low", 0.5)),
                    golden_high_ratio=float(fib_cfg.get("golden_high", 0.618)),
                    invalidation_ratio=float(fib_cfg.get("invalidation", 0.786)),
                    require_confirmed_extreme=bool(fib_cfg.get("require_confirmed_extreme", True)),
                )
                if fib_c is not None and fib_c.invalidated:
                    return None
                czs = build_confluence_zones(
                    direction=direction,
                    atr_setup=atr_setup,
                    impulse_extreme=imp.extreme_price,
                    order_block=ob,
                    fib=fib_c,
                    setup_sr_zones=setup_sr,
                    overlap_tol_atr=float(zone_cfg.get("overlap_tol_atr", 0.1)),
                    min_confluence=int(zone_cfg.get("min_confluence", 2)),
                    max_width_atr=float(zone_cfg.get("max_width_atr", 1.0)),
                )
                if not czs:
                    return None
                return ev, imp, ob, fib_c, tuple(czs)

            chain = _cached(htf_cache, ("chain", direction, setup_key), _compute_chain)
            if chain is None:
                continue
            ev, imp, ob, fib_obj, cz_tuple = chain
            cz_list = list(cz_tuple)
            has_aligned_event = True
            event_ts_ms = ev.break_ts_ms

            # --- Lapis 3 (T1–T3): Pick highest-ranked valid confluence zone that triggers ---
            cz = None
            trig = None
            for cand_cz in cz_list:
                cand_trig = evaluate_trigger_t1_t3(
                    edf,
                    direction=direction,
                    zone_low=cand_cz.low,
                    zone_high=cand_cz.high,
                    params=params,
                    fib=fib_obj,
                    require_retrace_depth=(fib_obj is not None),
                )
                if cand_trig.passed:
                    cz = cand_cz
                    trig = cand_trig
                    break
            if (cz is None or trig is None) and bool(params.get("entry", {}).get("allow_watch_zone", False)):
                for cand_cz in cz_list:
                    cand_watch = evaluate_watch_zone_limit(
                        edf,
                        direction=direction,
                        zone_low=cand_cz.low,
                        zone_high=cand_cz.high,
                        params=params,
                        fib=fib_obj,
                    )
                    if cand_watch.passed:
                        cz = cand_cz
                        trig = cand_watch
                        break
            if cz is None or trig is None:
                continue

            zone_low, zone_high = cz.low, cz.high
            ob_low, ob_high = cz.ob_low, cz.ob_high
            fib_inv = cz.fib_invalidation
            confluence_count = cz.confluence_count
            has_fresh_ob = cz.has_fresh_ob
            zone_width_atr = cz.width_atr
            sr_touches = cz.sr_touches
            bos_vol_ratio = imp.bos_vol_ratio
            healthy_pb_vol = is_healthy_pullback_volume(sdf, imp.origin_idx, imp.extreme_idx)

            structure_meta = {
                "event": {"type": ev.event_type, "break_ts_ms": ev.break_ts_ms, "broken_level": round(ev.broken_level, 8)},
                "origin": round(imp.origin_price, 8),
                "extreme": round(imp.extreme_price, 8),
                "extreme_confirmed": imp.extreme_confirmed,
                "impulse_range_atr": imp.range_atr,
                "ob": ob.to_overlay_dict() if ob else None,
                "fib": fib_obj.to_overlay_dict() if fib_obj else None,
                "active_zone": cz.to_overlay_dict(),
                "confluence_count": cz.confluence_count,
            }
            overlays["active_zone"] = cz.to_overlay_dict()
            if ob:
                overlays["order_block"] = ob.to_overlay_dict()
            if fib_obj:
                overlays["fib_levels"] = fib_obj.to_overlay_dict()

        # --- T4: Setup set ID freshness dedupe ---
        set_id = make_setup_set_id(symbol, strategy_type, direction, event_ts_ms, zone_low, zone_high)
        if emitted_set_ids is not None and set_id in emitted_set_ids:
            continue

        # --- Lapis 4 (R1–R3 + B1 + B3 + I3): Trade Plan ---
        is_limit_watch = trig.trigger_type == "limit_watch"
        opp_obs = find_fresh_opposing_obs(sdf, direction=direction, zone_mode=str(ob_cfg.get("zone_mode", "full")))
        plan, plan_meta = build_trade_plan_v11(
            market=market,
            direction=direction,
            close_trigger=close_exec,
            atr_exec=atr_exec,
            zone_low=zone_low,
            zone_high=zone_high,
            params=params,
            strategy_type=strategy_type,
            tick_size=tick_size,
            ob_low=ob_low,
            ob_high=ob_high,
            fib_invalidation=fib_inv,
            breakout_sl_anchor=breakout_sl_anchor,
            opposing_sr_zones=all_htf_sr,
            opposing_obs=opp_obs,
            opposing_pivots=setup_pivots + bias_pivots,
            major_zones=major_zones,
            entry_mode_override="zone_limit" if is_limit_watch else None,
        )
        if plan is None:
            continue
        plan_meta["entry_style"] = "limit_watch" if is_limit_watch else "market_confirm"

        overlays["targets"] = [plan.tp1, plan.tp2, plan.tp3]

        # --- Lapis 5 (V2, V4–V8): Vetoes ---
        veto_results = evaluate_vetoes(
            market=market,
            symbol=symbol,
            strategy_type=strategy_type,
            direction=direction,
            exec_df=edf,
            setup_df=sdf,
            params=params,
            btc_regime=btc_regime,
            ihsg_regime=ihsg_regime,
            latest_funding=latest_funding,
            funding_history_7d=funding_history_7d,
        )
        if any(v.triggered for v in veto_results):
            continue

        # --- Lapis 6 (SC1): 6-component v1.1 technical score ---
        exec_pivots, obv_slope_exec = _exec_features()
        exec_ema20 = float(last_e["ema_20"]) if pd.notna(last_e["ema_20"]) else close_exec
        if direction == "LONG":
            e_highs = [p for p in exec_pivots if p.kind == "HIGH"]
            micro_choch = bool(e_highs and close_exec > e_highs[-1].price)
        else:
            e_lows = [p for p in exec_pivots if p.kind == "LOW"]
            micro_choch = bool(e_lows and close_exec < e_lows[-1].price)

        s_trend, p_trend = score_trend_mtf_v11(
            direction=direction,
            bias_trend=bias_trend,
            setup_struct_trend=setup_struct_trend,
            has_aligned_event=has_aligned_event,
            exec_close=close_exec,
            exec_ema20=exec_ema20,
            exec_micro_choch=micro_choch,
        )
        s_zone, p_zone = score_zone_quality_v11(
            is_breakout=is_breakout,
            confluence_count=confluence_count,
            has_fresh_ob=has_fresh_ob,
            zone_width_atr=zone_width_atr,
            sr_touches=sr_touches,
            fib_depth=trig.retrace_depth,
            sr_touches_bonus=bool(params.get("scoring", {}).get("zone_sr_touches_bonus", False)),
        )
        s_trig, p_trig = score_trigger_v11(
            trigger_type=trig.trigger_type,
            body_atr=trig.body_atr,
            close_location=trig.close_location,
            vol_ratio=trig.vol_ratio,
        )
        rsi_tail = [float(x) for x in edf["rsi_14"].tail(4).tolist() if pd.notna(x)]
        adx_setup = float(sdf["adx_14"].iloc[-1]) if "adx_14" in sdf.columns and pd.notna(sdf["adx_14"].iloc[-1]) else 0.0
        s_mom, p_mom = score_momentum_v11(
            direction=direction,
            rsi_tail=rsi_tail,
            macd_hist_now=float(last_e["macd_hist"]) if pd.notna(last_e["macd_hist"]) else 0.0,
            macd_hist_prev=float(prev_e["macd_hist"]) if pd.notna(prev_e["macd_hist"]) else 0.0,
            adx_setup=adx_setup,
        )
        rr_tp2 = abs(plan.tp2 - (plan.entry_max if direction == "LONG" else plan.entry_min)) / max(plan.risk_r, 1e-12)
        s_room, p_room = score_room_risk_v11(
            rr_tp2=rr_tp2,
            headroom_r=plan_meta.get("headroom_r"),
            headroom_known=plan.headroom_known,
            sl_atr_mult=plan.risk_r / atr_exec,
            fees_r=float(plan_meta.get("fees_r", 0.0)),
        )
        s_part, p_part = score_participation_v11(
            direction=direction,
            bos_vol_ratio=bos_vol_ratio,
            obv_slope_exec=obv_slope_exec,
            healthy_pullback_vol=healthy_pb_vol,
        )

        sub_scores = {
            "trend_mtf": s_trend,
            "zone_quality": s_zone,
            "trigger": s_trig,
            "momentum": s_mom,
            "room_risk": s_room,
            "participation": s_part,
        }
        tech_score, norm_weights = compute_technical_score_v11(sub_scores, params, market=market)

        # --- Lapis 7 (SC2): Publish gates (bypassed in E1 research_mode to avoid IC truncation bias) ---
        if not research_mode and evidence_filter_reject(
            market=market,
            fees_r=float(plan_meta.get("fees_r", 0.0)),
            headroom_r=plan_meta.get("headroom_r"),
            adx_setup=adx_setup,
            sr_touches=sr_touches,
            params=params,
        ):
            continue
        if not research_mode and tech_score < min_tech_score:
            continue

        checks = [
            {"group": "Trend MTF", "label": f"Bias={bias_trend}, Setup={setup_struct_trend}", "passed": s_trend >= 50, "weight_in_combined": norm_weights["trend_mtf"]},
            {"group": "Zone Quality", "label": f"Confluence={confluence_count}, OB={'Fresh' if has_fresh_ob else 'No'}, Width={zone_width_atr:.2f} ATR", "passed": s_zone >= 50, "weight_in_combined": norm_weights["zone_quality"]},
            {"group": "Trigger", "label": f"{trig.trigger_type} (body={trig.body_atr:.2f} ATR, vol={trig.vol_ratio:.2f}x)", "passed": s_trig >= 50, "weight_in_combined": norm_weights["trigger"]},
            {"group": "Momentum", "label": f"RSI={rsi_tail[-1]:.1f}, ADX_setup={adx_setup:.1f}", "passed": s_mom >= 40, "weight_in_combined": norm_weights["momentum"]},
            {"group": "Room & Risk", "label": f"R:R TP1=1:{plan.initial_rr} (net {plan_meta.get('rr_net')}), SL={plan.sl_distance_pct}%", "passed": s_room >= 50, "weight_in_combined": norm_weights["room_risk"]},
            {"group": "Participation", "label": f"BOS vol={bos_vol_ratio:.2f}x, pullback={'sehat' if healthy_pb_vol else 'biasa'}", "passed": s_part >= 40, "weight_in_combined": norm_weights["participation"]},
        ]

        raw_features: dict[str, float | int | str | None] = {
            "confluence_count": confluence_count,
            "has_fresh_ob": int(has_fresh_ob),
            "zone_width_atr": round(zone_width_atr, 4),
            "sr_touches": sr_touches,
            "body_atr": trig.body_atr,
            "close_location": trig.close_location,
            "vol_ratio": trig.vol_ratio,
            "retrace_depth": trig.retrace_depth,
            "rsi_exec": round(rsi_tail[-1], 2) if rsi_tail else 50.0,
            "adx_setup": round(adx_setup, 2),
            "rr_tp2": round(rr_tp2, 3),
            "headroom_r": plan_meta.get("headroom_r"),
            "sl_atr_mult": round(plan.risk_r / atr_exec, 3),
            "fees_r": float(plan_meta.get("fees_r", 0.0)),
            "bos_vol_ratio": round(bos_vol_ratio, 3),
            "obv_slope_exec": round(obv_slope_exec, 4),
            "healthy_pb_vol": int(healthy_pb_vol),
            "entry_style": plan_meta.get("entry_style", "market_confirm"),
        }

        rule_breakdown: dict[str, Any] = {
            "pipeline": "v1_1",
            "strategy_version": params["strategy_version"],
            "setup_set_id": set_id,
            "layers": {"bias": True, "structure": True, "trigger": True, "plan": True, "vetoes": True},
            "structure": structure_meta,
            "trigger": {
                "type": trig.trigger_type,
                "body_atr": trig.body_atr,
                "vol_ratio": trig.vol_ratio,
                "close_location": trig.close_location,
                "touch_bar_offset": trig.touch_bar_offset,
                "retrace_depth": trig.retrace_depth,
            },
            "plan": plan_meta,
            "vetoes": [v.to_dict() for v in veto_results],
            "sub_scores": {
                "trend_mtf": {"score": s_trend, "points": p_trend},
                "zone_quality": {"score": s_zone, "points": p_zone},
                "trigger": {"score": s_trig, "points": p_trig},
                "momentum": {"score": s_mom, "points": p_mom},
                "room_risk": {"score": s_room, "points": p_room},
                "participation": {"score": s_part, "points": p_part},
            },
            "technical_sub_scores": sub_scores,
            "raw_features": raw_features,
            "weights": norm_weights,
            "method_scores": {"technical": tech_score, "context": 50.0, "combined": tech_score},
            "context": {"available": False},
            "timeframes": tf_cfg,
            "checks": checks,
        }

        draft = SignalDraft(
            market=market,
            symbol=symbol,
            strategy_type=strategy_type,
            direction=direction,
            timeframe=str(tf_cfg["exec"]),
            strategy_version=str(params["strategy_version"]),
            is_delayed_beta=is_delayed_beta,
            confidence_score=tech_score,
            tech_score=tech_score,
            context_score=50.0,
            plan=plan,
            candle_ts_ms=int(last_e["ts_ms"]),
            rule_breakdown=rule_breakdown,
            chart_overlays=overlays,
            context_available=False,
        )

        # Apply context if provided synchronously (backtest/direct call)
        ctx_data = sentiment_data if market == "crypto" else fundamental_data
        if ctx_data is not None:
            draft = apply_context(draft, ctx_data, params, sector=sector)
            rb = dict(draft.rule_breakdown)
            rb["context"] = {"available": draft.context_available, "score": draft.context_score}
            draft = SignalDraft(
                market=draft.market,
                symbol=draft.symbol,
                strategy_type=draft.strategy_type,
                direction=draft.direction,
                timeframe=draft.timeframe,
                strategy_version=draft.strategy_version,
                is_delayed_beta=draft.is_delayed_beta,
                confidence_score=draft.confidence_score,
                tech_score=draft.tech_score,
                context_score=draft.context_score,
                plan=draft.plan,
                candle_ts_ms=draft.candle_ts_ms,
                rule_breakdown=rb,
                chart_overlays=draft.chart_overlays,
                context_available=draft.context_available,
                tier=draft.tier,
            )

        # SC2: when context is applied later by the live runner (defer_board_gate=True),
        # the caller must run `passes_board_gate` AFTER `apply_context` so the 65 gate uses the
        # final combined score (same order as the backtester, which passes context directly).
        if not research_mode and not defer_board_gate and draft.confidence_score < min_board_score:
            continue

        if emitted_set_ids is not None:
            emitted_set_ids.add(set_id)
        drafts.append(draft)

    return drafts
