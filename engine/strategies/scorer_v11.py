"""v1.1 6-Component Deterministic Technical Scorer (PLAN_V1.1 §6.6 SC1)."""
from __future__ import annotations

from typing import Any

import pandas as pd

DEFAULT_V11_WEIGHTS: dict[str, float] = {
    "trend_mtf": 0.20,
    "zone_quality": 0.30,
    "trigger": 0.15,
    "momentum": 0.10,
    "room_risk": 0.15,
    "participation": 0.10,
}


def score_trend_mtf_v11(
    *,
    direction: str,
    bias_trend: str,
    setup_struct_trend: str,
    has_aligned_event: bool,
    exec_close: float,
    exec_ema20: float,
    exec_micro_choch: bool,
) -> tuple[float, dict[str, float]]:
    aligned_dir = "UP" if direction == "LONG" else "DOWN"
    pts: dict[str, float] = {}

    if bias_trend == aligned_dir:
        pts["bias"] = 40.0
    elif bias_trend == "NEUTRAL":
        pts["bias"] = 20.0
    else:
        pts["bias"] = 0.0

    if setup_struct_trend == aligned_dir:
        pts["setup_structure"] = 35.0
    elif setup_struct_trend == "RANGE" and has_aligned_event:
        pts["setup_structure"] = 20.0
    elif setup_struct_trend == "RANGE":
        pts["setup_structure"] = 10.0
    else:
        pts["setup_structure"] = 0.0

    ema_ok = (exec_close > exec_ema20) if direction == "LONG" else (exec_close < exec_ema20)
    pts["exec_ema20"] = 15.0 if ema_ok else 0.0
    pts["exec_micro_choch"] = 10.0 if exec_micro_choch else 0.0

    return min(100.0, sum(pts.values())), pts


def score_zone_quality_v11(
    *,
    is_breakout: bool,
    confluence_count: int,
    has_fresh_ob: bool,
    zone_width_atr: float,
    sr_touches: int,
    fib_depth: float | None,
    sr_touches_bonus: bool = True,
) -> tuple[float, dict[str, float]]:
    """`sr_touches_bonus=False` (live default since v1.1.0-dev.2): Tahap C E2 found sr_touches has
    NEGATIVE IC (-0.14), so many touches no longer add zone-quality points."""
    pts: dict[str, float] = {}
    if is_breakout:
        pts["breakout_displacement"] = 35.0
    else:
        if confluence_count >= 3:
            pts["confluence"] = 50.0
        elif confluence_count == 2:
            pts["confluence"] = 35.0
        else:
            pts["confluence"] = 15.0
        pts["fresh_ob"] = 15.0 if has_fresh_ob else 0.0
        if fib_depth is not None:
            if 0.5 <= fib_depth <= 0.618:
                pts["fib_depth"] = 10.0
            elif (0.382 <= fib_depth < 0.5) or (0.618 < fib_depth <= 0.786):
                pts["fib_depth"] = 5.0
            else:
                pts["fib_depth"] = 0.0

    if zone_width_atr <= 0.5:
        pts["zone_width"] = 10.0
    elif zone_width_atr <= 1.0:
        pts["zone_width"] = 5.0
    else:
        pts["zone_width"] = 0.0

    if not sr_touches_bonus:
        pts["sr_touches"] = 0.0
    elif sr_touches >= 3:
        pts["sr_touches"] = 15.0
    elif sr_touches == 2:
        pts["sr_touches"] = 8.0
    else:
        pts["sr_touches"] = 0.0

    return min(100.0, sum(pts.values())), pts


def score_trigger_v11(
    *,
    trigger_type: str | None,
    body_atr: float,
    close_location: float,
    vol_ratio: float,
) -> tuple[float, dict[str, float]]:
    pts: dict[str, float] = {}
    if trigger_type == "engulfing":
        pts["type"] = 45.0
    elif trigger_type in {"break_prev_high", "breakout_close"}:
        pts["type"] = 30.0
    elif trigger_type == "rejection_close":
        pts["type"] = 20.0
    else:  # limit_watch
        pts["type"] = 15.0

    if 0.5 <= body_atr <= 1.2:
        pts["body_atr"] = 25.0
    elif 0.3 <= body_atr <= 1.5:
        pts["body_atr"] = 10.0
    else:
        pts["body_atr"] = 0.0

    pts["close_location"] = 15.0 if close_location >= 0.75 else 0.0

    if vol_ratio >= 1.5:
        pts["volume"] = 15.0
    elif vol_ratio >= 1.0:
        pts["volume"] = 8.0
    else:
        pts["volume"] = 0.0

    return min(100.0, sum(pts.values())), pts


def score_momentum_v11(
    *,
    direction: str,
    rsi_tail: list[float],
    macd_hist_now: float,
    macd_hist_prev: float,
    adx_setup: float,
) -> tuple[float, dict[str, float]]:
    pts: dict[str, float] = {}
    rsi_now = rsi_tail[-1] if rsi_tail else 50.0
    rsi_prev = rsi_tail[-2] if len(rsi_tail) >= 2 else rsi_now
    prior_3 = rsi_tail[-4:-1] if len(rsi_tail) >= 2 else []

    if direction == "LONG":
        rose_from_os = any(r < 40.0 for r in prior_3) and rsi_now > rsi_prev
        mid_rising = (40.0 <= rsi_now <= 60.0) and rsi_now > rsi_prev
        if rose_from_os or mid_rising:
            pts["rsi"] = 40.0
        elif 60.0 < rsi_now <= 70.0:
            pts["rsi"] = 15.0
        else:
            pts["rsi"] = 0.0
        pts["macd_slope"] = 30.0 if macd_hist_now > macd_hist_prev else 0.0
        pts["macd_sign"] = 10.0 if macd_hist_now > 0 else 0.0
    else:
        fell_from_ob = any(r > 60.0 for r in prior_3) and rsi_now < rsi_prev
        mid_falling = (40.0 <= rsi_now <= 60.0) and rsi_now < rsi_prev
        if fell_from_ob or mid_falling:
            pts["rsi"] = 40.0
        elif 30.0 <= rsi_now < 40.0:
            pts["rsi"] = 15.0
        else:
            pts["rsi"] = 0.0
        pts["macd_slope"] = 30.0 if macd_hist_now < macd_hist_prev else 0.0
        pts["macd_sign"] = 10.0 if macd_hist_now < 0 else 0.0

    pts["adx_setup"] = 20.0 if adx_setup >= 20.0 else 0.0
    return min(100.0, sum(pts.values())), pts


def score_room_risk_v11(
    *,
    rr_tp2: float,
    headroom_r: float | None,
    headroom_known: bool,
    sl_atr_mult: float,
    fees_r: float,
) -> tuple[float, dict[str, float]]:
    pts: dict[str, float] = {}
    if rr_tp2 >= 3.0:
        pts["rr_tp2"] = 40.0
    elif rr_tp2 >= 2.5:
        pts["rr_tp2"] = 30.0
    elif rr_tp2 >= 2.0:
        pts["rr_tp2"] = 20.0
    else:
        pts["rr_tp2"] = 10.0

    if not headroom_known or headroom_r is None:
        pts["headroom"] = 10.0
    elif headroom_r >= 2.5:
        pts["headroom"] = 30.0
    elif headroom_r >= 1.5:
        pts["headroom"] = 15.0
    else:
        pts["headroom"] = 0.0

    pts["sl_atr"] = 20.0 if 1.0 <= sl_atr_mult <= 3.0 else 5.0

    if fees_r <= 0.15:
        pts["fees"] = 10.0
    elif fees_r <= 0.25:
        pts["fees"] = 5.0
    else:
        pts["fees"] = 0.0

    return min(100.0, sum(pts.values())), pts


def score_participation_v11(
    *,
    direction: str,
    bos_vol_ratio: float,
    obv_slope_exec: float,
    healthy_pullback_vol: bool,
) -> tuple[float, dict[str, float]]:
    pts: dict[str, float] = {}
    if bos_vol_ratio >= 2.0:
        pts["bos_volume"] = 40.0
    elif bos_vol_ratio >= 1.5:
        pts["bos_volume"] = 25.0
    else:
        pts["bos_volume"] = 0.0

    obv_ok = (obv_slope_exec > 0) if direction == "LONG" else (obv_slope_exec < 0)
    pts["obv_slope"] = 30.0 if obv_ok else 0.0
    pts["pullback_vol"] = 30.0 if healthy_pullback_vol else 0.0

    return min(100.0, sum(pts.values())), pts


def compute_technical_score_v11(
    sub_scores: dict[str, float],
    params: dict[str, Any],
    market: str | None = None,
) -> tuple[float, dict[str, float]]:
    sw = params.get("scoring_weights", {}).get("technical_v11", {})
    # Support per-market weights (Tahap C E3) or flat default weights
    if market and isinstance(sw.get(market), dict):
        w = {k: float(sw[market].get(k, DEFAULT_V11_WEIGHTS[k])) for k in DEFAULT_V11_WEIGHTS}
    else:
        w = {k: float(sw.get(k, DEFAULT_V11_WEIGHTS[k])) for k in DEFAULT_V11_WEIGHTS}
    total_w = sum(w.values()) or 1.0
    norm_w = {k: v / total_w for k, v in w.items()}
    total = sum(norm_w[k] * float(sub_scores.get(k, 0.0)) for k in norm_w)
    return round(min(100.0, max(0.0, total)), 2), {k: round(v, 4) for k, v in norm_w.items()}


def is_healthy_pullback_volume(
    setup_df: pd.DataFrame, origin_idx: int, extreme_idx: int
) -> bool:
    """True when mean volume during pullback bars is strictly lower than mean volume during impulse bars."""
    if setup_df.empty or "volume" not in setup_df.columns:
        return False
    imp_slice = setup_df["volume"].iloc[max(0, origin_idx) : extreme_idx + 1]
    pb_slice = setup_df["volume"].iloc[extreme_idx + 1 :]
    if imp_slice.empty or pb_slice.empty:
        return False
    return float(pb_slice.mean()) < float(imp_slice.mean())
