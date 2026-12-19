#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stock Analysis - Chart Utilities
Color schemes, Chinese font config, layout constants, dual-theme support.
"""

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import os


def setup_chinese_fonts():
    """Configure matplotlib for Chinese characters.
    Windows: Microsoft YaHei -> SimHei fallback
    macOS: PingFang SC -> STHeiti fallback
    Linux: WenQuanYi Micro Hei -> Noto Sans CJK fallback
    """
    plt.rcParams['font.sans-serif'] = [
        'Microsoft YaHei', 'SimHei',           # Windows
        'PingFang SC', 'STHeiti',              # macOS
        'WenQuanYi Micro Hei', 'Noto Sans CJK SC',  # Linux
        'DejaVu Sans',                         # Fallback
    ]
    plt.rcParams['axes.unicode_minus'] = False


setup_chinese_fonts()


# Light theme colors (Chinese convention: red=up, green=down)
COLORS = {
    "up": "#d63031",        "down": "#00b894",
    "volume_up": "#fab1a0", "volume_down": "#55efc4",
    "ma5": "#e17055",       "ma10": "#0984e3",      "ma20": "#6c5ce7",
    "macd_positive": "#d63031",   "macd_negative": "#00b894",
    "macd_line": "#2d3436",       "macd_signal": "#e17055",
    "rsi_line": "#0984e3",
    "rsi_overbought": "#d63031",  "rsi_oversold": "#00b894",
    "bb_fill": "#dfe6e9",   "bb_upper": "#636e72",  "bb_lower": "#636e72",
    "kdj_k": "#e17055",     "kdj_d": "#0984e3",     "kdj_j": "#6c5ce7",
    "grid": "#dfe6e9",      "background": "#fafafa",
    "text": "#2d3436",      "axis": "#636e72",
}

DARK_COLORS = {
    "up": "#ff6b6b",        "down": "#51cf66",
    "volume_up": "#ff8787", "volume_down": "#69db7c",
    "ma5": "#ffa94d",       "ma10": "#4dabf7",      "ma20": "#b197fc",
    "macd_positive": "#ff6b6b",   "macd_negative": "#51cf66",
    "macd_line": "#dee2e6",       "macd_signal": "#ffa94d",
    "rsi_line": "#4dabf7",
    "rsi_overbought": "#ff6b6b",  "rsi_oversold": "#51cf66",
    "bb_fill": "#495057",   "bb_upper": "#868e96",  "bb_lower": "#868e96",
    "kdj_k": "#ffa94d",     "kdj_d": "#4dabf7",     "kdj_j": "#b197fc",
    "grid": "#343a40",      "background": "#1a1a2e",
    "text": "#dee2e6",      "axis": "#adb5bd",
}


def get_theme_colors(theme: str = "light") -> dict:
    return DARK_COLORS if theme == "dark" else COLORS


HEATMAP_CMAP = "RdYlGn"
COMPARISON_PALETTE = [
    "#e17055", "#0984e3", "#00b894", "#6c5ce7", "#fdcb6e",
    "#d63031", "#00cec9", "#e84393", "#2d3436", "#636e72",
]

CHART_SIZES = {
    "stock_combo": (14, 16),
    "heatmap": (14, 6),
    "comparison": (14, 8),
}

CHART_DPI = 150
PANEL_RATIOS = [5, 1.5, 1.5, 1, 1]


def get_output_dir() -> str:
    output_dir = os.path.join(os.path.dirname(__file__), '..', 'output', 'charts')
    os.makedirs(output_dir, exist_ok=True)
    return output_dir


def format_volume(volume: float) -> str:
    if volume >= 1e9:
        return f"{volume/1e9:.1f}B"
    elif volume >= 1e6:
        return f"{volume/1e6:.1f}M"
    elif volume >= 1e3:
        return f"{volume/1e3:.1f}K"
    return f"{volume:.0f}"
