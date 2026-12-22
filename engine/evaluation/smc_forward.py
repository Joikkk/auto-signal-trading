"""
Live Forward-Test Paper-Trade Tracker for 3-Profile SMC Track B (`PIVOT_50_BEP`, `LUX_100_OFF`, `LUX_50_BEP`).

Lifecycle on closed 5m candles (strictly causal, zero real money):
  - PENDING -> NO_FILL (if candle close > expires_at, i.e., 15 LTF candles TTL elapsed)
            -> OPEN    (if candle touches Limit Entry price)
  - OPEN    -> tracks highest_r_reached / lowest_r_reached
            -> if BEP enabled (+1.5R touched): marks tp1_hit_at & sets trail_stop = Entry +/- 0.08%
            -> CLOSED:
                * TP  (outcome = 'TP3', realized_r = gross_r - 0.04% fee in R)
                * SL  (outcome = 'SL',  realized_r = gross_r - 0.08% fee in R)
                * BEP (outcome = 'BEP', realized_r = 0.0, exit_price = Entry +/- 0.08%)
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def is_smc_3profile_signal(signal: dict[str, Any] | None) -> bool:
    if not isinstance(signal, dict):
        return False
    if str(signal.get("strategy_type") or "") != "smc_ob":
        return False
    rb = signal.get("rule_breakdown")
    return isinstance(rb, dict) and isinstance(rb.get("smc_profile"), dict)


def _parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))


def step_smc_forward_test(
    signal: dict[str, Any],
    perf: dict[str, Any],
    *,
    candle_open: float,
    candle_high: float,
    candle_low: float,
    candle_close: float,
    now: datetime | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any] | None:
    """
    Advances one SMC 3-profile `signal_performance` row by one closed candle.
    Returns DB update dict if state changed, or None.
    """
    outcome = str(perf.get("outcome", "PENDING"))
    if outcome not in {"PENDING", "OPEN"}:
        return None

    now_dt = now or now_utc or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    rb = signal.get("rule_breakdown") or {}
    prof = rb.get("smc_profile") or {}

    is_long = str(signal["direction"]) == "LONG"
    entry_px = float(signal["entry_max"])
    init_sl = float(signal["stop_loss"])
    tp = float(signal.get("tp3") or signal["tp1"])
    r_plan = float(perf.get("r_plan") or (abs(entry_px - init_sl)))
    if r_plan <= 0:
        return None

    tp_fee_pct = float(prof.get("tp_fee_pct", 0.04))
    sl_fee_pct = float(prof.get("sl_fee_pct", 0.08))
    bep_enabled = bool(prof.get("bep_enabled", False))
    bep_trigger_r = float(prof.get("bep_trigger_r") or 1.5)
    cancel_mode = str(prof.get("cancel_mode") or "ttl")

    # Phase 1: PENDING
    #   - TTL mode (3 old profiles): expires after 15 LTF bars (`expires_at`).
    #   - Conditional mode (3 V4L profiles): NO time TTL; cancels ONLY on TP_HIT or HTF OB body close invalidation.
    if outcome == "PENDING":
        touched = (candle_low <= entry_px) if is_long else (candle_high >= entry_px)

        if cancel_mode == "conditional":
            # 1a) Check HTF OB body close invalidation on HTF bar close boundaries (4h / 1d)
            tf_pair = str(prof.get("tf_pair") or "H4_M15")
            htf_dur_ms = 86_400_000 if tf_pair == "D1_H1" else 14_400_000
            close_ms = int(now_dt.timestamp() * 1000)
            htf_ob_low = prof.get("htf_ob_low")
            htf_ob_high = prof.get("htf_ob_high")
            if close_ms % htf_dur_ms == 0 and htf_ob_low is not None and htf_ob_high is not None:
                htf_inv = (
                    (candle_close < float(htf_ob_low))
                    if is_long
                    else (candle_close > float(htf_ob_high))
                )
                if htf_inv:
                    return {
                        "outcome": "NO_FILL",
                        "exit_price": candle_close,
                        "exit_at": now_iso,
                        "resolved_at": now_iso,
                        "updated_at": now_iso,
                    }

            # 1b) Check TP_HIT before Limit Entry fills (prevent catching late reversal)
            tp_hit_pending = (candle_high >= tp) if is_long else (candle_low <= tp)
            if tp_hit_pending and (
                (not touched) or (abs(candle_open - tp) < abs(candle_open - entry_px))
            ):
                return {
                    "outcome": "NO_FILL",
                    "exit_price": tp,
                    "exit_at": now_iso,
                    "resolved_at": now_iso,
                    "updated_at": now_iso,
                }

            if not touched:
                return None
        else:
            expires_at = _parse_iso(str(signal["expires_at"]))
            if not touched:
                if now_dt >= expires_at:
                    return {
                        "outcome": "NO_FILL",
                        "resolved_at": now_iso,
                        "updated_at": now_iso,
                    }
                return None

        fill_px = min(candle_open, entry_px) if is_long else max(candle_open, entry_px)
        return {
            "outcome": "OPEN",
            "filled_at": now_iso,
            "fill_price": fill_px,
            "r_plan": round(r_plan, 8),
            "highest_r_reached": 0.0,
            "lowest_r_reached": 0.0,
            "updated_at": now_iso,
        }

    # Phase 2: OPEN -> check active SL (or BEP SL) first, then TP, then BEP activation (+1.5R)
    fill_px = float(perf.get("fill_price") or entry_px)
    bep_active = perf.get("tp1_hit_at") is not None and bep_enabled
    bep_sl_px = (
        float(prof["bep_sl_price"])
        if prof.get("bep_sl_price") is not None
        else (fill_px * (1.0 + sl_fee_pct / 100.0) if is_long else fill_px * (1.0 - sl_fee_pct / 100.0))
    )
    active_sl = float(perf.get("trail_stop") or bep_sl_px) if bep_active else init_sl

    cur_high_r = float(perf.get("highest_r_reached") or 0.0)
    cur_low_r = float(perf.get("lowest_r_reached") or 0.0)
    fav_r = ((candle_high - fill_px) / r_plan) if is_long else ((fill_px - candle_low) / r_plan)
    adv_r = ((candle_low - fill_px) / r_plan) if is_long else ((fill_px - candle_high) / r_plan)
    new_high_r = round(max(cur_high_r, fav_r), 3)
    new_low_r = round(min(cur_low_r, adv_r), 3)

    fees_r_tp = round((fill_px * (tp_fee_pct / 100.0)) / r_plan, 4)
    fees_r_sl = round((fill_px * (sl_fee_pct / 100.0)) / r_plan, 4)

    sl_hit = (candle_low <= active_sl) if is_long else (candle_high >= active_sl)
    tp_hit = (candle_high >= tp) if is_long else (candle_low <= tp)

    if sl_hit:
        if bep_active:
            return {
                "outcome": "BEP",
                "exit_at": now_iso,
                "exit_price": round(active_sl, 8),
                "resolved_at": now_iso,
                "highest_r_reached": new_high_r,
                "lowest_r_reached": new_low_r,
                "gross_r": fees_r_sl,
                "fees_r": fees_r_sl,
                "realized_r": 0.0,
                "updated_at": now_iso,
            }
        exit_px = (
            min(candle_open, init_sl)
            if (is_long and candle_open < init_sl)
            else (max(candle_open, init_sl) if ((not is_long) and candle_open > init_sl) else init_sl)
        )
        gross_r = ((exit_px - fill_px) / r_plan) if is_long else ((fill_px - exit_px) / r_plan)
        return {
            "outcome": "SL",
            "exit_at": now_iso,
            "exit_price": round(exit_px, 8),
            "resolved_at": now_iso,
            "highest_r_reached": new_high_r,
            "lowest_r_reached": new_low_r,
            "gross_r": round(gross_r, 4),
            "fees_r": fees_r_sl,
            "realized_r": round(gross_r - fees_r_sl, 4),
            "updated_at": now_iso,
        }

    if tp_hit:
        gross_r = ((tp - fill_px) / r_plan) if is_long else ((fill_px - tp) / r_plan)
        return {
            "outcome": "TP3",
            "tp3_hit_at": now_iso,
            "exit_at": now_iso,
            "exit_price": round(tp, 8),
            "resolved_at": now_iso,
            "highest_r_reached": new_high_r,
            "lowest_r_reached": new_low_r,
            "gross_r": round(gross_r, 4),
            "fees_r": fees_r_tp,
            "realized_r": round(gross_r - fees_r_tp, 4),
            "updated_at": now_iso,
        }

    updates: dict[str, Any] = {}
    if new_high_r > cur_high_r:
        updates["highest_r_reached"] = new_high_r
    if new_low_r < cur_low_r:
        updates["lowest_r_reached"] = new_low_r

    # Activate BEP + Fee for subsequent candles once +1.5R is touched
    if bep_enabled and not bep_active:
        bep_trigger_px = (
            float(prof["bep_trigger_price"])
            if prof.get("bep_trigger_price") is not None
            else (fill_px + bep_trigger_r * r_plan if is_long else fill_px - bep_trigger_r * r_plan)
        )
        reached = (candle_high >= bep_trigger_px) if is_long else (candle_low <= bep_trigger_px)
        if reached:
            updates["tp1_hit_at"] = now_iso
            updates["trail_stop"] = round(bep_sl_px, 8)

    if updates:
        updates["updated_at"] = now_iso
        return updates
    return None
