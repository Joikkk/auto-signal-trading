from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class CandlestickMatch:
    name: str
    direction: str  # "LONG" | "SHORT"
    strength: str  # "STRONG" | "WEAK"


def detect_candlestick_patterns(
    df: pd.DataFrame,
    at_sr_zone: bool = False,
    marubozu_min_body_atr: float = 0.5,
    engulfing_min_body_atr: float = 0.3,
) -> list[CandlestickMatch]:
    """
    Detects the 8 deterministic candlestick patterns defined in PRD v1.1 Lampiran A.2
    on the latest closed candle, with v1.1 B5 ATR-relative body floors and context checks.
    """
    if len(df) < 3:
        return []

    c1 = df.iloc[-2]
    c2 = df.iloc[-1]
    c0 = df.iloc[-3]
    atr_val = float(df["atr_14"].iloc[-1]) if "atr_14" in df.columns else 0.0
    if pd.isna(atr_val):
        atr_val = 0.0

    def body(row: pd.Series) -> float:
        return abs(float(row["close"]) - float(row["open"]))

    def rng(row: pd.Series) -> float:
        return max(float(row["high"]) - float(row["low"]), 1e-12)

    def upper_wick(row: pd.Series) -> float:
        return float(row["high"]) - max(float(row["open"]), float(row["close"]))

    def lower_wick(row: pd.Series) -> float:
        return min(float(row["open"]), float(row["close"])) - float(row["low"])

    def is_bull(row: pd.Series) -> bool:
        return float(row["close"]) > float(row["open"])

    def is_bear(row: pd.Series) -> bool:
        return float(row["close"]) < float(row["open"])

    matches: list[CandlestickMatch] = []
    b2, r2 = body(c2), rng(c2)
    b1 = body(c1)

    engulf_body_ok = atr_val <= 0 or b2 >= engulfing_min_body_atr * atr_val
    marubozu_body_ok = atr_val <= 0 or b2 >= marubozu_min_body_atr * atr_val
    prior_down_move = is_bear(c1) or float(c1["close"]) < float(c0["close"])
    prior_up_move = is_bull(c1) or float(c1["close"]) > float(c0["close"])

    # 1. Bullish / Bearish Engulfing
    if (
        is_bear(c1)
        and is_bull(c2)
        and b2 >= b1
        and engulf_body_ok
        and float(c2["open"]) <= float(c1["close"])
        and float(c2["close"]) >= float(c1["open"])
        and (b2 / r2) >= 0.50
    ):
        matches.append(CandlestickMatch("Bullish Engulfing", "LONG", "STRONG"))

    if (
        is_bull(c1)
        and is_bear(c2)
        and b2 >= b1
        and engulf_body_ok
        and float(c2["open"]) >= float(c1["close"])
        and float(c2["close"]) <= float(c1["open"])
        and (b2 / r2) >= 0.50
    ):
        matches.append(CandlestickMatch("Bearish Engulfing", "SHORT", "STRONG"))

    # 2. Hammer / Pin Bar (bullish): STRONG only at S&R zone AND after opposite (downward) move
    lw2, uw2 = lower_wick(c2), upper_wick(c2)
    if lw2 >= 2.0 * max(b2, 1e-12) and (lw2 / r2) >= 0.60 and (uw2 / r2) <= 0.25:
        matches.append(
            CandlestickMatch(
                "Hammer / Pin Bar",
                "LONG",
                "STRONG" if (at_sr_zone and prior_down_move) else "WEAK",
            )
        )

    # 3. Shooting Star (bearish): STRONG only at S&R zone AND after opposite (upward) move
    if uw2 >= 2.0 * max(b2, 1e-12) and (uw2 / r2) >= 0.60 and (lw2 / r2) <= 0.25:
        matches.append(
            CandlestickMatch(
                "Shooting Star",
                "SHORT",
                "STRONG" if (at_sr_zone and prior_up_move) else "WEAK",
            )
        )

    # 4. Morning Star / Evening Star (3-candle: c0, c1, c2)
    b0 = body(c0)
    mid0 = (float(c0["open"]) + float(c0["close"])) / 2.0
    if (
        is_bear(c0)
        and (atr_val <= 0 or b0 >= 0.6 * atr_val)
        and b1 <= 0.30 * max(b0, 1e-12)
        and is_bull(c2)
        and float(c2["close"]) > mid0
    ):
        matches.append(CandlestickMatch("Morning Star", "LONG", "STRONG"))

    if (
        is_bull(c0)
        and (atr_val <= 0 or b0 >= 0.6 * atr_val)
        and b1 <= 0.30 * max(b0, 1e-12)
        and is_bear(c2)
        and float(c2["close"]) < mid0
    ):
        matches.append(CandlestickMatch("Evening Star", "SHORT", "STRONG"))

    # 5. Inside Bar Breakout (c0=mother, c1=inside, c2=breakout)
    if float(c1["high"]) < float(c0["high"]) and float(c1["low"]) > float(c0["low"]):
        if float(c2["close"]) > float(c0["high"]):
            matches.append(CandlestickMatch("Inside Bar Breakout", "LONG", "WEAK"))
        elif float(c2["close"]) < float(c0["low"]):
            matches.append(CandlestickMatch("Inside Bar Breakout", "SHORT", "WEAK"))

    # 6. Marubozu
    if (b2 / r2) >= 0.85 and marubozu_body_ok:
        if is_bull(c2):
            matches.append(CandlestickMatch("Bullish Marubozu", "LONG", "STRONG"))
        elif is_bear(c2):
            matches.append(CandlestickMatch("Bearish Marubozu", "SHORT", "STRONG"))

    return matches
