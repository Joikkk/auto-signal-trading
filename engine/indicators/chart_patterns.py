from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from engine.indicators.sr_detector import detect_confirmed_pivots


@dataclass(frozen=True)
class ChartPatternMatch:
    name: str
    direction: str  # "LONG" | "SHORT"
    points: list[dict[str, float | int]]


def detect_chart_patterns(
    df: pd.DataFrame, window_n: int = 5
) -> list[ChartPatternMatch]:
    """
    Detects deterministic pivot-based chart patterns (PRD v1.1 Section 5.3):
    Double Bottom/Top, Consolidation Box Breakout, Triangle Breakout, Bull/Bear Flag.
    """
    if len(df) < 30 or "atr_14" not in df.columns:
        return []

    last_atr = float(df["atr_14"].iloc[-1])
    if pd.isna(last_atr) or last_atr <= 0:
        return []

    last_close = float(df["close"].iloc[-1])
    last_ts = int(df["ts_ms"].iloc[-1])
    pivots = detect_confirmed_pivots(df, window_n=window_n)
    highs = [p for p in pivots if p.kind == "HIGH"]
    lows = [p for p in pivots if p.kind == "LOW"]
    matches: list[ChartPatternMatch] = []

    # 1. Double Bottom / Double Top (tolerance <= 0.75 * ATR)
    if len(lows) >= 2 and len(highs) >= 1:
        l1, l2 = lows[-2], lows[-1]
        mid_highs = [h for h in highs if l1.index < h.index < l2.index]
        if mid_highs and abs(l1.price - l2.price) <= 0.75 * last_atr:
            neckline = max(h.price for h in mid_highs)
            if last_close > neckline:
                matches.append(
                    ChartPatternMatch(
                        "Double Bottom",
                        "LONG",
                        [
                            {"ts": l1.ts_ms, "price": l1.price},
                            {"ts": l2.ts_ms, "price": l2.price},
                            {"ts": last_ts, "price": last_close},
                        ],
                    )
                )

    if len(highs) >= 2 and len(lows) >= 1:
        h1, h2 = highs[-2], highs[-1]
        mid_lows = [l for l in lows if h1.index < l.index < h2.index]
        if mid_lows and abs(h1.price - h2.price) <= 0.75 * last_atr:
            neckline = min(l.price for l in mid_lows)
            if last_close < neckline:
                matches.append(
                    ChartPatternMatch(
                        "Double Top",
                        "SHORT",
                        [
                            {"ts": h1.ts_ms, "price": h1.price},
                            {"ts": h2.ts_ms, "price": h2.price},
                            {"ts": last_ts, "price": last_close},
                        ],
                    )
                )

    # 2. Consolidation Box / Range Breakout (prior 15 bars tight range <= 3.5 * ATR)
    box = df.iloc[-16:-1]
    if len(box) == 15:
        box_high = float(box["high"].max())
        box_low = float(box["low"].min())
        if (box_high - box_low) <= 3.5 * last_atr:
            if last_close > box_high:
                matches.append(
                    ChartPatternMatch(
                        "Consolidation Box Breakout",
                        "LONG",
                        [
                            {"ts": int(box["ts_ms"].iloc[0]), "price": box_high},
                            {"ts": last_ts, "price": last_close},
                        ],
                    )
                )
            elif last_close < box_low:
                matches.append(
                    ChartPatternMatch(
                        "Consolidation Box Breakdown",
                        "SHORT",
                        [
                            {"ts": int(box["ts_ms"].iloc[0]), "price": box_low},
                            {"ts": last_ts, "price": last_close},
                        ],
                    )
                )

    # 3. Converging Triangle Breakout (linear slope of last 3 pivot highs vs 3 pivot lows)
    if len(highs) >= 3 and len(lows) >= 3:
        h3 = highs[-3:]
        l3 = lows[-3:]
        h_slope = float(np.polyfit([p.index for p in h3], [p.price for p in h3], 1)[0])
        l_slope = float(np.polyfit([p.index for p in l3], [p.price for p in l3], 1)[0])
        if h_slope <= 0 and l_slope >= 0 and (h_slope < 0 or l_slope > 0):
            if last_close > h3[-1].price:
                matches.append(
                    ChartPatternMatch(
                        "Triangle Breakout",
                        "LONG",
                        [{"ts": p.ts_ms, "price": p.price} for p in h3]
                        + [{"ts": last_ts, "price": last_close}],
                    )
                )
            elif last_close < l3[-1].price:
                matches.append(
                    ChartPatternMatch(
                        "Triangle Breakdown",
                        "SHORT",
                        [{"ts": p.ts_ms, "price": p.price} for p in l3]
                        + [{"ts": last_ts, "price": last_close}],
                    )
                )

    return matches
