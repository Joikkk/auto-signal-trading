"""Deterministic Fibonacci golden-zone retracement & invalidation (PLAN_V1.1 §6.2 S5)."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from engine.indicators.structure import ImpulseLeg


@dataclass(frozen=True)
class FibRetracement:
    direction: str  # "LONG" | "SHORT"
    origin: float
    extreme: float
    golden_low: float
    golden_high: float
    invalidation_level: float
    invalidated: bool

    def depth(self, price: float) -> float:
        return retracement_depth(price, self.origin, self.extreme, self.direction)

    def to_overlay_dict(self) -> dict[str, float | str]:
        return {
            "direction": self.direction,
            "origin": round(self.origin, 8),
            "extreme": round(self.extreme, 8),
            "fib_050": round(self.golden_high if self.direction == "LONG" else self.golden_low, 8),
            "fib_618": round(self.golden_low if self.direction == "LONG" else self.golden_high, 8),
            "fib_786": round(self.invalidation_level, 8),
        }


def retracement_depth(price: float, origin: float, extreme: float, direction: str) -> float:
    """Computes retracement ratio r(p) in [0, 1+] from the impulse extreme back toward origin."""
    if direction == "LONG":
        rng = extreme - origin
        if rng <= 0:
            return 0.0
        return (extreme - price) / rng
    rng = origin - extreme
    if rng <= 0:
        return 0.0
    return (price - extreme) / rng


def compute_fib_retracement(
    df: pd.DataFrame,
    impulse: ImpulseLeg,
    golden_low_ratio: float = 0.5,
    golden_high_ratio: float = 0.618,
    invalidation_ratio: float = 0.786,
    require_confirmed_extreme: bool = True,
) -> FibRetracement | None:
    """
    S5: Builds the golden zone [0.5, 0.618] and 0.786 invalidation level from an ImpulseLeg.
    Enforces `require_confirmed_extreme` anti-lookahead rule.
    """
    if require_confirmed_extreme and not impulse.extreme_confirmed:
        return None

    if impulse.direction == "LONG":
        rng = impulse.extreme_price - impulse.origin_price
        if rng <= 0:
            return None
        g_low = impulse.extreme_price - golden_high_ratio * rng
        g_high = impulse.extreme_price - golden_low_ratio * rng
        inv = impulse.extreme_price - invalidation_ratio * rng
        closes_after = df["close"].iloc[impulse.extreme_idx + 1 :]
        invalidated = bool((closes_after < inv).any()) if not closes_after.empty else False
    else:
        rng = impulse.origin_price - impulse.extreme_price
        if rng <= 0:
            return None
        g_low = impulse.extreme_price + golden_low_ratio * rng
        g_high = impulse.extreme_price + golden_high_ratio * rng
        inv = impulse.extreme_price + invalidation_ratio * rng
        closes_after = df["close"].iloc[impulse.extreme_idx + 1 :]
        invalidated = bool((closes_after > inv).any()) if not closes_after.empty else False

    return FibRetracement(
        direction=impulse.direction,
        origin=impulse.origin_price,
        extreme=impulse.extreme_price,
        golden_low=min(g_low, g_high),
        golden_high=max(g_low, g_high),
        invalidation_level=inv,
        invalidated=invalidated,
    )
