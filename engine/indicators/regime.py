"""Deterministic BTC (C4) and IHSG (I6) regime brake with 2-bar hysteresis."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from engine.indicators.ta_core import add_core_indicators


@dataclass(frozen=True)
class RegimeSnapshot:
    status: str  # "STRONG_BEARISH" | "STRONG_BULLISH" | "NEUTRAL"
    non_match_streak: int
    last_ts_ms: int
    raw_status: str


def classify_bar_regime(
    df: pd.DataFrame,
    *,
    idx: int = -1,
    adx_min: float = 25.0,
    move_atr: float = 1.0,
    move_bars: int = 6,
) -> str:
    """
    Classifies a single closed bar as STRONG_BEARISH, STRONG_BULLISH, or NEUTRAL.
    Expects core indicators (ema_20, ema_50, adx_14, atr_14) to be present.
    """
    n = len(df)
    pos = n + idx if idx < 0 else idx
    if pos < move_bars or pos >= n:
        return "NEUTRAL"

    row = df.iloc[pos]
    prev_close = float(df["close"].iloc[pos - move_bars])
    close = float(row["close"])
    ema20 = float(row["ema_20"]) if "ema_20" in df.columns and pd.notna(row["ema_20"]) else None
    ema50 = float(row["ema_50"]) if "ema_50" in df.columns and pd.notna(row["ema_50"]) else None
    adx_val = float(row["adx_14"]) if "adx_14" in df.columns and pd.notna(row["adx_14"]) else None
    atr_val = float(row["atr_14"]) if "atr_14" in df.columns and pd.notna(row["atr_14"]) else None

    if ema20 is None or ema50 is None or adx_val is None or atr_val is None or atr_val <= 0:
        return "NEUTRAL"

    move = close - prev_close
    if ema20 < ema50 and close < ema50 and adx_val >= adx_min and move <= -move_atr * atr_val:
        return "STRONG_BEARISH"
    if ema20 > ema50 and close > ema50 and adx_val >= adx_min and move >= move_atr * atr_val:
        return "STRONG_BULLISH"
    return "NEUTRAL"


def update_regime_with_hysteresis(
    prev_status: str,
    prev_streak: int,
    raw_status: str,
    exit_bars: int = 2,
) -> tuple[str, int]:
    """
    C4/I6 hysteresis:
    - Enters Strong regime immediately on 1 qualifying closed bar (streak resets to 0).
    - Exits Strong regime back to NEUTRAL only after `exit_bars` consecutive non-qualifying bars.
    """
    if raw_status in {"STRONG_BEARISH", "STRONG_BULLISH"}:
        return raw_status, 0
    if prev_status in {"STRONG_BEARISH", "STRONG_BULLISH"}:
        new_streak = prev_streak + 1
        if new_streak >= exit_bars:
            return "NEUTRAL", 0
        return prev_status, new_streak
    return "NEUTRAL", 0


def evaluate_regime_series(
    df: pd.DataFrame,
    params: dict[str, Any] | None = None,
) -> RegimeSnapshot:
    """Computes current regime with hysteresis deterministically over a closed-candle DataFrame."""
    if df is None or len(df) < 20:
        return RegimeSnapshot("NEUTRAL", 0, 0, "NEUTRAL")

    work = df if "ema_50" in df.columns and "adx_14" in df.columns else add_core_indicators(df)
    r_cfg = (params or {}).get("regime", {})
    adx_min = float(r_cfg.get("adx_min", 25.0))
    move_atr = float(r_cfg.get("move_atr", 1.0))
    move_bars = int(r_cfg.get("move_bars", 6))
    exit_bars = int(r_cfg.get("exit_bars", 2))

    status = "NEUTRAL"
    streak = 0
    raw = "NEUTRAL"
    start_i = max(move_bars, len(work) - 60)
    for i in range(start_i, len(work)):
        raw = classify_bar_regime(work, idx=i, adx_min=adx_min, move_atr=move_atr, move_bars=move_bars)
        status, streak = update_regime_with_hysteresis(status, streak, raw, exit_bars=exit_bars)

    last_ts = int(work["ts_ms"].iloc[-1]) if "ts_ms" in work.columns else 0
    return RegimeSnapshot(status=status, non_match_streak=streak, last_ts_ms=last_ts, raw_status=raw)
