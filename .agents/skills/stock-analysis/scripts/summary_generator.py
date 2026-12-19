#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stock Analysis - Summary Generator
Template-driven Chinese analysis text, no LLM dependency.
"""

from typing import Dict, List, Optional
from config import CONFIG

_TREND_TEMPLATES = {
    "强势上涨 📈": "价格处于均线多头排列，短中长期趋势向好",
    "上涨趋势 📈": "价格站上短中期均线，整体趋势偏多",
    "短期反弹 ↗️": "价格站上短期均线，出现反弹迹象",
    "强势下跌 📉": "价格处于均线空头排列，短中长期趋势偏弱",
    "下跌趋势 📉": "价格跌破短中期均线，整体趋势偏空",
    "短期回调 ↘️": "价格跌破短期均线，出现回调迹象",
    "横盘": "价格在均线附近震荡，方向不明确",
}

_SIGNAL_DESCRIPTIONS = {
    "超买": "RSI进入超买区域，短期存在回调压力",
    "超卖": "RSI进入超卖区域，可能存在反弹机会",
    "偏强": "RSI偏强运行，动能向好",
    "偏弱": "RSI偏弱运行，动能不足",
    "金叉 ✨": "MACD刚形成金叉，短期动能转强",
    "死叉 ⚠️": "MACD刚形成死叉，短期动能转弱",
    "多头": "MACD维持多头排列",
    "空头": "MACD维持空头排列",
    "触上轨": "价格触及布林带上轨，短期面临压力",
    "触下轨": "价格触及布林带下轨，可能获得支撑",
    "收窄": "布林带收窄，可能即将出现方向选择",
    "极度超买": "CCI极度超买，偏离过大需警惕",
    "极度超卖": "CCI极度超卖，偏离过大可能反弹",
    "顶背离 ⚠️": "OBV量价顶背离，上涨缺乏量能支撑",
    "底背离 ✨": "OBV量价底背离，底部可能有资金介入",
    "量能上升": "OBV量能上升，资金流入",
    "量能下降": "OBV量能下降，资金流出",
    "高波动 ⚡": "波动率显著扩大，注意风险管理",
    "波动收窄": "波动率收窄，可能即将变盘",
    "强势偏离": "价格大幅高于VWAP，买方力量强劲",
    "弱势偏离": "价格大幅低于VWAP，卖方力量较强",
}


def generate_stock_summary(a: Dict) -> str:
    """Generate single stock analysis summary in Chinese"""
    parts = []
    name = a['name']

    trend = a.get('trend', '横盘')
    trend_desc = _TREND_TEMPLATES.get(trend, "趋势不明确")
    parts.append(f"【技术形态】{trend_desc}。")

    active_signals = []
    for key_path in [
        ('rsi_signal',),
        ('macd', 'signal_text'),
        ('bollinger', 'position'),
        ('kdj', 'signal_text'),
        ('cci', 'signal'),
        ('obv', 'signal'),
        ('atr', 'signal'),
        ('vwap', 'signal'),
    ]:
        if len(key_path) == 1:
            val = a.get(key_path[0], '')
        else:
            val = a.get(key_path[0], {}).get(key_path[1], '')
        if val in _SIGNAL_DESCRIPTIONS:
            active_signals.append(_SIGNAL_DESCRIPTIONS[val])

    if active_signals:
        parts.append("【活跃信号】" + "；".join(active_signals) + "。")

    key_levels = []
    support = a.get('support', 0)
    resistance = a.get('resistance', 0)
    vwap_val = a.get('vwap', {}).get('value', 0)

    if support > 0:
        key_levels.append(f"支撑位 {support:.2f}")
    if resistance > 0:
        key_levels.append(f"阻力位 {resistance:.2f}")
    if vwap_val > 0:
        key_levels.append(f"VWAP {vwap_val:.2f}")

    if key_levels:
        parts.append("【关注价位】" + "、".join(key_levels) + "。")

    composite = a.get('composite_signal', '中性 ⚪')
    score = a.get('composite_score', 0)

    if '多头' in composite:
        outlook = "偏向看多" if '偏' in composite or '弱' in composite else "看多"
    elif '空头' in composite:
        outlook = "偏向看空" if '偏' in composite or '弱' in composite else "看空"
    else:
        outlook = "中性观望"

    parts.append(f"【综合评价】综合评分{score:+.1f}，短期{outlook}。")

    return "".join(parts)
