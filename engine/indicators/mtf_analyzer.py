from __future__ import annotations

import pandas as pd


def get_tf_trend_status(df: pd.DataFrame, long_term: bool = False) -> str:
    """
    Returns 'UP' | 'DOWN' | 'NEUTRAL' per PRD v1.1 Lampiran A.1.
    Standard TF: EMA20 vs EMA50 & close vs EMA50.
    Long-term proxy (IDX Breakout/Swing Bias): EMA50 vs EMA200 & close vs EMA200.
    """
    if df.empty or len(df) < 5:
        return "NEUTRAL"
    fast_col = "ema_50" if long_term else "ema_20"
    slow_col = "ema_200" if long_term else "ema_50"
    if fast_col not in df.columns or slow_col not in df.columns:
        return "NEUTRAL"

    last = df.iloc[-1]
    fast_v = float(last[fast_col])
    slow_v = float(last[slow_col])
    close_v = float(last["close"])
    if pd.isna(fast_v) or pd.isna(slow_v):
        return "NEUTRAL"

    if fast_v > slow_v and close_v > slow_v:
        return "UP"
    if fast_v < slow_v and close_v < slow_v:
        return "DOWN"
    return "NEUTRAL"
