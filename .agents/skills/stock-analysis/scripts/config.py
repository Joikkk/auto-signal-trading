#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stock Analysis - Configuration Module
Centralized settings for stock lists, indicator parameters, and signal thresholds.
"""

from datetime import datetime

# ============== Core Config ==============
CONFIG = {
    # Stock list (symbol: name) — customize to your portfolio
    "stocks": {
        "NVDA": "NVIDIA",
        "AMD": "AMD",
        "AVGO": "Broadcom",
        "MSFT": "Microsoft",
        "GOOGL": "Google",
        "META": "Meta",
        "TSLA": "Tesla",
        "AAPL": "Apple",
        "AMZN": "Amazon",
        "BABA": "Alibaba",
    },

    # Analysis period
    "analysis_days": 30,       # Analyze recent 30 days
    "trend_short": 5,          # Short-term MA (5-day)
    "trend_medium": 10,        # Medium-term MA (10-day)
    "trend_long": 20,          # Long-term MA (20-day)

    # Sector groups (for summary)
    "stock_groups": {
        "AI Chips": ["NVDA", "AMD", "AVGO"],
        "Big Tech": ["GOOGL", "META", "MSFT", "AAPL", "AMZN"],
        "China ADR": ["BABA"],
        "EV": ["TSLA"],
    },

    # Chart theme
    "chart_theme": "light",
}

# ============== Indicator Parameters ==============
INDICATOR_PARAMS = {
    "rsi_period": 14,
    "macd_fast": 12,
    "macd_slow": 26,
    "macd_signal": 9,
    "bollinger_period": 20,
    "bollinger_std": 2,
    "kdj_period": 9,
    "kdj_k_smooth": 3,
    "kdj_d_smooth": 3,
    "atr_period": 14,
    "cci_period": 20,
}

# ============== Signal Thresholds ==============
SIGNAL_THRESHOLDS = {
    "rsi_overbought": 70,
    "rsi_oversold": 30,
    "kdj_overbought": 100,
    "kdj_oversold": 0,
    "volume_heavy": 2.0,
    "volume_increase": 1.5,
    "volume_shrink": 0.5,
    "cci_overbought": 100,
    "cci_oversold": -100,
    "obv_divergence_days": 5,
    "atr_high_mult": 1.5,
}

# ============== Currency Config ==============
CURRENCY_SYMBOLS = {
    "HK": "HK$",
    "default": "$",
}


def get_currency_symbol(symbol: str) -> str:
    """Return currency symbol based on stock ticker"""
    if symbol.endswith(".HK"):
        return CURRENCY_SYMBOLS["HK"]
    return CURRENCY_SYMBOLS["default"]
