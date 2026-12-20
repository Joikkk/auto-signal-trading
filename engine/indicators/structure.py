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
