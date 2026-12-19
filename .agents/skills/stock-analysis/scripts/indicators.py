#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stock Analysis - Technical Indicator Calculations
Pure pandas computations: SMA, RSI, MACD, Bollinger Bands, KDJ, ATR, OBV, CCI, VWAP
"""

import pandas as pd
import numpy as np
from config import CONFIG, INDICATOR_PARAMS


def calculate_sma(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate Simple Moving Averages (SMA 5/10/20)"""
    df['MA5'] = df['Close'].rolling(window=CONFIG['trend_short']).mean()
    df['MA10'] = df['Close'].rolling(window=CONFIG['trend_medium']).mean()
    df['MA20'] = df['Close'].rolling(window=CONFIG['trend_long']).mean()
    return df


def calculate_rsi(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate RSI using Wilder smoothing (EMA with alpha=1/period)
    RSI > 70: overbought, RSI < 30: oversold
    """
    period = INDICATOR_PARAMS['rsi_period']
    delta = df['Close'].diff()

    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)

    avg_gain = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()

    rs = avg_gain / avg_loss
    df['RSI'] = 100 - (100 / (1 + rs))

    return df


def calculate_macd(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate MACD (12, 26, 9)
    Golden cross: MACD crosses above Signal -> bullish
    Death cross: MACD crosses below Signal -> bearish
    """
    fast = INDICATOR_PARAMS['macd_fast']
    slow = INDICATOR_PARAMS['macd_slow']
    signal = INDICATOR_PARAMS['macd_signal']

    ema_fast = df['Close'].ewm(span=fast, adjust=False).mean()
    ema_slow = df['Close'].ewm(span=slow, adjust=False).mean()

    df['MACD'] = ema_fast - ema_slow
    df['MACD_Signal'] = df['MACD'].ewm(span=signal, adjust=False).mean()
    df['MACD_Hist'] = df['MACD'] - df['MACD_Signal']

    return df


def calculate_bollinger_bands(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate Bollinger Bands (20-day, 2 sigma)"""
    period = INDICATOR_PARAMS['bollinger_period']
    std_mult = INDICATOR_PARAMS['bollinger_std']

    df['BB_Middle'] = df['Close'].rolling(window=period).mean()
    rolling_std = df['Close'].rolling(window=period).std()

    df['BB_Upper'] = df['BB_Middle'] + (rolling_std * std_mult)
    df['BB_Lower'] = df['BB_Middle'] - (rolling_std * std_mult)
    df['BB_Width'] = ((df['BB_Upper'] - df['BB_Lower']) / df['BB_Middle']) * 100

    return df


def calculate_kdj(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate KDJ indicator (9, 3, 3)
    J > 100: overbought, J < 0: oversold
    """
    period = INDICATOR_PARAMS['kdj_period']
    k_smooth = INDICATOR_PARAMS['kdj_k_smooth']
    d_smooth = INDICATOR_PARAMS['kdj_d_smooth']

    low_min = df['Low'].rolling(window=period).min()
    high_max = df['High'].rolling(window=period).max()

    rsv = ((df['Close'] - low_min) / (high_max - low_min)) * 100
    rsv = rsv.fillna(50)

    df['K'] = rsv.ewm(com=k_smooth - 1, adjust=False).mean()
    df['D'] = df['K'].ewm(com=d_smooth - 1, adjust=False).mean()
    df['J'] = 3 * df['K'] - 2 * df['D']

    return df


def calculate_atr(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate ATR (Average True Range, 14-day)"""
    period = INDICATOR_PARAMS['atr_period']

    high_low = df['High'] - df['Low']
    high_prev_close = (df['High'] - df['Close'].shift(1)).abs()
    low_prev_close = (df['Low'] - df['Close'].shift(1)).abs()

    true_range = pd.concat([high_low, high_prev_close, low_prev_close], axis=1).max(axis=1)
    df['ATR'] = true_range.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    df['ATR_pct'] = (df['ATR'] / df['Close']) * 100

    return df


def calculate_obv(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate OBV (On-Balance Volume) with 5-day MA"""
    close_diff = df['Close'].diff()
    direction = close_diff.apply(lambda x: 1 if x > 0 else (-1 if x < 0 else 0))
    df['OBV'] = (direction * df['Volume']).cumsum()
    df['OBV_MA5'] = df['OBV'].rolling(window=5).mean()

    return df


def calculate_cci(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate CCI (Commodity Channel Index, 20-day)
    CCI > 100: overbought, CCI < -100: oversold
    """
    period = INDICATOR_PARAMS['cci_period']
    tp = (df['High'] + df['Low'] + df['Close']) / 3
    sma_tp = tp.rolling(window=period).mean()
    mad = tp.rolling(window=period).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)

    df['CCI'] = (tp - sma_tp) / (0.015 * mad)

    return df


def calculate_vwap(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate VWAP (Volume Weighted Average Price, 20-day rolling)"""
    tp = (df['High'] + df['Low'] + df['Close']) / 3
    tp_volume = tp * df['Volume']

    df['VWAP'] = tp_volume.rolling(window=20).sum() / df['Volume'].rolling(window=20).sum()
    df['VWAP_deviation'] = ((df['Close'] - df['VWAP']) / df['VWAP']) * 100

    return df


def calculate_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate all 9 technical indicators in sequence"""
    df = df.copy()
    df = calculate_sma(df)
    df = calculate_rsi(df)
    df = calculate_macd(df)
    df = calculate_bollinger_bands(df)
    df = calculate_kdj(df)
    df = calculate_atr(df)
    df = calculate_obv(df)
    df = calculate_cci(df)
    df = calculate_vwap(df)
    return df
