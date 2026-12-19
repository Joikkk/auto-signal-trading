#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stock Research Workflow - 静态图表生成模块
使用 mplfinance + matplotlib 生成 PNG 图表用于邮件嵌入

生成三类图表:
1. 单股组合图: K线+MA+布林带 | 成交量 | MACD | RSI | KDJ
2. 热力图: 所有股票涨跌幅色块
3. 对比趋势图: 归一化价格走势叠加
"""

import io
import base64
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import matplotlib.gridspec as gridspec
from typing import Dict, List, Optional
from datetime import datetime

from charts.chart_utils import (
    COLORS, HEATMAP_CMAP, COMPARISON_PALETTE,
    CHART_SIZES, CHART_DPI, PANEL_RATIOS,
    get_output_dir, setup_chinese_fonts, get_theme_colors,
)
from config import CONFIG, get_currency_symbol

# 确保中文字体
setup_chinese_fonts()


def generate_stock_chart(
    symbol: str, name: str, df: pd.DataFrame,
    theme: str = None, composite_signal: str = "",
) -> Optional[str]:
    """生成单只股票的组合技术分析 PNG 图表

    包含 5 个 panel:
    - 主图 (50%): K线 + MA5/10/20 + 布林带 + 最新价标注 + 区间高低点
    - 副图1 (15%): 成交量柱状图
    - 副图2 (15%): MACD（渐变柱）
    - 副图3 (10%): RSI
    - 副图4 (10%): KDJ

    Args:
        symbol: 股票代码
        name: 股票中文名
        df: 含所有技术指标列的 DataFrame
        theme: 配色主题 ("light"/"dark")，默认从 CONFIG 读取
        composite_signal: 综合评价文本，用于右上角 badge

    Returns:
        base64 编码的 PNG 字符串，失败返回 None
    """
    try:
        if theme is None:
            theme = CONFIG.get("chart_theme", "light")
        colors = get_theme_colors(theme)
        bg_color = colors["background"]
        text_color = colors["text"]

        # 取最近 analysis_days 数据用于绘图
        plot_df = df.tail(35).copy()
        if len(plot_df) < 5:
            return None

        cs = get_currency_symbol(symbol)
        fig = plt.figure(figsize=CHART_SIZES["stock_combo"])
        fig.patch.set_facecolor(bg_color)
        gs = gridspec.GridSpec(5, 1, height_ratios=PANEL_RATIOS, hspace=0.05)

        dates = plot_df.index

        # ===== Panel 1: K线 + MA + 布林带 =====
        ax1 = fig.add_subplot(gs[0])
        ax1.set_facecolor(bg_color)
        _draw_candlestick(ax1, plot_df, colors)
        _draw_ma_lines(ax1, plot_df, colors)
        _draw_bollinger_bands(ax1, plot_df, colors)

        # 最新价标注
        latest_price = plot_df['Close'].iloc[-1]
        ax1.annotate(
            f'{cs}{latest_price:.2f}',
            xy=(len(plot_df) - 1, latest_price),
            xytext=(10, 0), textcoords='offset points',
            fontsize=9, fontweight='bold', color=text_color,
            bbox=dict(boxstyle='round,pad=0.3', facecolor=colors["up"] if plot_df['Close'].iloc[-1] >= plot_df['Open'].iloc[-1] else colors["down"], alpha=0.8),
            arrowprops=dict(arrowstyle='->', color=text_color, lw=0.8),
        )

        # 区间高低点箭头
        high_idx = plot_df['High'].idxmax()
        low_idx = plot_df['Low'].idxmin()
        high_pos = plot_df.index.get_loc(high_idx)
        low_pos = plot_df.index.get_loc(low_idx)
        ax1.annotate(f'▲{plot_df["High"].max():.2f}', xy=(high_pos, plot_df['High'].max()),
                     xytext=(0, 8), textcoords='offset points', fontsize=7,
                     color=colors["up"], ha='center', fontweight='bold')
        ax1.annotate(f'▼{plot_df["Low"].min():.2f}', xy=(low_pos, plot_df['Low'].min()),
                     xytext=(0, -12), textcoords='offset points', fontsize=7,
                     color=colors["down"], ha='center', fontweight='bold')

        ax1.set_title(f"{name} ({symbol}) 技术分析", fontsize=16, fontweight='bold', pad=10, color=text_color)
        ax1.set_ylabel(f"价格 ({cs})", fontsize=10, color=text_color)
        ax1.legend(loc='upper left', fontsize=8, ncol=3)
        ax1.grid(True, alpha=0.3, color=colors["grid"])
        ax1.tick_params(labelbottom=False, colors=colors["axis"])

        # 综合评价 badge（右上角）
        if composite_signal:
            badge_color = '#00b894' if '多头' in composite_signal else ('#d63031' if '空头' in composite_signal else '#636e72')
            ax1.text(0.98, 0.95, composite_signal, transform=ax1.transAxes,
                     fontsize=11, fontweight='bold', ha='right', va='top',
                     bbox=dict(boxstyle='round,pad=0.4', facecolor=badge_color, alpha=0.85),
                     color='white')

        # ===== Panel 2: 成交量 =====
        ax2 = fig.add_subplot(gs[1], sharex=ax1)
        ax2.set_facecolor(bg_color)
        _draw_volume(ax2, plot_df, colors)
        ax2.set_ylabel("成交量", fontsize=9, color=text_color)
        ax2.grid(True, alpha=0.3, color=colors["grid"])
        ax2.tick_params(labelbottom=False, colors=colors["axis"])

        # ===== Panel 3: MACD =====
        ax3 = fig.add_subplot(gs[2], sharex=ax1)
        ax3.set_facecolor(bg_color)
        _draw_macd(ax3, plot_df, colors)
        ax3.set_ylabel("MACD", fontsize=9, color=text_color)
        ax3.legend(loc='upper left', fontsize=7, ncol=3)
        ax3.grid(True, alpha=0.3, color=colors["grid"])
        ax3.tick_params(labelbottom=False, colors=colors["axis"])

        # ===== Panel 4: RSI =====
        ax4 = fig.add_subplot(gs[3], sharex=ax1)
        ax4.set_facecolor(bg_color)
        _draw_rsi(ax4, plot_df, colors)
        ax4.set_ylabel("RSI", fontsize=9, color=text_color)
        ax4.grid(True, alpha=0.3, color=colors["grid"])
        ax4.tick_params(labelbottom=False, colors=colors["axis"])

        # ===== Panel 5: KDJ =====
        ax5 = fig.add_subplot(gs[4], sharex=ax1)
        ax5.set_facecolor(bg_color)
        _draw_kdj(ax5, plot_df, colors)
        ax5.set_ylabel("KDJ", fontsize=9, color=text_color)
        ax5.legend(loc='upper left', fontsize=7, ncol=3)
        ax5.grid(True, alpha=0.3, color=colors["grid"])
        ax5.xaxis.set_major_formatter(mdates.DateFormatter('%m/%d'))
        ax5.tick_params(axis='x', rotation=45, labelsize=8, colors=colors["axis"])

        # 使用 subplots_adjust 替代 tight_layout (避免 sharex 兼容性警告)
        fig.subplots_adjust(left=0.08, right=0.96, top=0.95, bottom=0.06)

        # 转换为 base64
        buf = io.BytesIO()
        fig.savefig(buf, format='png', dpi=CHART_DPI, bbox_inches='tight',
                    facecolor=bg_color, edgecolor='none')
        plt.close(fig)
        buf.seek(0)
        return base64.b64encode(buf.read()).decode('utf-8')

    except Exception as e:
        print(f"  Chart generation failed for {symbol}: {e}")
        plt.close('all')
        return None


def generate_heatmap(analyses: List[Dict]) -> Optional[str]:
    """生成涨跌热力图

    显示所有股票的日/周/月涨跌幅色块。

    Returns:
        base64 编码的 PNG 字符串
    """
    try:
        names = [a['name'] for a in analyses]
        data = pd.DataFrame({
            '日涨跌%': [a['daily_change'] for a in analyses],
            '周涨跌%': [a['weekly_change'] for a in analyses],
            '月涨跌%': [a['monthly_change'] for a in analyses],
        }, index=names)

        fig, ax = plt.subplots(figsize=CHART_SIZES["heatmap"])

        # 计算颜色范围（对称）
        vmax = max(abs(data.values.min()), abs(data.values.max()), 5)

        im = ax.imshow(data.values, cmap=HEATMAP_CMAP, aspect='auto',
                       vmin=-vmax, vmax=vmax)

        # 标签
        ax.set_xticks(range(len(data.columns)))
        ax.set_xticklabels(data.columns, fontsize=11)
        ax.set_yticks(range(len(names)))
        ax.set_yticklabels(names, fontsize=11)

        # 在每个格子中显示数值
        for i in range(len(names)):
            for j in range(len(data.columns)):
                val = data.values[i, j]
                color = 'white' if abs(val) > vmax * 0.6 else 'black'
                ax.text(j, i, f"{val:+.1f}%", ha='center', va='center',
                        fontsize=12, fontweight='bold', color=color)

        ax.set_title("涨跌热力图", fontsize=16, fontweight='bold', pad=15)
        fig.colorbar(im, ax=ax, label='涨跌幅 %', shrink=0.8)
        fig.tight_layout()

        buf = io.BytesIO()
        fig.savefig(buf, format='png', dpi=CHART_DPI, bbox_inches='tight',
                    facecolor='white')
        plt.close(fig)
        buf.seek(0)
        return base64.b64encode(buf.read()).decode('utf-8')

    except Exception as e:
        print(f"  Heatmap generation failed: {e}")
        plt.close('all')
        return None


def generate_comparison_chart(analyses: List[Dict]) -> Optional[str]:
    """生成归一化价格对比趋势图

    所有股票以第一天为基准 100%，叠加显示相对走势。

    Returns:
        base64 编码的 PNG 字符串
    """
    try:
        fig, ax = plt.subplots(figsize=CHART_SIZES["comparison"])

        for i, a in enumerate(analyses):
            df = a.get('_dataframe')
            if df is None or df.empty:
                continue

            plot_df = df.tail(30)
            # 归一化: 以第一天收盘价为 100%
            normalized = (plot_df['Close'] / plot_df['Close'].iloc[0]) * 100
            color = COMPARISON_PALETTE[i % len(COMPARISON_PALETTE)]
            ax.plot(normalized.index, normalized.values,
                    label=f"{a['name']} ({a['symbol']})",
                    color=color, linewidth=1.8)

        ax.axhline(y=100, color='#636e72', linestyle='--', alpha=0.5, linewidth=0.8)
        ax.set_title("归一化走势对比 (基准=100%)", fontsize=16, fontweight='bold', pad=10)
        ax.set_ylabel("相对价格 %", fontsize=11)
        ax.legend(loc='upper left', fontsize=9, ncol=2, framealpha=0.9)
        ax.grid(True, alpha=0.3, color=COLORS["grid"])
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%m/%d'))
        ax.tick_params(axis='x', rotation=45, labelsize=9)

        fig.tight_layout()

        buf = io.BytesIO()
        fig.savefig(buf, format='png', dpi=CHART_DPI, bbox_inches='tight',
                    facecolor='white')
        plt.close(fig)
        buf.seek(0)
        return base64.b64encode(buf.read()).decode('utf-8')

    except Exception as e:
        print(f"  Comparison chart generation failed: {e}")
        plt.close('all')
        return None


# ============== 内部绘图函数 ==============

def _draw_candlestick(ax, df: pd.DataFrame, colors: dict = None):
    """绘制 K 线图（更宽实体 + 更细影线 + 主题感知）"""
    if colors is None:
        colors = COLORS
    dates = range(len(df))
    width = 0.7   # 更宽实体
    width2 = 0.08  # 更细影线

    up = df[df['Close'] >= df['Open']]
    down = df[df['Close'] < df['Open']]

    up_idx = [df.index.get_loc(d) for d in up.index]
    down_idx = [df.index.get_loc(d) for d in down.index]

    # 阳线（红色）
    ax.bar(up_idx, up['Close'] - up['Open'], width, bottom=up['Open'],
           color=colors["up"], edgecolor=colors["up"], linewidth=0.5)
    ax.bar(up_idx, up['High'] - up['Close'], width2, bottom=up['Close'],
           color=colors["up"])
    ax.bar(up_idx, up['Low'] - up['Open'], width2, bottom=up['Open'],
           color=colors["up"])

    # 阴线（绿色）
    ax.bar(down_idx, down['Close'] - down['Open'], width, bottom=down['Open'],
           color=colors["down"], edgecolor=colors["down"], linewidth=0.5)
    ax.bar(down_idx, down['High'] - down['Open'], width2, bottom=down['Open'],
           color=colors["down"])
    ax.bar(down_idx, down['Low'] - down['Close'], width2, bottom=down['Close'],
           color=colors["down"])

    # 设置 x 轴刻度为日期
    tick_positions = list(range(0, len(df), max(1, len(df)//7)))
    ax.set_xticks(tick_positions)
    ax.set_xticklabels([df.index[i].strftime('%m/%d') for i in tick_positions], fontsize=8)


def _draw_ma_lines(ax, df: pd.DataFrame, colors: dict = None):
    """绘制均线"""
    if colors is None:
        colors = COLORS
    x = range(len(df))
    if 'MA5' in df.columns:
        ax.plot(x, df['MA5'].values, color=colors["ma5"],
                linewidth=1.2, label='MA5', alpha=0.9)
    if 'MA10' in df.columns:
        ax.plot(x, df['MA10'].values, color=colors["ma10"],
                linewidth=1.2, label='MA10', alpha=0.9)
    if 'MA20' in df.columns:
        ax.plot(x, df['MA20'].values, color=colors["ma20"],
                linewidth=1.2, label='MA20', alpha=0.9)


def _draw_bollinger_bands(ax, df: pd.DataFrame, colors: dict = None):
    """绘制布林带（半透明填充区域）"""
    if colors is None:
        colors = COLORS
    if 'BB_Upper' not in df.columns:
        return
    x = range(len(df))
    upper = df['BB_Upper'].values
    lower = df['BB_Lower'].values
    ax.fill_between(x, upper, lower, alpha=0.1, color=colors["bb_fill"], label='布林带')
    ax.plot(x, upper, color=colors["bb_upper"], linewidth=0.6, linestyle='--', alpha=0.6)
    ax.plot(x, lower, color=colors["bb_lower"], linewidth=0.6, linestyle='--', alpha=0.6)


def _draw_volume(ax, df: pd.DataFrame, colors: dict = None):
    """绘制成交量柱状图"""
    if colors is None:
        colors = COLORS
    x = range(len(df))
    bar_colors = [colors["volume_up"] if c >= o else colors["volume_down"]
              for c, o in zip(df['Close'], df['Open'])]
    ax.bar(x, df['Volume'].values, color=bar_colors, width=0.7, alpha=0.8)


def _draw_macd(ax, df: pd.DataFrame, colors: dict = None):
    """绘制 MACD 图（渐变柱效果）"""
    if colors is None:
        colors = COLORS
    if 'MACD' not in df.columns:
        return
    x = range(len(df))
    hist = df['MACD_Hist'].values

    # 渐变效果：柱子越高颜色越深
    max_abs = max(abs(hist.min()), abs(hist.max()), 0.001)
    bar_colors = []
    for h in hist:
        alpha = min(0.3 + 0.7 * abs(h) / max_abs, 1.0)
        if h >= 0:
            bar_colors.append((*plt.matplotlib.colors.to_rgb(colors["macd_positive"]), alpha))
        else:
            bar_colors.append((*plt.matplotlib.colors.to_rgb(colors["macd_negative"]), alpha))

    ax.bar(x, hist, color=bar_colors, width=0.6, label='MACD柱')
    ax.plot(x, df['MACD'].values, color=colors["macd_line"],
            linewidth=1.2, label='MACD')
    ax.plot(x, df['MACD_Signal'].values, color=colors["macd_signal"],
            linewidth=1.0, linestyle='--', label='Signal')
    ax.axhline(y=0, color='#636e72', linewidth=0.5)


def _draw_rsi(ax, df: pd.DataFrame, colors: dict = None):
    """绘制 RSI 图（带超买超卖水平线）"""
    if colors is None:
        colors = COLORS
    if 'RSI' not in df.columns:
        return
    x = range(len(df))
    ax.plot(x, df['RSI'].values, color=colors["rsi_line"], linewidth=1.2)
    ax.axhline(y=70, color=colors["rsi_overbought"], linestyle='--',
               linewidth=0.8, alpha=0.7, label='超买(70)')
    ax.axhline(y=30, color=colors["rsi_oversold"], linestyle='--',
               linewidth=0.8, alpha=0.7, label='超卖(30)')
    ax.fill_between(x, 30, 70, alpha=0.05, color='gray')
    ax.set_ylim(0, 100)
    ax.legend(loc='upper left', fontsize=7)


def _draw_kdj(ax, df: pd.DataFrame, colors: dict = None):
    """绘制 KDJ 图"""
    if colors is None:
        colors = COLORS
    if 'K' not in df.columns:
        return
    x = range(len(df))
    ax.plot(x, df['K'].values, color=colors["kdj_k"], linewidth=1.2, label='K')
    ax.plot(x, df['D'].values, color=colors["kdj_d"], linewidth=1.2, label='D')
    ax.plot(x, df['J'].values, color=colors["kdj_j"], linewidth=1.0,
            linestyle='--', label='J', alpha=0.8)
    ax.axhline(y=80, color='#636e72', linestyle=':', linewidth=0.5, alpha=0.5)
    ax.axhline(y=20, color='#636e72', linestyle=':', linewidth=0.5, alpha=0.5)


def generate_all_charts(analyses: List[Dict]) -> Dict[str, str]:
    """生成所有图表，返回 {key: base64_png} 字典

    包含:
    - 每只股票的组合图 (key = symbol)
    - 热力图 (key = "heatmap")
    - 对比趋势图 (key = "comparison")
    """
    chart_images = {}

    # 个股图表
    for a in analyses:
        df = a.get('_dataframe')
        if df is not None and not df.empty:
            print(f"  生成 {a['name']} 图表...")
            img = generate_stock_chart(
                a['symbol'], a['name'], df,
                composite_signal=a.get('composite_signal', ''),
            )
            if img:
                chart_images[a['symbol']] = img

    # 全局图表
    print("  生成热力图...")
    heatmap = generate_heatmap(analyses)
    if heatmap:
        chart_images["heatmap"] = heatmap

    print("  生成对比趋势图...")
    comparison = generate_comparison_chart(analyses)
    if comparison:
        chart_images["comparison"] = comparison

    return chart_images
