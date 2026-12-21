"""
Forward-test step for trend-following signals (strategy_type trend_*), run on closed 5m candles.

Mirrors engine/research/trend_follow.simulate_trailing(market_fill=True) on the live feed:
  * PENDING -> OPEN at the open of the first 5m candle after publication (market order);
    NO_FILL if that open is already beyond the initial stop.
  * Each candle: the active stop is checked FIRST (gap-aware), then the best price is updated.
  * The trailing stop (best -/+ trail_atr_mult * ATR) only moves when a candle closes an exec-TF bar
    (UTC-aligned 1d / 4h boundary), so it moves at the same moments as in the research backtest.
  * Exit outcome: SL (initial stop) or TRAIL (stop had moved). No TP exits, no timeout.
State kept in signal_performance: trail_stop (active stop), trail_best (best price since fill), exit_price.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from engine.evaluation.simulator import compute_round_trip_fees_r

TF_MS = {"1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def trend_cfg_of(signal: dict[str, Any]) -> dict[str, Any]:
    rb = signal.get("rule_breakdown") or {}
    return rb.get("trend") or {}


def step_trend_forward_test(
    signal: dict[str, Any],
    perf: dict[str, Any],
    *,
    candle_open: float,
    candle_high: float,
    candle_low: float,
    candle_close: float,
    candle_close_ms: int,
    now: datetime,
    fees_cfg: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    outcome = str(perf["outcome"])
    if outcome not in {"PENDING", "OPEN"}:
        return None
    is_long = signal["direction"] == "LONG"
    stop0 = float(signal["stop_loss"])
    tc = trend_cfg_of(signal)
    atr = float(tc.get("atr") or 0.0)
    mult = float(tc.get("trail_atr_mult") or 3.0)
    tf_ms = TF_MS.get(str(tc.get("trail_tf") or signal.get("timeframe") or "1d"), TF_MS["1d"])
    now_iso = now.isoformat()

    if outcome == "PENDING":
        if (is_long and candle_open <= stop0) or (not is_long and candle_open >= stop0):
            return {"outcome": "NO_FILL", "resolved_at": now_iso, "updated_at": now_iso}
        fill = candle_open
        perf = dict(perf)
        perf.update({"outcome": "OPEN", "fill_price": fill, "trail_stop": stop0, "trail_best": fill,
                     "highest_r_reached": 0.0, "lowest_r_reached": 0.0})
        opened = {
            "outcome": "OPEN", "filled_at": now_iso, "fill_price": fill, "r_plan": round(abs(fill - stop0), 8),
            "trail_stop": stop0, "trail_best": fill, "highest_r_reached": 0.0, "lowest_r_reached": 0.0,
            "updated_at": now_iso,
        }
        rest = step_trend_forward_test(
            signal, perf, candle_open=candle_open, candle_high=candle_high, candle_low=candle_low,
            candle_close=candle_close, candle_close_ms=candle_close_ms, now=now, fees_cfg=fees_cfg,
        )
        if rest:
            opened.update(rest)
        return opened

    fill = float(perf["fill_price"])
    r_unit = abs(fill - stop0)
    if r_unit <= 0:
        return {"outcome": "NO_FILL", "resolved_at": now_iso, "updated_at": now_iso}
    active = float(perf.get("trail_stop") if perf.get("trail_stop") is not None else stop0)
    best = float(perf.get("trail_best") if perf.get("trail_best") is not None else fill)
    prev_hi = float(perf.get("highest_r_reached") or 0.0)
    prev_lo = float(perf.get("lowest_r_reached") or 0.0)
    adv_r = ((candle_low - fill) if is_long else (fill - candle_high)) / r_unit
    lowest = round(min(prev_lo, adv_r), 3)

    # 1) stop first (conservative), gap-aware
    hit = candle_low <= active if is_long else candle_high >= active
    if hit:
        px = min(candle_open, active) if is_long else max(candle_open, active)
        moved = (active > stop0) if is_long else (active < stop0)
        gross = ((px - fill) if is_long else (fill - px)) / r_unit
        fees_r = compute_round_trip_fees_r(market=str(signal["market"]), fill_price=fill, r_unit=r_unit, fees_cfg=fees_cfg)
        return {
            "outcome": "TRAIL" if moved else "SL", "r_plan": round(r_unit, 8), "highest_r_reached": prev_hi,
            "lowest_r_reached": lowest, "gross_r": round(gross, 4), "fees_r": fees_r,
            "realized_r": round(gross - fees_r, 4), "exit_price": px, "exit_at": now_iso,
            "resolved_at": now_iso, "updated_at": now_iso,
        }

    # 2) best price, then move the trailing stop only at an exec-TF close
    best = max(best, candle_high) if is_long else min(best, candle_low)
    fav_r = round(((best - fill) if is_long else (fill - best)) / r_unit, 3)
    upd: dict[str, Any] = {}
    if candle_close_ms % tf_ms == 0 and atr > 0:
        new_stop = max(active, best - mult * atr) if is_long else min(active, best + mult * atr)
        if new_stop != active:
            upd["trail_stop"] = round(new_stop, 10)
    if best != float(perf.get("trail_best") or fill):
        upd["trail_best"] = best
    if fav_r > prev_hi:
        upd["highest_r_reached"] = fav_r
    if lowest < prev_lo:
        upd["lowest_r_reached"] = lowest
    if upd:
        upd["updated_at"] = now_iso
        return upd
    return None
