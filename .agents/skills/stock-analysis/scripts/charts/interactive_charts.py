#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stock Research Workflow - 交互式图表模块
使用 Plotly 生成可交互的 K 线图、指标图、TreeMap 和对比趋势图
支持暗色主题、十字光标、买卖信号标记、成交量均线
"""

import pandas as pd
import numpy as np
from typing import Dict, List, Optional

try:
    import plotly.graph_objects as go
    import plotly.express as px
    from plotly.subplots import make_subplots
    PLOTLY_AVAILABLE = True
except ImportError:
    PLOTLY_AVAILABLE = False

from config import CONFIG, get_currency_symbol


# Plotly 暗色模板
DARK_TEMPLATE = 'plotly_dark'
LIGHT_TEMPLATE = 'plotly_white'


def _get_plotly_template(theme: str = None) -> str:
    """获取 Plotly 模板名称"""
    if theme is None:
        theme = CONFIG.get("chart_theme", "light")
    return DARK_TEMPLATE if theme == "dark" else LIGHT_TEMPLATE


def generate_interactive_stock_chart(
    symbol: str, name: str, df: pd.DataFrame, theme: str = None,
) -> Optional[go.Figure]:
    """生成单只股票交互式 K 线图 + 指标子图

    增强功能:
    - 十字光标 (hovermode='x unified')
    - 买卖信号标记（三角形 markers）
    - 成交量均线叠加
    - 暗色/亮色主题支持
    """
    if not PLOTLY_AVAILABLE:
        return None

    plot_df = df.tail(35).copy()
    if len(plot_df) < 5:
        return None

    cs = get_currency_symbol(symbol)
    template = _get_plotly_template(theme)

    fig = make_subplots(
        rows=5, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.02,
        row_heights=[0.4, 0.12, 0.18, 0.15, 0.15],
        subplot_titles=[
            f'{name} ({symbol})', '成交量', 'MACD', 'RSI', 'KDJ'
        ]
    )

    dates = plot_df.index

    # === Row 1: K线图 + MA + 布林带 ===
    fig.add_trace(go.Candlestick(
        x=dates,
        open=plot_df['Open'],
        high=plot_df['High'],
        low=plot_df['Low'],
        close=plot_df['Close'],
        name='K线',
        increasing_line_color='#ff6b6b' if 'dark' in template else '#d63031',
        decreasing_line_color='#51cf66' if 'dark' in template else '#00b894',
    ), row=1, col=1)

    # 均线
    ma_colors = {
        'MA5': '#ffa94d' if 'dark' in template else '#e17055',
        'MA10': '#4dabf7' if 'dark' in template else '#0984e3',
        'MA20': '#b197fc' if 'dark' in template else '#6c5ce7',
    }
    for col, color in ma_colors.items():
        if col in plot_df.columns:
            fig.add_trace(go.Scatter(
                x=dates, y=plot_df[col],
                mode='lines', name=col,
                line=dict(color=color, width=1.2),
            ), row=1, col=1)

    # 布林带
    if 'BB_Upper' in plot_df.columns:
        bb_color = '#868e96' if 'dark' in template else '#636e72'
        fig.add_trace(go.Scatter(
            x=dates, y=plot_df['BB_Upper'],
            mode='lines', name='布林上轨',
            line=dict(color=bb_color, width=0.8, dash='dash'),
            showlegend=False,
        ), row=1, col=1)
        fig.add_trace(go.Scatter(
            x=dates, y=plot_df['BB_Lower'],
            mode='lines', name='布林下轨',
            fill='tonexty', fillcolor='rgba(99,110,114,0.08)',
            line=dict(color=bb_color, width=0.8, dash='dash'),
            showlegend=False,
        ), row=1, col=1)

    # 买卖信号标记（基于 MACD 金叉死叉）
    if 'MACD_Hist' in plot_df.columns and len(plot_df) > 1:
        hist = plot_df['MACD_Hist']
        prev_hist = hist.shift(1)
        # 金叉: 由负转正
        buy_mask = (prev_hist <= 0) & (hist > 0)
        sell_mask = (prev_hist >= 0) & (hist < 0)

        buy_dates = plot_df.index[buy_mask]
        sell_dates = plot_df.index[sell_mask]

        if len(buy_dates) > 0:
            fig.add_trace(go.Scatter(
                x=buy_dates, y=plot_df.loc[buy_dates, 'Low'] * 0.99,
                mode='markers', name='买入信号',
                marker=dict(symbol='triangle-up', size=12, color='#ff6b6b'),
                showlegend=True,
            ), row=1, col=1)
        if len(sell_dates) > 0:
            fig.add_trace(go.Scatter(
                x=sell_dates, y=plot_df.loc[sell_dates, 'High'] * 1.01,
                mode='markers', name='卖出信号',
                marker=dict(symbol='triangle-down', size=12, color='#51cf66'),
                showlegend=True,
            ), row=1, col=1)

    # === Row 2: 成交量 + 均线 ===
    vol_up_color = '#ff8787' if 'dark' in template else '#fab1a0'
    vol_down_color = '#69db7c' if 'dark' in template else '#55efc4'
    colors = [vol_up_color if c >= o else vol_down_color
              for c, o in zip(plot_df['Close'], plot_df['Open'])]
    fig.add_trace(go.Bar(
        x=dates, y=plot_df['Volume'],
        name='成交量',
        marker_color=colors,
        showlegend=False,
    ), row=2, col=1)

    # 成交量5日均线
    vol_ma5 = plot_df['Volume'].rolling(window=5).mean()
    fig.add_trace(go.Scatter(
        x=dates, y=vol_ma5,
        mode='lines', name='成交量MA5',
        line=dict(color='#fd7e14', width=1, dash='dot'),
        showlegend=False,
    ), row=2, col=1)

    # === Row 3: MACD ===
    if 'MACD' in plot_df.columns:
        hist_pos = '#ff6b6b' if 'dark' in template else '#d63031'
        hist_neg = '#51cf66' if 'dark' in template else '#00b894'
        hist_colors = [hist_pos if h >= 0 else hist_neg
                       for h in plot_df['MACD_Hist']]
        fig.add_trace(go.Bar(
            x=dates, y=plot_df['MACD_Hist'],
            name='MACD柱', marker_color=hist_colors, showlegend=False,
        ), row=3, col=1)

        macd_line_color = '#dee2e6' if 'dark' in template else '#2d3436'
        fig.add_trace(go.Scatter(
            x=dates, y=plot_df['MACD'],
            mode='lines', name='MACD',
            line=dict(color=macd_line_color, width=1.2),
        ), row=3, col=1)
        fig.add_trace(go.Scatter(
            x=dates, y=plot_df['MACD_Signal'],
            mode='lines', name='Signal',
            line=dict(color='#ffa94d' if 'dark' in template else '#e17055', width=1, dash='dash'),
        ), row=3, col=1)

    # === Row 4: RSI ===
    if 'RSI' in plot_df.columns:
        fig.add_trace(go.Scatter(
            x=dates, y=plot_df['RSI'],
            mode='lines', name='RSI',
            line=dict(color='#4dabf7' if 'dark' in template else '#0984e3', width=1.2),
        ), row=4, col=1)
        fig.add_hline(y=70, line_dash='dash', line_color='#ff6b6b' if 'dark' in template else '#d63031',
                      line_width=0.8, row=4, col=1)
        fig.add_hline(y=30, line_dash='dash', line_color='#51cf66' if 'dark' in template else '#00b894',
                      line_width=0.8, row=4, col=1)

    # === Row 5: KDJ ===
    if 'K' in plot_df.columns:
        k_color = '#ffa94d' if 'dark' in template else '#e17055'
        d_color = '#4dabf7' if 'dark' in template else '#0984e3'
        j_color = '#b197fc' if 'dark' in template else '#6c5ce7'
        fig.add_trace(go.Scatter(
            x=dates, y=plot_df['K'],
            mode='lines', name='K',
            line=dict(color=k_color, width=1.2),
        ), row=5, col=1)
        fig.add_trace(go.Scatter(
            x=dates, y=plot_df['D'],
            mode='lines', name='D',
            line=dict(color=d_color, width=1.2),
        ), row=5, col=1)
        fig.add_trace(go.Scatter(
            x=dates, y=plot_df['J'],
            mode='lines', name='J',
            line=dict(color=j_color, width=1, dash='dash'),
        ), row=5, col=1)

    fig.update_layout(
        height=900,
        xaxis_rangeslider_visible=False,
        template=template,
        legend=dict(orientation='h', yanchor='bottom', y=1.02),
        margin=dict(l=60, r=20, t=60, b=40),
        hovermode='x unified',
    )
    fig.update_yaxes(title_text=f'价格({cs})', row=1, col=1)

    return fig


def generate_treemap(analyses: List[Dict], theme: str = None) -> Optional[go.Figure]:
    """生成 TreeMap 展示市场全貌

    大小按市值/价格相对权重，颜色按日涨跌幅。
    """
    if not PLOTLY_AVAILABLE:
        return None

    template = _get_plotly_template(theme)

    names = [f"{a['name']}<br>{a['symbol']}" for a in analyses]
    values = [abs(a['price']) for a in analyses]  # 用价格作为方块大小
    color_values = [a['daily_change'] for a in analyses]
    texts = [f"{a['daily_change']:+.2f}%" for a in analyses]

    fig = go.Figure(go.Treemap(
        labels=names,
        values=values,
        marker=dict(
            colors=color_values,
            colorscale='RdYlGn',
            cmid=0,
            showscale=True,
            colorbar=dict(title='日涨跌%'),
        ),
        text=texts,
        textinfo='label+text',
        textfont=dict(size=14),
        hovertemplate='%{label}<br>涨跌: %{text}<br>价格: %{value:.2f}<extra></extra>',
    ))

    fig.update_layout(
        title=dict(text='市场全貌 TreeMap', font=dict(size=18)),
        height=500,
        margin=dict(l=10, r=10, t=50, b=10),
        template=template,
    )

    return fig


def generate_interactive_comparison(analyses: List[Dict], theme: str = None) -> Optional[go.Figure]:
    """生成可交互的归一化走势对比图

    支持 hover 查看数值，可勾选/取消个股。
    """
    if not PLOTLY_AVAILABLE:
        return None

    template = _get_plotly_template(theme)

    palette = [
        '#ffa94d', '#4dabf7', '#51cf66', '#b197fc', '#fdcb6e',
        '#ff6b6b', '#20c997', '#e84393', '#dee2e6', '#868e96',
    ] if 'dark' in template else [
        '#e17055', '#0984e3', '#00b894', '#6c5ce7', '#fdcb6e',
        '#d63031', '#00cec9', '#e84393', '#2d3436', '#636e72',
    ]

    fig = go.Figure()

    for i, a in enumerate(analyses):
        df = a.get('_dataframe')
        if df is None or df.empty:
            continue

        plot_df = df.tail(30)
        normalized = (plot_df['Close'] / plot_df['Close'].iloc[0]) * 100

        fig.add_trace(go.Scatter(
            x=plot_df.index,
            y=normalized,
            mode='lines',
            name=f"{a['name']} ({a['symbol']})",
            line=dict(color=palette[i % len(palette)], width=2),
            hovertemplate=f"{a['name']}<br>日期: %{{x|%m/%d}}<br>相对: %{{y:.1f}}%<extra></extra>",
        ))

    fig.add_hline(y=100, line_dash='dash', line_color='#636e72', line_width=0.8)

    fig.update_layout(
        title=dict(text='归一化走势对比 (基准=100%)', font=dict(size=18)),
        yaxis_title='相对价格 %',
        height=600,
        template=template,
        legend=dict(orientation='h', yanchor='bottom', y=1.02, font=dict(size=10)),
        hovermode='x unified',
        margin=dict(l=60, r=20, t=80, b=40),
    )

    return fig
