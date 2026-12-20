"""Deterministic Order Block detection & freshness validation (PLAN_V1.1 §6.2 S4)."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from engine.indicators.structure import ImpulseLeg


@dataclass(frozen=True)
class OrderBlock:
    direction: str  # "LONG" | "SHORT"
    candle_idx: int
    ts_ms: int
    low: float
    high: float
    is_fresh: bool
    is_mitigated: bool

    def to_overlay_dict(self) -> dict[str, float | int | str | bool]:
        return {
            "direction": self.direction,
            "low": round(self.low, 8),
            "high": round(self.high, 8),
            "ts_ms": self.ts_ms,
            "is_fresh": self.is_fresh,
        }


def detect_order_block(
    df: pd.DataFrame,
    impulse: ImpulseLeg,
    lookback_bars: int = 5,
    zone_mode: str = "full",
    require_fresh: bool = True,
    freshness_end_idx: int | None = None,
) -> OrderBlock | None:
    """
    S4: Finds the last opposing candle in [origin_idx - lookback_bars, origin_idx].
    - Mitigated if any closed candle after the OB closes beyond OB.low (LONG) / OB.high (SHORT).
    - Fresh if no candle after impulse launch (and strictly before `freshness_end_idx`)
      touches the OB (low <= OB.high for LONG, high >= OB.low for SHORT).
    """
    n = len(df)
    if n == 0 or impulse.origin_idx < 0 or impulse.origin_idx >= n:
        return None

    opens = df["open"].to_numpy()
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    closes = df["close"].to_numpy()
    ts = df["ts_ms"].to_numpy()

    start_i = max(0, impulse.origin_idx - max(0, int(lookback_bars)))
    ob_idx: int | None = None

    for i in range(impulse.origin_idx, start_i - 1, -1):
        if impulse.direction == "LONG":
            if float(closes[i]) < float(opens[i]):
                ob_idx = i
                break
        else:
            if float(closes[i]) > float(opens[i]):
                ob_idx = i
                break

    if ob_idx is None:
        return None

    if impulse.direction == "LONG":
        ob_low = float(lows[ob_idx])
        ob_high = (
            max(float(opens[ob_idx]), float(closes[ob_idx]))
            if zone_mode == "body"
            else float(highs[ob_idx])
        )
    else:
        ob_high = float(highs[ob_idx])
        ob_low = (
            min(float(opens[ob_idx]), float(closes[ob_idx]))
            if zone_mode == "body"
            else float(lows[ob_idx])
        )

    # Mitigated check: any closed candle after OB formation closes beyond invalidation side
    mitigated = False
    for j in range(ob_idx + 1, n):
        if impulse.direction == "LONG":
            if float(closes[j]) < ob_low:
                mitigated = True
                break
        else:
            if float(closes[j]) > ob_high:
                mitigated = True
                break
    if mitigated:
        return None

    # Freshness check: from after impulse launch (extreme_idx + 1 if extreme > origin else origin_idx + 2)
    # up to strictly before trigger window (freshness_end_idx defaults to n - 1)
    launch_idx = max(ob_idx + 1, impulse.origin_idx + 1)
    # Skip candles still climbing away during the impulse itself up through extreme_idx
    check_start = max(launch_idx, impulse.extreme_idx + 1) if impulse.extreme_idx > impulse.origin_idx else launch_idx
    check_end = n - 1 if freshness_end_idx is None else min(n, max(0, freshness_end_idx))

    is_fresh = True
    for j in range(check_start, check_end):
        if impulse.direction == "LONG":
            if float(lows[j]) <= ob_high:
                is_fresh = False
                break
        else:
            if float(highs[j]) >= ob_low:
                is_fresh = False
                break

    if require_fresh and not is_fresh:
        return None

    return OrderBlock(
        direction=impulse.direction,
        candle_idx=ob_idx,
        ts_ms=int(ts[ob_idx]),
        low=ob_low,
        high=ob_high,
        is_fresh=is_fresh,
        is_mitigated=False,
    )


def find_fresh_opposing_obs(
    df: pd.DataFrame,
    direction: str,
    zone_mode: str = "full",
    lookback_bars: int = 80,
) -> list[OrderBlock]:
    """
    Finds recent unmitigated opposing order blocks (bearish OBs for LONG targets,
    bullish OBs for SHORT targets) for R3 dynamic TP target selection.
    """
    n = len(df)
    if n < 10:
        return []

    opens = df["open"].to_numpy()
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    closes = df["close"].to_numpy()
    ts = df["ts_ms"].to_numpy()
    atr_s = df["atr_14"].to_numpy() if "atr_14" in df.columns else None

    start_i = max(1, n - lookback_bars)
    out: list[OrderBlock] = []
    opp_dir = "SHORT" if direction == "LONG" else "LONG"

    for i in range(start_i, n - 2):
        atr_v = float(atr_s[i]) if atr_s is not None and pd.notna(atr_s[i]) else 0.0
        if atr_v <= 0:
            continue
        if opp_dir == "SHORT":
            # Bullish candle followed by strong bearish displacement (>= 1.2 ATR drop within 2 bars)
            if float(closes[i]) <= float(opens[i]):
                continue
            drop = float(highs[i]) - float(min(lows[i + 1], lows[i + 2]))
            if drop < 1.2 * atr_v:
                continue
            ob_high = float(highs[i])
            ob_low = min(float(opens[i]), float(closes[i])) if zone_mode == "body" else float(lows[i])
            # Unmitigated & fresh
            if any(float(closes[j]) > ob_high for j in range(i + 1, n)):
                continue
            if any(float(highs[j]) >= ob_low for j in range(i + 2, n)):
                continue
            out.append(OrderBlock("SHORT", i, int(ts[i]), ob_low, ob_high, True, False))
        else:
            if float(closes[i]) >= float(opens[i]):
                continue
            rally = float(max(highs[i + 1], highs[i + 2])) - float(lows[i])
            if rally < 1.2 * atr_v:
                continue
            ob_low = float(lows[i])
            ob_high = max(float(opens[i]), float(closes[i])) if zone_mode == "body" else float(highs[i])
            if any(float(closes[j]) < ob_low for j in range(i + 1, n)):
                continue
            if any(float(lows[j]) <= ob_high for j in range(i + 2, n)):
                continue
            out.append(OrderBlock("LONG", i, int(ts[i]), ob_low, ob_high, True, False))

    return out
