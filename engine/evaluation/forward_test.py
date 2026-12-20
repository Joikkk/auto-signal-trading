from __future__ import annotations

from datetime import datetime
from typing import Any

from engine.evaluation.simulator import compute_after_tp1_sl, compute_round_trip_fees_r


def step_forward_test(
    signal: dict[str, Any],
    perf: dict[str, Any],
    *,
    candle_open: float,
    candle_high: float,
    candle_low: float,
    candle_close: float,
    now: datetime,
    fees_cfg: dict[str, Any] | None = None,
    missed_ratio: float = 0.45,
    after_tp1: str = "breakeven",
    structure_pivot: float | None = None,
) -> dict[str, Any] | None:
    """
    Advances a `signal_performance` row by one observed candle/price snapshot.
    Returns a dict of fields to update in `signal_performance`, or None if unchanged.
    Matches PRD v1.1 Section 5.7 (fill, 1/3 staged exits, BE after TP1, fees_r, timeout).
    """
    outcome = str(perf["outcome"])
    if outcome not in {"PENDING", "OPEN"}:
        return None

    is_long = signal["direction"] == "LONG"
    e_min = float(signal["entry_min"])
    e_max = float(signal["entry_max"])
    sl = float(signal["stop_loss"])
    tp1 = float(signal["tp1"])
    tp2 = float(signal["tp2"])
    tp3 = float(signal["tp3"])
    expires_at = datetime.fromisoformat(str(signal["expires_at"]).replace("Z", "+00:00"))
    now_iso = now.isoformat()

    # Phase 1: PENDING -> OPEN (fill) or NO_FILL
    if outcome == "PENDING":
        missed_level = (
            e_max + missed_ratio * (tp1 - e_max)
            if is_long
            else e_min - missed_ratio * (e_min - tp1)
        )
        fill_price: float | None = None

        if is_long:
            if candle_low <= sl and candle_open > e_max:
                return {"outcome": "NO_FILL", "resolved_at": now_iso, "updated_at": now_iso}
            if sl < candle_open <= e_max:
                fill_price = candle_open
            elif candle_low <= e_max and candle_open > e_max:
                if candle_high >= missed_level and candle_close > e_max:
                    return {"outcome": "NO_FILL", "resolved_at": now_iso, "updated_at": now_iso}
                fill_price = e_max
            elif candle_high >= missed_level or now > expires_at:
                return {"outcome": "NO_FILL", "resolved_at": now_iso, "updated_at": now_iso}
        else:
            if candle_high >= sl and candle_open < e_min:
                return {"outcome": "NO_FILL", "resolved_at": now_iso, "updated_at": now_iso}
            if e_min <= candle_open < sl:
                fill_price = candle_open
            elif candle_high >= e_min and candle_open < e_min:
                if candle_low <= missed_level and candle_close < e_min:
                    return {"outcome": "NO_FILL", "resolved_at": now_iso, "updated_at": now_iso}
                fill_price = e_min
            elif candle_low <= missed_level or now > expires_at:
                return {"outcome": "NO_FILL", "resolved_at": now_iso, "updated_at": now_iso}

        if fill_price is None:
            return None

        r_plan_fill = (e_max - sl) if is_long else (sl - e_min)
        return {
            "outcome": "OPEN",
            "filled_at": now_iso,
            "fill_price": fill_price,
            "r_plan": round(r_plan_fill, 8) if r_plan_fill > 0 else None,
            "lowest_r_reached": 0.0,
            "updated_at": now_iso,
        }

    # Phase 2: OPEN -> staged 1/3 exits, BE stop, or TIMEOUT (M3: normalized by R_plan + MAE)
    fill_price = float(perf["fill_price"])
    r_plan = (e_max - sl) if is_long else (sl - e_min)
    if r_plan <= 0:
        return {"outcome": "NO_FILL", "resolved_at": now_iso, "updated_at": now_iso}

    tp1_hit = bool(perf.get("tp1_hit_at"))
    tp2_hit = bool(perf.get("tp2_hit_at"))
    active_sl = (
        compute_after_tp1_sl(
            mode=after_tp1,
            direction=str(signal["direction"]),
            fill_price=fill_price,
            initial_sl=sl,
            r_plan=r_plan,
            structure_pivot=structure_pivot,
        )
        if tp1_hit
        else sl
    )

    prev_high_r = float(perf.get("highest_r_reached") or 0.0)
    prev_low_r = float(perf.get("lowest_r_reached") or 0.0)
    fav_r = ((candle_high - fill_price) / r_plan) if is_long else ((fill_price - candle_low) / r_plan)
    adv_r = ((candle_low - fill_price) / r_plan) if is_long else ((fill_price - candle_high) / r_plan)
    highest_r = round(max(prev_high_r, fav_r), 3)
    lowest_r = round(min(prev_low_r, adv_r), 3)

    sl_touched = (candle_low <= active_sl) if is_long else (candle_high >= active_sl)
    tp1_touched = (candle_high >= tp1) if is_long else (candle_low <= tp1)
    tp2_touched = (candle_high >= tp2) if is_long else (candle_low <= tp2)
    tp3_touched = (candle_high >= tp3) if is_long else (candle_low <= tp3)

    def _leg_r(exit_px: float) -> float:
        return (((exit_px - fill_price) / r_plan) if is_long else ((fill_price - exit_px) / r_plan)) / 3.0

    def _finalize(final_outcome: str, gross_r: float) -> dict[str, Any]:
        fees_r = compute_round_trip_fees_r(
            market=str(signal["market"]),
            fill_price=fill_price,
            r_unit=r_plan,
            fees_cfg=fees_cfg,
        )
        return {
            "outcome": final_outcome,
            "r_plan": round(r_plan, 8),
            "highest_r_reached": highest_r,
            "lowest_r_reached": lowest_r,
            "gross_r": round(gross_r, 4),
            "fees_r": fees_r,
            "realized_r": round(gross_r - fees_r, 4),
            "exit_at": now_iso,
            "resolved_at": now_iso,
            "updated_at": now_iso,
        }

    # Conservative: SL before TP on same candle
    if sl_touched:
        if tp2_hit:
            gross = _leg_r(tp1) + _leg_r(tp2) + _leg_r(active_sl)
            return _finalize("TP2_BE", gross)
        if tp1_hit:
            gross = _leg_r(tp1) + 2.0 * _leg_r(active_sl)
            return _finalize("TP1_BE", gross)
        return _finalize("SL", 3.0 * _leg_r(sl))

    updates: dict[str, Any] = {}
    if not tp1_hit and tp1_touched:
        tp1_hit = True
        updates["tp1_hit_at"] = now_iso
    if tp1_hit and not tp2_hit and tp2_touched:
        tp2_hit = True
        updates["tp2_hit_at"] = now_iso
    if tp2_hit and tp3_touched:
        gross = _leg_r(tp1) + _leg_r(tp2) + _leg_r(tp3)
        res = _finalize("TP3", gross)
        res.update(updates)
        res["tp3_hit_at"] = now_iso
        return res

    # Max holding timeout check (M2)
    max_hold_raw = perf.get("max_hold_until")
    if max_hold_raw:
        max_hold_dt = datetime.fromisoformat(str(max_hold_raw).replace("Z", "+00:00"))
        if now >= max_hold_dt:
            realized_legs = (_leg_r(tp1) if tp1_hit else 0.0) + (_leg_r(tp2) if tp2_hit else 0.0)
            rem_count = 3 - (1 if tp1_hit else 0) - (1 if tp2_hit else 0)
            gross = realized_legs + rem_count * _leg_r(candle_close)
            res = _finalize("TIMEOUT", gross)
            res.update(updates)
            return res

    if updates or highest_r > prev_high_r or lowest_r < prev_low_r:
        updates["r_plan"] = round(r_plan, 8)
        updates["highest_r_reached"] = highest_r
        updates["lowest_r_reached"] = lowest_r
        updates["updated_at"] = now_iso
        return updates
    return None
