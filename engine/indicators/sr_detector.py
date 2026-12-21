from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view


@dataclass(frozen=True)
class PivotPoint:
    index: int
    ts_ms: int
    price: float
    kind: str  # "HIGH" | "LOW"


@dataclass(frozen=True)
class SRZone:
    low: float
    high: float
    kind: str  # "SUPPORT" | "RESISTANCE"
    touches: int
    last_touch_idx: int
    is_major: bool = False

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2.0

    def to_overlay_dict(self) -> dict[str, float | int | bool]:
        return {
            "low": round(self.low, 8),
            "high": round(self.high, 8),
            "strength": self.touches,
            "is_major": self.is_major,
        }


def detect_confirmed_pivots(df: pd.DataFrame, window_n: int = 5) -> list[PivotPoint]:
    """
    Detects swing high/low pivots with STRICT anti-lookahead:
    A pivot at index `i` is only confirmed when `i + window_n <= len(df) - 1`.

    Vectorized (NumPy sliding windows); output is identical to the original per-bar loop
    (`_detect_confirmed_pivots_loop`, kept as the test reference): same comparisons, same
    NaN behaviour, same ordering (by index, HIGH before LOW).
    """
    n = len(df)
    if n < 2 * window_n + 1:
        return []
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    ts = df["ts_ms"].to_numpy()
    return pivots_from_arrays(highs, lows, ts, window_n)


def pivots_from_arrays(highs: np.ndarray, lows: np.ndarray, ts: np.ndarray, window_n: int) -> list[PivotPoint]:
    n = len(highs)
    if n < 2 * window_n + 1:
        return []
    w = window_n
    hw = sliding_window_view(highs, w)  # hw[k] = highs[k : k + w]
    lw = sliding_window_view(lows, w)
    # np.max/np.min propagate NaN exactly like ndarray.max()/min() in the loop version
    h_max = hw.max(axis=1)
    l_min = lw.min(axis=1)
    idx = np.arange(w, n - w)
    hi = highs[idx]
    lo = lows[idx]
    left_h = h_max[idx - w]
    right_h = h_max[idx + 1]
    left_l = l_min[idx - w]
    right_l = l_min[idx + 1]
    is_high = (hi > left_h) & (hi >= right_h)
    is_low = (lo < left_l) & (lo <= right_l)

    pivots: list[PivotPoint] = []
    for i, ih, il in zip(idx[is_high | is_low].tolist(), is_high[is_high | is_low].tolist(), is_low[is_high | is_low].tolist()):
        if ih:
            pivots.append(PivotPoint(index=i, ts_ms=int(ts[i]), price=float(highs[i]), kind="HIGH"))
        if il:
            pivots.append(PivotPoint(index=i, ts_ms=int(ts[i]), price=float(lows[i]), kind="LOW"))
    return pivots


def _detect_confirmed_pivots_loop(df: pd.DataFrame, window_n: int = 5) -> list[PivotPoint]:
    """
    Detects swing high/low pivots with STRICT anti-lookahead:
    A pivot at index `i` is only confirmed when `i + window_n <= len(df) - 1`.
    """
    n = len(df)
    if n < 2 * window_n + 1:
        return []

    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    ts = df["ts_ms"].to_numpy()
    pivots: list[PivotPoint] = []

    for i in range(window_n, n - window_n):
        left_h = highs[i - window_n : i]
        right_h = highs[i + 1 : i + window_n + 1]
        if highs[i] > left_h.max() and highs[i] >= right_h.max():
            pivots.append(PivotPoint(index=i, ts_ms=int(ts[i]), price=float(highs[i]), kind="HIGH"))

        left_l = lows[i - window_n : i]
        right_l = lows[i + 1 : i + window_n + 1]
        if lows[i] < left_l.min() and lows[i] <= right_l.min():
            pivots.append(PivotPoint(index=i, ts_ms=int(ts[i]), price=float(lows[i]), kind="LOW"))

    return pivots


def build_sr_zones(
    df: pd.DataFrame,
    window_n: int = 5,
    merge_atr_mult: float = 0.5,
    major_min_touches: int = 3,
    is_higher_tf: bool = False,
    max_zone_width_atr: float = 1.0,
) -> list[SRZone]:
    """Clusters confirmed swing pivots within `merge_atr_mult * ATR(14)` of the cluster mean
    while keeping each zone width <= `max_zone_width_atr * ATR(14)`."""
    if df.empty or "atr_14" not in df.columns:
        return []
    last_atr = float(df["atr_14"].iloc[-1])
    if pd.isna(last_atr) or last_atr <= 0:
        return []

    radius = merge_atr_mult * last_atr
    max_width = max_zone_width_atr * last_atr
    pivots = detect_confirmed_pivots(df, window_n=window_n)
    if not pivots:
        return []

    # Sort by price so nearby levels cluster deterministically without chaining drift
    sorted_pivots = sorted(pivots, key=lambda p: p.price)
    clusters: list[list[PivotPoint]] = []
    for p in sorted_pivots:
        if not clusters:
            clusters.append([p])
            continue
        cur = clusters[-1]
        cluster_mean = sum(x.price for x in cur) / len(cur)
        within_radius = abs(p.price - cluster_mean) <= radius
        within_width = (p.price - cur[0].price) <= max_width + 1e-12
        if within_radius and within_width:
            cur.append(p)
        else:
            clusters.append([p])

    last_close = float(df["close"].iloc[-1])
    zones: list[SRZone] = []
    for cluster in clusters:
        z_low = min(p.price for p in cluster)
        z_high = max(p.price for p in cluster)
        # Ensure non-zero thickness for clean overlay & touch checks without exceeding max_width
        if z_high == z_low:
            pad = min(radius * 0.25, max_width * 0.5)
            z_low -= pad
            z_high += pad
        mid = (z_low + z_high) / 2.0
        kind = "SUPPORT" if mid <= last_close else "RESISTANCE"
        touches = len(cluster)
        last_idx = max(p.index for p in cluster)
        zones.append(
            SRZone(
                low=z_low,
                high=z_high,
                kind=kind,
                touches=touches,
                last_touch_idx=last_idx,
                is_major=(is_higher_tf and touches >= major_min_touches),
            )
        )

    zones.sort(key=lambda z: (z.touches, z.last_touch_idx), reverse=True)
    return zones


def nearest_confirmed_swing(
    df: pd.DataFrame, direction: str, window_n: int = 5
) -> float | None:
    """Returns the most recent confirmed swing low (LONG) or swing high (SHORT)."""
    pivots = detect_confirmed_pivots(df, window_n=window_n)
    target_kind = "LOW" if direction == "LONG" else "HIGH"
    matching = [p for p in pivots if p.kind == target_kind]
    if not matching:
        return None
    return matching[-1].price
