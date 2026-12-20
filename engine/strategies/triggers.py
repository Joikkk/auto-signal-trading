"""Deterministic Exec-TF triggers, anti-chase, and breakout retest logic (PLAN_V1.1 §6.3 T1–T5)."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

import pandas as pd

from engine.indicators.fibonacci import FibRetracement
from engine.indicators.sr_detector import SRZone


@dataclass(frozen=True)
class TriggerResult:
    passed: bool
    trigger_type: str | None  # "engulfing" | "break_prev_high" | "breakout_close"
    body_atr: float
    close_location: float
    vol_ratio: float
    touch_bar_offset: int | None  # 0 = current bar, 1 = prev bar, etc.
    retrace_depth: float | None
    reject_reason: str | None = None


@dataclass(frozen=True)
class BreakoutSetup:
    direction: str  # "LONG" | "SHORT"
    break_idx: int
    break_ts_ms: int
    broken_level: float
    zone_low: float
    zone_high: float
    sr_touches: int
    bos_body_ratio: float
    bos_vol_ratio: float
    entry_mode: str  # "retest" | "close"


def make_setup_set_id(
    symbol: str,
    strategy_type: str,
    direction: str,
    event_ts_ms: int,
    zone_low: float,
    zone_high: float,
) -> str:
    """T4: Deterministic identifier for (event + zone + direction) so each setup emits at most 1 signal."""
    raw = f"{symbol}|{strategy_type}|{direction}|{event_ts_ms}|{zone_low:.6f}|{zone_high:.6f}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def evaluate_trigger_t1_t3(
    edf: pd.DataFrame,
    *,
    direction: str,
    zone_low: float,
    zone_high: float,
    params: dict[str, Any],
    fib: FibRetracement | None = None,
    require_retrace_depth: bool = True,
) -> TriggerResult:
    """
    Evaluates T1 (zone touch window + hold), T2 (anti-chase), and T3 (confirmation candle)
    on the latest closed Exec TF candle.
    """
    if len(edf) < 3 or "atr_14" not in edf.columns:
        return TriggerResult(False, None, 0.0, 0.0, 0.0, None, None, "insufficient_exec_bars")

    trig_cfg = params.get("trigger", {})
    ac_cfg = params.get("anti_chase", {})

    touch_window = int(trig_cfg.get("touch_window_bars", 3))
    trig_mode = str(trig_cfg.get("type", "either"))
    min_body_atr = float(trig_cfg.get("min_body_atr", 0.3))
    max_body_atr = float(trig_cfg.get("max_body_atr", 1.5))
    close_loc_min = float(trig_cfg.get("close_location_min", 0.6))
    min_vol_ratio = float(trig_cfg.get("min_vol_ratio", 1.0))

    ac_enabled = bool(ac_cfg.get("enabled", True))
    min_retrace = float(ac_cfg.get("min_retrace", 0.236))
    max_above_atr = float(ac_cfg.get("max_close_above_zone_atr", 0.5))
    rsi_max_long = float(ac_cfg.get("rsi_max_long", 70.0))
    rsi_min_short = float(ac_cfg.get("rsi_min_short", 30.0))

    cur = edf.iloc[-1]
    prev = edf.iloc[-2]
    atr_exec = float(cur["atr_14"]) if pd.notna(cur["atr_14"]) else 0.0
    if atr_exec <= 0:
        return TriggerResult(False, None, 0.0, 0.0, 0.0, None, None, "invalid_atr_exec")

    c_open = float(cur["open"])
    c_high = float(cur["high"])
    c_low = float(cur["low"])
    c_close = float(cur["close"])
    p_open = float(prev["open"])
    p_high = float(prev["high"])
    p_low = float(prev["low"])
    p_close = float(prev["close"])

    body = abs(c_close - c_open)
    rng = max(c_high - c_low, 1e-12)
    body_atr = body / atr_exec
    close_loc = ((c_close - c_low) / rng) if direction == "LONG" else ((c_high - c_close) / rng)
    vol_ratio = float(cur["vol_ratio"]) if "vol_ratio" in edf.columns and pd.notna(cur["vol_ratio"]) else 0.0
    rsi_val = float(cur["rsi_14"]) if "rsi_14" in edf.columns and pd.notna(cur["rsi_14"]) else 50.0

    # --- T1: Zone touch within last `touch_window` bars and no invalidating close since touch ---
    n = len(edf)
    start_idx = max(0, n - touch_window)
    touch_idx: int | None = None
    for idx in range(start_idx, n):
        row = edf.iloc[idx]
        if direction == "LONG":
            if float(row["low"]) <= zone_high:
                touch_idx = idx
                break
        else:
            if float(row["high"]) >= zone_low:
                touch_idx = idx
                break

    if touch_idx is None:
        return TriggerResult(False, None, body_atr, close_loc, vol_ratio, None, None, "t1_no_zone_touch")

    for idx in range(touch_idx, n):
        row_close = float(edf.iloc[idx]["close"])
        if direction == "LONG" and row_close < zone_low - 0.1 * atr_exec:
            return TriggerResult(False, None, body_atr, close_loc, vol_ratio, n - 1 - touch_idx, None, "t1_closed_below_zone")
        if direction == "SHORT" and row_close > zone_high + 0.1 * atr_exec:
            return TriggerResult(False, None, body_atr, close_loc, vol_ratio, n - 1 - touch_idx, None, "t1_closed_above_zone")

    touch_offset = n - 1 - touch_idx

    # --- T2: Anti-chase ---
    r_depth: float | None = fib.depth(c_close) if fib is not None else None
    if ac_enabled:
        if require_retrace_depth and r_depth is not None and r_depth < min_retrace:
            return TriggerResult(False, None, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t2_shallow_retrace")
        if direction == "LONG":
            if c_close > zone_high + max_above_atr * atr_exec:
                return TriggerResult(False, None, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t2_close_too_far_above_zone")
            if rsi_val > rsi_max_long:
                return TriggerResult(False, None, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t2_rsi_overbought")
        else:
            if c_close < zone_low - max_above_atr * atr_exec:
                return TriggerResult(False, None, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t2_close_too_far_below_zone")
            if rsi_val < rsi_min_short:
                return TriggerResult(False, None, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t2_rsi_oversold")

    # --- T3: Confirmation candle ---
    prev_body = abs(p_close - p_open)
    if direction == "LONG":
        is_engulfing = (p_close < p_open) and (c_close > c_open) and (c_open <= p_close) and (c_close >= p_open) and (body >= prev_body)
        is_break_prev = (c_close > c_open) and (c_close > p_high)
    else:
        is_engulfing = (p_close > p_open) and (c_close < c_open) and (c_open >= p_close) and (c_close <= p_open) and (body >= prev_body)
        is_break_prev = (c_close < c_open) and (c_close < p_low)

    matched_type: str | None = None
    if trig_mode == "engulfing":
        matched_type = "engulfing" if is_engulfing else None
    elif trig_mode == "break_prev_high":
        matched_type = "break_prev_high" if is_break_prev else None
    else:  # "either" — prefer engulfing label when both match
        if is_engulfing:
            matched_type = "engulfing"
        elif is_break_prev:
            matched_type = "break_prev_high"

    if matched_type is None:
        return TriggerResult(False, None, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t3_no_confirmation_pattern")

    if body_atr < min_body_atr:
        return TriggerResult(False, matched_type, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t3_body_too_small")
    if body_atr > max_body_atr:
        return TriggerResult(False, matched_type, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t3_body_too_large")
    if close_loc < close_loc_min:
        return TriggerResult(False, matched_type, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t3_weak_close_location")
    if vol_ratio < min_vol_ratio:
        return TriggerResult(False, matched_type, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t3_low_volume")

    return TriggerResult(
        passed=True,
        trigger_type=matched_type,
        body_atr=round(body_atr, 4),
        close_location=round(close_loc, 4),
        vol_ratio=round(vol_ratio, 4),
        touch_bar_offset=touch_offset,
        retrace_depth=round(r_depth, 4) if r_depth is not None else None,
        reject_reason=None,
    )
