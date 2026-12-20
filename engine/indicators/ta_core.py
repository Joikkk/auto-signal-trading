from __future__ import annotations

import numpy as np
import pandas as pd

from engine.providers.base import Candle


def candles_to_df(candles: list[Candle]) -> pd.DataFrame:
    if not candles:
        return pd.DataFrame(columns=["ts_ms", "open", "high", "low", "close", "volume"])
    return pd.DataFrame(
        {
            "ts_ms": [c.ts_ms for c in candles],
            "open": [c.open for c in candles],
            "high": [c.high for c in candles],
            "low": [c.low for c in candles],
            "close": [c.close for c in candles],
            "volume": [c.volume for c in candles],
        }
    )


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - (100.0 / (1.0 + rs))
    return out.fillna(50.0)


def macd(
    close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[pd.Series, pd.Series, pd.Series]:
    macd_line = ema(close, fast) - ema(close, slow)
    signal_line = ema(macd_line, signal)
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high = df["high"]
    low = df["low"]
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high = df["high"]
    low = df["low"]
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=df.index
    )
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=df.index
    )
    atr_s = atr(df, period).replace(0.0, np.nan)
    plus_di = 100.0 * plus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean() / atr_s
    minus_di = 100.0 * minus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean() / atr_s
    dx = (100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)).fillna(0.0)
    return dx.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    direction = np.sign(close.diff().fillna(0.0))
    return (direction * volume).cumsum()


def linear_slope(series: pd.Series, lookback: int = 10) -> float:
    tail = series.dropna().tail(lookback)
    if len(tail) < 2:
        return 0.0
    x = np.arange(len(tail), dtype=float)
    y = tail.to_numpy(dtype=float)
    return float(np.polyfit(x, y, 1)[0])


def add_core_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for p in (9, 20, 21, 50, 200):
        out[f"ema_{p}"] = ema(out["close"], p)
    out["rsi_14"] = rsi(out["close"], 14)
    m_line, s_line, m_hist = macd(out["close"], 12, 26, 9)
    out["macd"] = m_line
    out["macd_signal"] = s_line
    out["macd_hist"] = m_hist
    out["atr_14"] = atr(out, 14)
    out["adx_14"] = adx(out, 14)
    out["vol_ma_20"] = out["volume"].shift(1).rolling(20, min_periods=20).mean()
    out["vol_ratio"] = out["volume"] / out["vol_ma_20"].replace(0.0, np.nan)
    out["obv"] = obv(out["close"], out["volume"])
    return out
