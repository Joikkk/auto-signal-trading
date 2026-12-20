"""Deterministic anti-lookahead market structure detection (PLAN_V1.1 §6.2 S1–S3)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from engine.indicators.sr_detector import PivotPoint, detect_confirmed_pivots


@dataclass(frozen=True)
class StructureEvent:
    event_type: str  # "BOS" | "CHOCH"
    direction: str  # "LONG" | "SHORT"
    break_idx: int
    break_ts_ms: int
    broken_level: float
    broken_pivot_idx: int


@dataclass(frozen=True)
class ImpulseLeg:
    direction: str  # "LONG" | "SHORT"
    origin_idx: int
    origin_price: float
    extreme_idx: int
    extreme_price: float
    extreme_confirmed: bool
    range_atr: float
    bos_body_ratio: float
    bos_vol_ratio: float
    valid: bool
    reject_reason: str | None = None


def get_pivot_window(role: str, params: dict[str, Any] | None = None) -> int:
    """Returns role-specific pivot confirmation window N (bias=5, setup=5, exec=3)."""
    defaults = {"bias": 5, "setup": 5, "exec": 3}
    if params:
        cfg = params.get("structure", {}).get("pivot_n", {})
        if role in cfg:
            return int(cfg[role])
    return defaults.get(role, 5)


def get_role_pivots(
    df: pd.DataFrame,
    role: str = "setup",
    params: dict[str, Any] | None = None,
    window_n: int | None = None,
) -> list[PivotPoint]:
    """Detects confirmed pivots with strict anti-lookahead (index i valid only at bar >= i + N)."""
    n = window_n if window_n is not None else get_pivot_window(role, params)
    return detect_confirmed_pivots(df, window_n=n)


def structural_trend_from_pivots(pivots: list[PivotPoint]) -> str:
    """Computes structural trend ('UP' | 'DOWN' | 'RANGE') from the last 2 confirmed H/L pivots."""
    highs = [p for p in pivots if p.kind == "HIGH"]
    lows = [p for p in pivots if p.kind == "LOW"]
    if len(highs) < 2 or len(lows) < 2:
        return "RANGE"
    h1, h2 = highs[-2].price, highs[-1].price
    l1, l2 = lows[-2].price, lows[-1].price
    if h2 > h1 and l2 > l1:
        return "UP"
    if h2 < h1 and l2 < l1:
        return "DOWN"
    return "RANGE"


def detect_structural_trend(
    df: pd.DataFrame,
    window_n: int = 5,
) -> str:
    """Detects structural trend on closed candles using confirmed pivots."""
    pivots = detect_confirmed_pivots(df, window_n=window_n)
    return structural_trend_from_pivots(pivots)


def bias_gate_passes(direction: str, bias_trend: str) -> bool:
    """S1 hard gate: reject if Bias TF EMA trend is strictly opposite the evaluation direction."""
    if direction == "LONG" and bias_trend == "DOWN":
        return False
    if direction == "SHORT" and bias_trend == "UP":
        return False
    return True


def detect_bos_choch(
    df: pd.DataFrame,
    direction: str,
    window_n: int = 5,
    max_event_age_bars: int = 30,
    allow_choch: bool = True,
) -> StructureEvent | None:
    """
    S2: Detects the most recent close-only BOS or ChoCH on Setup TF within the last
    `max_event_age_bars` bars, using strictly confirmed pivots (index + window_n <= bar_idx).
    """
    n = len(df)
    if n < 2 * window_n + 2:
        return None

    all_pivots = detect_confirmed_pivots(df, window_n=window_n)
    if not all_pivots:
        return None

    closes = df["close"].to_numpy()
    ts = df["ts_ms"].to_numpy()
    start_b = max(1, n - max_event_age_bars)
    latest_event: StructureEvent | None = None

    for b in range(start_b, n):
        confirmed = [p for p in all_pivots if p.index + window_n <= b]
        if not confirmed:
            continue
        trend_at_b = structural_trend_from_pivots(confirmed)

        if direction == "LONG":
            highs = [p for p in confirmed if p.kind == "HIGH"]
            if not highs:
                continue
            target = highs[-1]
            if float(closes[b]) > target.price and float(closes[b - 1]) <= target.price:
                etype = "CHOCH" if trend_at_b == "DOWN" else "BOS"
                if etype == "CHOCH" and not allow_choch:
                    continue
                latest_event = StructureEvent(
                    event_type=etype,
                    direction="LONG",
                    break_idx=b,
                    break_ts_ms=int(ts[b]),
                    broken_level=target.price,
                    broken_pivot_idx=target.index,
                )
        else:
            lows = [p for p in confirmed if p.kind == "LOW"]
            if not lows:
                continue
            target = lows[-1]
            if float(closes[b]) < target.price and float(closes[b - 1]) >= target.price:
                etype = "CHOCH" if trend_at_b == "UP" else "BOS"
                if etype == "CHOCH" and not allow_choch:
                    continue
                latest_event = StructureEvent(
                    event_type=etype,
                    direction="SHORT",
                    break_idx=b,
                    break_ts_ms=int(ts[b]),
                    broken_level=target.price,
                    broken_pivot_idx=target.index,
                )

    return latest_event


def detect_impulse(
    df: pd.DataFrame,
    event: StructureEvent,
    window_n: int = 5,
    impulse_min_atr: float = 2.0,
    impulse_min_vol_ratio: float = 1.5,
) -> ImpulseLeg:
    """
    S3: Evaluates impulse displacement leg from a BOS/ChoCH event on Setup TF.
    Also determines whether the impulse extreme is already a confirmed pivot (anti-lookahead for Fib).
    """
    n = len(df)
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    opens = df["open"].to_numpy()
    closes = df["close"].to_numpy()

    b = event.break_idx
    p_idx = max(0, min(event.broken_pivot_idx, b))

    if event.direction == "LONG":
        origin_rel = int(lows[p_idx : b + 1].argmin())
        origin_idx = p_idx + origin_rel
        origin_price = float(lows[origin_idx])

        ext_rel = int(highs[b:n].argmax())
        extreme_idx = b + ext_rel
        extreme_price = float(highs[extreme_idx])
        span = extreme_price - origin_price
    else:
        origin_rel = int(highs[p_idx : b + 1].argmax())
        origin_idx = p_idx + origin_rel
        origin_price = float(highs[origin_idx])

        ext_rel = int(lows[b:n].argmin())
        extreme_idx = b + ext_rel
        extreme_price = float(lows[extreme_idx])
        span = origin_price - extreme_price

    atr_val = float(df["atr_14"].iloc[b]) if "atr_14" in df.columns and pd.notna(df["atr_14"].iloc[b]) else 0.0
    if atr_val <= 0 and "atr_14" in df.columns:
        valid_atrs = df["atr_14"].dropna()
        atr_val = float(valid_atrs.iloc[-1]) if not valid_atrs.empty else 0.0
    if atr_val <= 0:
        atr_val = max(float((df["high"] - df["low"]).mean()), 1e-12)

    range_atr = span / atr_val

    bos_body = abs(float(closes[b]) - float(opens[b]))
    bos_rng = max(float(highs[b]) - float(lows[b]), 1e-12)
    bos_body_ratio = bos_body / bos_rng
    bos_vol_ratio = (
        float(df["vol_ratio"].iloc[b])
        if "vol_ratio" in df.columns and pd.notna(df["vol_ratio"].iloc[b])
        else 0.0
    )

    confirmed_pivots = detect_confirmed_pivots(df, window_n=window_n)
    target_kind = "HIGH" if event.direction == "LONG" else "LOW"
    extreme_confirmed = any(
        p.kind == target_kind and p.index == extreme_idx and (p.index + window_n <= n - 1)
        for p in confirmed_pivots
    )

    reject_reason: str | None = None
    if range_atr < impulse_min_atr:
        reject_reason = f"impulse_range_lt_{impulse_min_atr}_atr"
    elif bos_body_ratio < 0.6 and bos_vol_ratio < impulse_min_vol_ratio:
        reject_reason = "bos_candle_weak_displacement"

    return ImpulseLeg(
        direction=event.direction,
        origin_idx=origin_idx,
        origin_price=origin_price,
        extreme_idx=extreme_idx,
        extreme_price=extreme_price,
        extreme_confirmed=extreme_confirmed,
        range_atr=round(range_atr, 4),
        bos_body_ratio=round(bos_body_ratio, 4),
        bos_vol_ratio=round(bos_vol_ratio, 4),
        valid=(reject_reason is None),
        reject_reason=reject_reason,
    )
