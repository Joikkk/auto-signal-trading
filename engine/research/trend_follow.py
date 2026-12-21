"""
Trailing-stop exit and a trend-following comparison package (research only).

simulate_trailing(): full position, initial stop; once price is `activate_r` R in favour the stop
trails at (best price - trail_atr_mult * ATR). No fixed targets, so winners can run.

Donchian breakout (mode "trend"): LONG when a closed bar closes above the highest high of the previous
`lookback` bars, SHORT below the lowest low; initial stop `stop_atr_mult` ATR away; exit by the
trailing stop. One open trade per symbol at a time.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from engine.evaluation.simulator import compute_round_trip_fees_r
from engine.providers.base import Candle


@dataclass(frozen=True)
class TrailOutcome:
    outcome: str  # NO_FILL | SL | TRAIL | TIMEOUT | OPEN
    realized_r: float
    mfe_r: float
    exit_idx: int | None  # index into the future list where the trade ended
    fill_idx: int | None


def simulate_trailing(
    *,
    direction: str,
    entry: float,
    stop: float,
    future: list[Candle],
    ttl_bars: int,
    max_hold_bars: int | None,
    atr: float,
    trail_atr_mult: float,
    activate_r: float,
    fees_cfg: dict[str, Any] | None,
    market: str = "crypto",
    market_fill: bool = False,
) -> TrailOutcome:
    is_long = direction == "LONG"
    r = abs(entry - stop)
    if r <= 0 or not future:
        return TrailOutcome("NO_FILL", 0.0, 0.0, None, None)
    fill_idx = None
    fill = entry
    if market_fill:  # market order after the signal close -> next bar open
        o = future[0].open
        if (is_long and o > stop) or (not is_long and o < stop):
            fill, fill_idx = o, 0
    else:  # order at `entry` valid for ttl_bars (same fill rule as the shared simulator)
        for i, c in enumerate(future[: max(1, ttl_bars)]):
            if (is_long and c.open <= stop) or (not is_long and c.open >= stop):
                break  # gapped through the stop before filling -> setup invalid
            if is_long:
                if c.open <= entry:
                    fill, fill_idx = c.open, i
                    break
                if c.low <= entry:
                    fill, fill_idx = entry, i
                    break
            else:
                if c.open >= entry:
                    fill, fill_idx = c.open, i
                    break
                if c.high >= entry:
                    fill, fill_idx = entry, i
                    break
    if fill_idx is None:
        return TrailOutcome("NO_FILL", 0.0, 0.0, None, None)
    r_unit = abs(fill - stop)
    if r_unit <= 0:
        return TrailOutcome("NO_FILL", 0.0, 0.0, None, None)
    fees_r = compute_round_trip_fees_r(market=market, fill_price=fill, r_unit=r_unit, fees_cfg=fees_cfg)
    active = stop
    best = fill
    end = len(future) if max_hold_bars is None else min(len(future), fill_idx + max_hold_bars)
    mfe = 0.0
    for i in range(fill_idx, end):
        c = future[i]
        # 1) stop first (conservative), gap-aware
        if is_long and c.low <= active:
            px = min(c.open, active) if i > fill_idx else active
            out = "TRAIL" if active > stop else "SL"
            return TrailOutcome(out, (px - fill) / r_unit - fees_r, round(mfe, 4), i, fill_idx)
        if not is_long and c.high >= active:
            px = max(c.open, active) if i > fill_idx else active
            out = "TRAIL" if active < stop else "SL"
            return TrailOutcome(out, (fill - px) / r_unit - fees_r, round(mfe, 4), i, fill_idx)
        # 2) then update the best price and the trailing stop (effective from the next bar).
        #    On the fill bar the high/low may have printed BEFORE a limit fill -> ignore it (conservative).
        if i == fill_idx and fill != c.open:
            continue
        if is_long:
            best = max(best, c.high)
            mfe = max(mfe, (best - fill) / r_unit)
            if (best - fill) >= activate_r * r_unit:
                active = max(active, best - trail_atr_mult * atr)
        else:
            best = min(best, c.low)
            mfe = max(mfe, (fill - best) / r_unit)
            if (fill - best) >= activate_r * r_unit:
                active = min(active, best + trail_atr_mult * atr)
    last = future[end - 1]
    gross = ((last.close - fill) if is_long else (fill - last.close)) / r_unit
    timed_out = max_hold_bars is not None and (end - fill_idx) >= max_hold_bars
    return TrailOutcome("TIMEOUT" if timed_out else "OPEN", gross - fees_r, round(mfe, 4), end - 1, fill_idx)


def donchian_signals(df: pd.DataFrame, lookback: int) -> list[tuple[int, str]]:
    """(bar index, direction) where the CLOSED bar breaks the prior `lookback`-bar channel."""
    h = df["high"].to_numpy(dtype=float)
    l = df["low"].to_numpy(dtype=float)
    c = df["close"].to_numpy(dtype=float)
    prior_hi = pd.Series(h).shift(1).rolling(lookback).max().to_numpy()
    prior_lo = pd.Series(l).shift(1).rolling(lookback).min().to_numpy()
    out: list[tuple[int, str]] = []
    for i in range(lookback + 1, len(c)):
        if np.isfinite(prior_hi[i]) and c[i] > prior_hi[i]:
            out.append((i, "LONG"))
        elif np.isfinite(prior_lo[i]) and c[i] < prior_lo[i]:
            out.append((i, "SHORT"))
    return out
