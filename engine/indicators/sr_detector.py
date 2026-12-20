from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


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
