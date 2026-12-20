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
    allow_rejection = bool(trig_cfg.get("allow_rejection_candle", False))
    soft_vol_gate = bool(trig_cfg.get("soft_volume_gate", False))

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
        is_rejection = (c_close > c_open) and (close_loc >= close_loc_min)
    else:
        is_engulfing = (p_close > p_open) and (c_close < c_open) and (c_open >= p_close) and (c_close <= p_open) and (body >= prev_body)
        is_break_prev = (c_close < c_open) and (c_close < p_low)
        is_rejection = (c_close < c_open) and (close_loc >= close_loc_min)

    matched_type: str | None = None
    if trig_mode == "engulfing":
        matched_type = "engulfing" if is_engulfing else None
    elif trig_mode == "break_prev_high":
        matched_type = "break_prev_high" if is_break_prev else None
    else:  # "either" — prefer engulfing > break_prev_high > optional rejection_close
        if is_engulfing:
            matched_type = "engulfing"
        elif is_break_prev:
            matched_type = "break_prev_high"
        elif allow_rejection and is_rejection:
            matched_type = "rejection_close"

    if matched_type is None:
        return TriggerResult(False, None, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t3_no_confirmation_pattern")

    if body_atr < min_body_atr:
        return TriggerResult(False, matched_type, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t3_body_too_small")
    if body_atr > max_body_atr:
        return TriggerResult(False, matched_type, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t3_body_too_large")
    if close_loc < close_loc_min:
        return TriggerResult(False, matched_type, body_atr, close_loc, vol_ratio, touch_offset, r_depth, "t3_weak_close_location")
    if not soft_vol_gate and vol_ratio < min_vol_ratio:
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


def evaluate_watch_zone_limit(
    edf: pd.DataFrame,
    *,
    direction: str,
    zone_low: float,
    zone_high: float,
    params: dict[str, Any],
    fib: FibRetracement | None = None,
) -> TriggerResult:
    """
    Saran 2 (Watch Zone / Limit Order): when price has not yet touched an active valid
    confluence zone but is approaching within `entry.watch_zone_max_dist_atr * ATR_exec`,
    allows emitting a limit-order plan (`entry_style='limit_watch'`).
    """
    if len(edf) < 3 or "atr_14" not in edf.columns:
        return TriggerResult(False, None, 0.0, 0.0, 0.0, None, None, "insufficient_exec_bars")

    entry_cfg = params.get("entry", {})
    ac_cfg = params.get("anti_chase", {})
    max_dist_atr = float(entry_cfg.get("watch_zone_max_dist_atr", 2.5))
    rsi_max_long = float(ac_cfg.get("rsi_max_long", 70.0))
    rsi_min_short = float(ac_cfg.get("rsi_min_short", 30.0))

    cur = edf.iloc[-1]
    atr_exec = float(cur["atr_14"]) if pd.notna(cur["atr_14"]) else 0.0
    if atr_exec <= 0:
        return TriggerResult(False, None, 0.0, 0.0, 0.0, None, None, "invalid_atr_exec")

    c_open = float(cur["open"])
    c_high = float(cur["high"])
    c_low = float(cur["low"])
    c_close = float(cur["close"])
    body = abs(c_close - c_open)
    rng = max(c_high - c_low, 1e-12)
    body_atr = body / atr_exec
    close_loc = ((c_close - c_low) / rng) if direction == "LONG" else ((c_high - c_close) / rng)
    vol_ratio = float(cur["vol_ratio"]) if "vol_ratio" in edf.columns and pd.notna(cur["vol_ratio"]) else 0.0
    rsi_val = float(cur["rsi_14"]) if "rsi_14" in edf.columns and pd.notna(cur["rsi_14"]) else 50.0
    r_depth: float | None = fib.depth(c_close) if fib is not None else None

    if direction == "LONG":
        if not (zone_high < c_close <= zone_high + max_dist_atr * atr_exec):
            return TriggerResult(False, None, body_atr, close_loc, vol_ratio, None, r_depth, "watch_out_of_range")
        if rsi_val > rsi_max_long:
            return TriggerResult(False, None, body_atr, close_loc, vol_ratio, None, r_depth, "t2_rsi_overbought")
    else:
        if not (zone_low - max_dist_atr * atr_exec <= c_close < zone_low):
            return TriggerResult(False, None, body_atr, close_loc, vol_ratio, None, r_depth, "watch_out_of_range")
        if rsi_val < rsi_min_short:
            return TriggerResult(False, None, body_atr, close_loc, vol_ratio, None, r_depth, "t2_rsi_oversold")

    return TriggerResult(
        passed=True,
        trigger_type="limit_watch",
        body_atr=round(body_atr, 4),
        close_location=round(close_loc, 4),
        vol_ratio=round(vol_ratio, 4),
        touch_bar_offset=None,
        retrace_depth=round(r_depth, 4) if r_depth is not None else None,
        reject_reason=None,
    )


def detect_breakout_setup(
    setup_df: pd.DataFrame,
    *,
    direction: str,
    setup_sr_zones: list[SRZone],
    params: dict[str, Any],
) -> BreakoutSetup | None:
    """
    T5: Detects a valid Setup-TF breakout (breaking an S&R zone with touches >= 2 OR 20-bar high/low
    with strong body/range and volume).
    - In `entry_mode == 'retest'` (default): looks back up to `retest_max_setup_bars` bars, builds
      the retest zone [broken_level ± 0.25 * ATR_setup], and invalidates if any subsequent Setup
      close falls back beyond the retest zone.
    - In `entry_mode == 'close'`: requires the breakout on the latest Setup bar.
    """
    n = len(setup_df)
    if n < 22 or "atr_14" not in setup_df.columns:
        return None

    b_cfg = params.get("strategies", {}).get("breakout", {})
    entry_mode = str(b_cfg.get("entry_mode", "retest"))
    max_bars = int(b_cfg.get("retest_max_setup_bars", 5))
    min_body_ratio = float(b_cfg.get("min_body_range_ratio", 0.60))
    min_vol_ratio = float(b_cfg.get("min_volume_ratio", 1.8))

    opens = setup_df["open"].to_numpy()
    highs = setup_df["high"].to_numpy()
    lows = setup_df["low"].to_numpy()
    closes = setup_df["close"].to_numpy()
    ts = setup_df["ts_ms"].to_numpy()
    atrs = setup_df["atr_14"].to_numpy()
    vols = setup_df["vol_ratio"].to_numpy() if "vol_ratio" in setup_df.columns else None

    # Candidate break bars: latest bar only for 'close', or [n - 1 - max_bars .. n - 1] for 'retest'
    # Note: age = (n - 1) - b; valid if age <= max_bars (for retest, b <= n - 1)
    start_b = (n - 1) if entry_mode == "close" else max(20, n - 1 - max_bars)
    opp_kind = "RESISTANCE" if direction == "LONG" else "SUPPORT"
    qualifying_zones = [z for z in setup_sr_zones if z.kind == opp_kind and z.touches >= 2]

    for b in range(n - 1, start_b - 1, -1):
        atr_b = float(atrs[b]) if pd.notna(atrs[b]) else 0.0
        if atr_b <= 0:
            continue
        body = abs(float(closes[b]) - float(opens[b]))
        rng = max(float(highs[b]) - float(lows[b]), 1e-12)
        body_ratio = body / rng
        vol_ratio = float(vols[b]) if vols is not None and pd.notna(vols[b]) else 0.0
        if body_ratio < min_body_ratio or vol_ratio < min_vol_ratio:
            continue

        c_b = float(closes[b])
        c_prev = float(closes[b - 1])
        prior_20_high = float(highs[b - 20 : b].max())
        prior_20_low = float(lows[b - 20 : b].min())

        broken_level: float | None = None
        sr_touches = 0

        if direction == "LONG":
            # Prefer S&R zone break with touches >= 2; fallback to 20-bar high break
            for z in qualifying_zones:
                if c_b > z.high and c_prev <= z.high:
                    broken_level = z.high
                    sr_touches = z.touches
                    break
            if broken_level is None and c_b > prior_20_high and c_prev <= prior_20_high:
                broken_level = prior_20_high
                sr_touches = 1
        else:
            for z in qualifying_zones:
                if c_b < z.low and c_prev >= z.low:
                    broken_level = z.low
                    sr_touches = z.touches
                    break
            if broken_level is None and c_b < prior_20_low and c_prev >= prior_20_low:
                broken_level = prior_20_low
                sr_touches = 1

        if broken_level is None:
            continue

        zone_low = broken_level - 0.25 * atr_b
        zone_high = broken_level + 0.25 * atr_b

        # Invalidation check for subsequent Setup bars closing back inside broken range
        invalidated = False
        for j in range(b + 1, n):
            if direction == "LONG" and float(closes[j]) < zone_low:
                invalidated = True
                break
            if direction == "SHORT" and float(closes[j]) > zone_high:
                invalidated = True
                break
        if invalidated:
            continue

        return BreakoutSetup(
            direction=direction,
            break_idx=b,
            break_ts_ms=int(ts[b]),
            broken_level=broken_level,
            zone_low=zone_low,
            zone_high=zone_high,
            sr_touches=sr_touches,
            bos_body_ratio=round(body_ratio, 4),
            bos_vol_ratio=round(vol_ratio, 4),
            entry_mode=entry_mode,
        )

    return None
