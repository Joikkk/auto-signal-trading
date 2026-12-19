#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stock Analysis - Trend Analysis Module
Trend classification, signal aggregation, and composite scoring.
"""

import pandas as pd
import numpy as np
from typing import Dict, Optional
from config import CONFIG, SIGNAL_THRESHOLDS
from indicators import calculate_all_indicators


def analyze_stock(symbol: str, name: str, df: pd.DataFrame) -> Optional[Dict]:
    """Analyze a single stock: compute all indicators, classify trend, score signals.
    Returns a dict with all analysis results, or None if data is invalid.
    """
    if df.empty:
        return None

    df = calculate_all_indicators(df)

    latest = df.iloc[-1]
    prev = df.iloc[-2] if len(df) > 1 else latest

    daily_change = ((latest['Close'] - prev['Close']) / prev['Close']) * 100

    week_ago = df.iloc[-6] if len(df) > 5 else df.iloc[0]
    weekly_change = ((latest['Close'] - week_ago['Close']) / week_ago['Close']) * 100

    month_start = df.iloc[0]
    monthly_change = ((latest['Close'] - month_start['Close']) / month_start['Close']) * 100

    trend = _determine_trend(latest)

    recent_high = df['High'].tail(20).max()
    recent_low = df['Low'].tail(20).min()

    avg_volume = df['Volume'].tail(20).mean()
    latest_volume = latest['Volume']
    volume_ratio = latest_volume / avg_volume if avg_volume > 0 else 1
    volume_signal = _determine_volume_signal(volume_ratio)

    rsi_info = _analyze_rsi(latest, prev)
    macd_info = _analyze_macd(latest, prev)
    bollinger_info = _analyze_bollinger(latest, df)
    kdj_info = _analyze_kdj(latest, prev)
    atr_info = _analyze_atr(latest, df)
    obv_info = _analyze_obv(latest, df)
    cci_info = _analyze_cci(latest, prev)
    vwap_info = _analyze_vwap(latest)

    composite_signal, composite_score = _compute_composite_signal(
        trend, rsi_info, macd_info, bollinger_info, kdj_info,
        cci_info, obv_info, vwap_info,
    )

    return {
        "symbol": symbol,
        "name": name,
        "price": latest['Close'],
        "daily_change": daily_change,
        "weekly_change": weekly_change,
        "monthly_change": monthly_change,
        "trend": trend,
        "ma5": latest['MA5'],
        "ma10": latest['MA10'],
        "ma20": latest['MA20'],
        "support": recent_low,
        "resistance": recent_high,
        "volume_signal": volume_signal,
        "volume_ratio": volume_ratio,
        "rsi": rsi_info["value"],
        "rsi_signal": rsi_info["signal"],
        "macd": macd_info,
        "bollinger": bollinger_info,
        "kdj": kdj_info,
        "atr": atr_info,
        "obv": obv_info,
        "cci": cci_info,
        "vwap": vwap_info,
        "composite_signal": composite_signal,
        "composite_score": composite_score,
        "_dataframe": df,
    }


def _determine_trend(latest: pd.Series) -> str:
    """7-level trend classification based on MA alignment"""
    price = latest['Close']
    ma5 = latest['MA5']
    ma10 = latest['MA10']
    ma20 = latest['MA20']

    if price > ma5 > ma10 > ma20:
        return "强势上涨 📈"
    elif price > ma5 > ma10:
        return "上涨趋势 📈"
    elif price > ma5:
        return "短期反弹 ↗️"
    elif price < ma5 < ma10 < ma20:
        return "强势下跌 📉"
    elif price < ma5 < ma10:
        return "下跌趋势 📉"
    elif price < ma5:
        return "短期回调 ↘️"
    return "横盘"


def _determine_volume_signal(volume_ratio: float) -> str:
    if volume_ratio > SIGNAL_THRESHOLDS["volume_heavy"]:
        return "放量 🔥"
    elif volume_ratio > SIGNAL_THRESHOLDS["volume_increase"]:
        return "量增"
    elif volume_ratio < SIGNAL_THRESHOLDS["volume_shrink"]:
        return "缩量"
    return "正常"


def _analyze_rsi(latest: pd.Series, prev: pd.Series) -> Dict:
    rsi = latest.get('RSI', np.nan)
    if pd.isna(rsi):
        return {"value": 50, "signal": "数据不足"}

    rsi = float(rsi)
    overbought = SIGNAL_THRESHOLDS["rsi_overbought"]
    oversold = SIGNAL_THRESHOLDS["rsi_oversold"]

    if rsi > overbought:
        signal = "超买"
    elif rsi < oversold:
        signal = "超卖"
    elif rsi > 60:
        signal = "偏强"
    elif rsi < 40:
        signal = "偏弱"
    else:
        signal = "中性"

    return {"value": rsi, "signal": signal}


def _analyze_macd(latest: pd.Series, prev: pd.Series) -> Dict:
    macd = latest.get('MACD', np.nan)
    signal_line = latest.get('MACD_Signal', np.nan)
    histogram = latest.get('MACD_Hist', np.nan)
    prev_hist = prev.get('MACD_Hist', np.nan)

    if pd.isna(macd) or pd.isna(signal_line):
        return {"value": 0, "signal_line": 0, "histogram": 0, "signal_text": "数据不足"}

    macd = float(macd)
    signal_line = float(signal_line)
    histogram = float(histogram)

    if not pd.isna(prev_hist):
        prev_hist = float(prev_hist)
        if prev_hist <= 0 and histogram > 0:
            signal_text = "金叉 ✨"
        elif prev_hist >= 0 and histogram < 0:
            signal_text = "死叉 ⚠️"
        elif histogram > 0:
            signal_text = "多头"
        else:
            signal_text = "空头"
    elif histogram > 0:
        signal_text = "多头"
    else:
        signal_text = "空头"

    return {
        "value": macd,
        "signal_line": signal_line,
        "histogram": histogram,
        "signal_text": signal_text,
    }


def _analyze_bollinger(latest: pd.Series, df: pd.DataFrame) -> Dict:
    upper = latest.get('BB_Upper', np.nan)
    middle = latest.get('BB_Middle', np.nan)
    lower = latest.get('BB_Lower', np.nan)
    width = latest.get('BB_Width', np.nan)
    price = latest['Close']

    if pd.isna(upper) or pd.isna(lower):
        return {"upper": 0, "middle": 0, "lower": 0, "width": 0, "position": "数据不足"}

    upper = float(upper)
    middle = float(middle)
    lower = float(lower)
    width = float(width)

    band_range = upper - lower
    pct_b = (price - lower) / band_range if band_range > 0 else 0.5

    recent_widths = df['BB_Width'].tail(5)
    avg_width = recent_widths.mean() if len(recent_widths) > 0 else width

    if price >= upper * 0.98:
        position = "触上轨"
    elif price <= lower * 1.02:
        position = "触下轨"
    elif width < avg_width * 0.8:
        position = "收窄"
    elif pct_b > 0.7:
        position = "偏上"
    elif pct_b < 0.3:
        position = "偏下"
    else:
        position = "中轨"

    return {
        "upper": upper,
        "middle": middle,
        "lower": lower,
        "width": width,
        "pct_b": pct_b,
        "position": position,
    }


def _analyze_kdj(latest: pd.Series, prev: pd.Series) -> Dict:
    k = latest.get('K', np.nan)
    d = latest.get('D', np.nan)
    j = latest.get('J', np.nan)
    prev_k = prev.get('K', np.nan)
    prev_d = prev.get('D', np.nan)

    if pd.isna(k) or pd.isna(d):
        return {"k": 50, "d": 50, "j": 50, "signal_text": "数据不足"}

    k = float(k)
    d = float(d)
    j = float(j)

    if not pd.isna(prev_k) and not pd.isna(prev_d):
        prev_k = float(prev_k)
        prev_d = float(prev_d)
        if prev_k <= prev_d and k > d:
            signal_text = "金叉 ✨"
        elif prev_k >= prev_d and k < d:
            signal_text = "死叉 ⚠️"
        elif j > SIGNAL_THRESHOLDS["kdj_overbought"]:
            signal_text = "超买"
        elif j < SIGNAL_THRESHOLDS["kdj_oversold"]:
            signal_text = "超卖"
        elif k > d:
            signal_text = "偏多"
        else:
            signal_text = "偏空"
    elif j > SIGNAL_THRESHOLDS["kdj_overbought"]:
        signal_text = "超买"
    elif j < SIGNAL_THRESHOLDS["kdj_oversold"]:
        signal_text = "超卖"
    else:
        signal_text = "中性"

    return {"k": k, "d": d, "j": j, "signal_text": signal_text}


def _analyze_atr(latest: pd.Series, df: pd.DataFrame) -> Dict:
    atr = latest.get('ATR', np.nan)
    atr_pct = latest.get('ATR_pct', np.nan)

    if pd.isna(atr) or pd.isna(atr_pct):
        return {"value": 0, "pct": 0, "signal": "数据不足"}

    atr = float(atr)
    atr_pct = float(atr_pct)

    recent_atr = df['ATR'].tail(20).mean() if 'ATR' in df.columns else atr
    atr_ratio = atr / recent_atr if recent_atr > 0 else 1

    mult = SIGNAL_THRESHOLDS.get("atr_high_mult", 1.5)
    if atr_ratio > mult:
        signal = "高波动 ⚡"
    elif atr_ratio > 1.2:
        signal = "波动扩大"
    elif atr_ratio < 0.7:
        signal = "波动收窄"
    else:
        signal = "正常"

    return {"value": atr, "pct": atr_pct, "ratio": atr_ratio, "signal": signal}


def _analyze_obv(latest: pd.Series, df: pd.DataFrame) -> Dict:
    obv = latest.get('OBV', np.nan)
    obv_ma5 = latest.get('OBV_MA5', np.nan)

    if pd.isna(obv):
        return {"value": 0, "signal": "数据不足"}

    obv = float(obv)
    obv_ma5 = float(obv_ma5) if not pd.isna(obv_ma5) else obv

    if obv > obv_ma5:
        trend = "量能上升"
    else:
        trend = "量能下降"

    divergence_days = SIGNAL_THRESHOLDS.get("obv_divergence_days", 5)
    signal = trend

    if len(df) > divergence_days and 'OBV' in df.columns:
        recent = df.tail(divergence_days)
        price_change = recent['Close'].iloc[-1] - recent['Close'].iloc[0]
        obv_change = recent['OBV'].iloc[-1] - recent['OBV'].iloc[0]

        if price_change > 0 and obv_change < 0:
            signal = "顶背离 ⚠️"
        elif price_change < 0 and obv_change > 0:
            signal = "底背离 ✨"

    return {"value": obv, "ma5": obv_ma5, "signal": signal}


def _analyze_cci(latest: pd.Series, prev: pd.Series) -> Dict:
    cci = latest.get('CCI', np.nan)

    if pd.isna(cci):
        return {"value": 0, "signal": "数据不足"}

    cci = float(cci)
    overbought = SIGNAL_THRESHOLDS.get("cci_overbought", 100)
    oversold = SIGNAL_THRESHOLDS.get("cci_oversold", -100)

    if cci > overbought * 2:
        signal = "极度超买"
    elif cci > overbought:
        signal = "超买"
    elif cci < oversold * 2:
        signal = "极度超卖"
    elif cci < oversold:
        signal = "超卖"
    elif cci > 50:
        signal = "偏强"
    elif cci < -50:
        signal = "偏弱"
    else:
        signal = "中性"

    return {"value": cci, "signal": signal}


def _analyze_vwap(latest: pd.Series) -> Dict:
    vwap = latest.get('VWAP', np.nan)
    deviation = latest.get('VWAP_deviation', np.nan)

    if pd.isna(vwap) or pd.isna(deviation):
        return {"value": 0, "deviation": 0, "signal": "数据不足"}

    vwap = float(vwap)
    deviation = float(deviation)

    if deviation > 3:
        signal = "强势偏离"
    elif deviation > 1:
        signal = "高于VWAP"
    elif deviation < -3:
        signal = "弱势偏离"
    elif deviation < -1:
        signal = "低于VWAP"
    else:
        signal = "接近VWAP"

    return {"value": vwap, "deviation": deviation, "signal": signal}


def _compute_composite_signal(
    trend, rsi_info, macd_info, bollinger_info, kdj_info,
    cci_info=None, obv_info=None, vwap_info=None,
) -> tuple:
    """Weighted composite signal scoring across all indicators.
    Returns (signal_text, raw_score) tuple.
    """
    score = 0

    if "上涨" in trend or "反弹" in trend:
        score += 1
    elif "下跌" in trend or "回调" in trend:
        score -= 1

    rsi_signal = rsi_info.get("signal", "")
    if rsi_signal == "超卖":
        score += 1
    elif rsi_signal == "超买":
        score -= 1
    elif rsi_signal == "偏强":
        score += 0.5
    elif rsi_signal == "偏弱":
        score -= 0.5

    macd_signal = macd_info.get("signal_text", "")
    if "金叉" in macd_signal:
        score += 1.5
    elif "死叉" in macd_signal:
        score -= 1.5
    elif macd_signal == "多头":
        score += 0.5
    elif macd_signal == "空头":
        score -= 0.5

    bb_position = bollinger_info.get("position", "")
    if bb_position == "触下轨":
        score += 1
    elif bb_position == "触上轨":
        score -= 1

    kdj_signal = kdj_info.get("signal_text", "")
    if "金叉" in kdj_signal:
        score += 1
    elif "死叉" in kdj_signal:
        score -= 1
    elif kdj_signal == "超买":
        score -= 0.5
    elif kdj_signal == "超卖":
        score += 0.5

    if cci_info:
        cci_signal = cci_info.get("signal", "")
        if cci_signal == "超卖":
            score += 0.5
        elif cci_signal == "超买":
            score -= 0.5

    if obv_info:
        obv_signal = obv_info.get("signal", "")
        if "底背离" in obv_signal:
            score += 1.0
        elif "顶背离" in obv_signal:
            score -= 1.0
        elif obv_signal == "量能上升":
            score += 0.3
        elif obv_signal == "量能下降":
            score -= 0.3

    if vwap_info:
        vwap_signal = vwap_info.get("signal", "")
        if vwap_signal == "强势偏离":
            score += 0.5
        elif vwap_signal == "弱势偏离":
            score -= 0.5

    if score >= 4:
        signal = "强多头 🟢"
    elif score >= 2:
        signal = "偏多头 🟡"
    elif score > 0:
        signal = "弱多头"
    elif score <= -4:
        signal = "强空头 🔴"
    elif score <= -2:
        signal = "偏空头 🟠"
    elif score < 0:
        signal = "弱空头"
    else:
        signal = "中性 ⚪"

    return signal, round(score, 1)
