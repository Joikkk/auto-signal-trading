#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stock Analysis - Alert System
3-level alerts: CRITICAL, WARNING, INFO
"""

from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, List, Optional


class AlertLevel(Enum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


class AlertCategory(Enum):
    RSI = "RSI"
    MACD = "MACD"
    BB = "布林带"
    KDJ = "KDJ"
    CCI = "CCI"
    OBV = "OBV"
    VOLUME = "成交量"
    ATR = "ATR"
    VWAP = "VWAP"
    MULTI = "多指标共振"


@dataclass
class Alert:
    level: AlertLevel
    category: AlertCategory
    symbol: str
    name: str
    title: str
    description: str
    price: float = 0
    indicator_value: str = ""


def generate_alerts(analyses: List[Dict]) -> List[Alert]:
    """Generate alerts from analysis results.

    CRITICAL: MACD/KDJ cross, OBV divergence, multi-indicator resonance (>=3)
    WARNING: RSI/CCI extremes, BB touch, KDJ J extreme, volume spike
    INFO: BB narrowing, ATR high volatility, near support/resistance
    """
    alerts = []

    for a in analyses:
        symbol = a['symbol']
        name = a['name']
        price = a['price']

        stock_alerts = []

        # ====== CRITICAL ======
        macd = a.get('macd', {})
        macd_signal = macd.get('signal_text', '')
        if '金叉' in macd_signal:
            stock_alerts.append(Alert(
                level=AlertLevel.CRITICAL, category=AlertCategory.MACD,
                symbol=symbol, name=name, price=price,
                title="MACD 金叉",
                description=f"{name} MACD 出现金叉信号，短期动能转强",
                indicator_value=f"MACD:{macd.get('value', 0):.3f}",
            ))
        elif '死叉' in macd_signal:
            stock_alerts.append(Alert(
                level=AlertLevel.CRITICAL, category=AlertCategory.MACD,
                symbol=symbol, name=name, price=price,
                title="MACD 死叉",
                description=f"{name} MACD 出现死叉信号，短期动能转弱",
                indicator_value=f"MACD:{macd.get('value', 0):.3f}",
            ))

        kdj = a.get('kdj', {})
        kdj_signal = kdj.get('signal_text', '')
        if '金叉' in kdj_signal:
            stock_alerts.append(Alert(
                level=AlertLevel.CRITICAL, category=AlertCategory.KDJ,
                symbol=symbol, name=name, price=price,
                title="KDJ 金叉",
                description=f"{name} KDJ 金叉，K线上穿D线，短期看多",
                indicator_value=f"K:{kdj.get('k', 0):.1f} D:{kdj.get('d', 0):.1f}",
            ))
        elif '死叉' in kdj_signal:
            stock_alerts.append(Alert(
                level=AlertLevel.CRITICAL, category=AlertCategory.KDJ,
                symbol=symbol, name=name, price=price,
                title="KDJ 死叉",
                description=f"{name} KDJ 死叉，K线下穿D线，短期看空",
                indicator_value=f"K:{kdj.get('k', 0):.1f} D:{kdj.get('d', 0):.1f}",
            ))

        obv = a.get('obv', {})
        obv_signal = obv.get('signal', '')
        if '顶背离' in obv_signal:
            stock_alerts.append(Alert(
                level=AlertLevel.CRITICAL, category=AlertCategory.OBV,
                symbol=symbol, name=name, price=price,
                title="OBV 顶背离",
                description=f"{name} 价格上涨但OBV下降，量能不支持上涨",
                indicator_value=f"OBV:{obv.get('value', 0):.0f}",
            ))
        elif '底背离' in obv_signal:
            stock_alerts.append(Alert(
                level=AlertLevel.CRITICAL, category=AlertCategory.OBV,
                symbol=symbol, name=name, price=price,
                title="OBV 底背离",
                description=f"{name} 价格下跌但OBV上升，底部可能有资金介入",
                indicator_value=f"OBV:{obv.get('value', 0):.0f}",
            ))

        # ====== WARNING ======
        rsi_signal = a.get('rsi_signal', '')
        rsi_val = a.get('rsi', 50)
        if rsi_signal == '超买':
            stock_alerts.append(Alert(
                level=AlertLevel.WARNING, category=AlertCategory.RSI,
                symbol=symbol, name=name, price=price,
                title="RSI 超买",
                description=f"{name} RSI={rsi_val:.1f}，进入超买区域",
                indicator_value=f"RSI:{rsi_val:.1f}",
            ))
        elif rsi_signal == '超卖':
            stock_alerts.append(Alert(
                level=AlertLevel.WARNING, category=AlertCategory.RSI,
                symbol=symbol, name=name, price=price,
                title="RSI 超卖",
                description=f"{name} RSI={rsi_val:.1f}，进入超卖区域",
                indicator_value=f"RSI:{rsi_val:.1f}",
            ))

        cci = a.get('cci', {})
        cci_signal = cci.get('signal', '')
        cci_val = cci.get('value', 0)
        if '超买' in cci_signal:
            stock_alerts.append(Alert(
                level=AlertLevel.WARNING, category=AlertCategory.CCI,
                symbol=symbol, name=name, price=price,
                title=f"CCI {'极度' if '极度' in cci_signal else ''}超买",
                description=f"{name} CCI={cci_val:.1f}，价格偏离均值过大",
                indicator_value=f"CCI:{cci_val:.1f}",
            ))
        elif '超卖' in cci_signal:
            stock_alerts.append(Alert(
                level=AlertLevel.WARNING, category=AlertCategory.CCI,
                symbol=symbol, name=name, price=price,
                title=f"CCI {'极度' if '极度' in cci_signal else ''}超卖",
                description=f"{name} CCI={cci_val:.1f}，价格偏离均值过大",
                indicator_value=f"CCI:{cci_val:.1f}",
            ))

        bb = a.get('bollinger', {})
        bb_pos = bb.get('position', '')
        if bb_pos == '触上轨':
            stock_alerts.append(Alert(
                level=AlertLevel.WARNING, category=AlertCategory.BB,
                symbol=symbol, name=name, price=price,
                title="触及布林上轨",
                description=f"{name} 价格触及布林带上轨，可能面临压力",
                indicator_value=f"上轨:{bb.get('upper', 0):.2f}",
            ))
        elif bb_pos == '触下轨':
            stock_alerts.append(Alert(
                level=AlertLevel.WARNING, category=AlertCategory.BB,
                symbol=symbol, name=name, price=price,
                title="触及布林下轨",
                description=f"{name} 价格触及布林带下轨，可能获得支撑",
                indicator_value=f"下轨:{bb.get('lower', 0):.2f}",
            ))

        j_val = kdj.get('j', 50)
        if j_val > 100 and '金叉' not in kdj_signal and '死叉' not in kdj_signal:
            stock_alerts.append(Alert(
                level=AlertLevel.WARNING, category=AlertCategory.KDJ,
                symbol=symbol, name=name, price=price,
                title="KDJ J值超买",
                description=f"{name} J值={j_val:.1f}（>100），短期可能回调",
                indicator_value=f"J:{j_val:.1f}",
            ))
        elif j_val < 0 and '金叉' not in kdj_signal and '死叉' not in kdj_signal:
            stock_alerts.append(Alert(
                level=AlertLevel.WARNING, category=AlertCategory.KDJ,
                symbol=symbol, name=name, price=price,
                title="KDJ J值超卖",
                description=f"{name} J值={j_val:.1f}（<0），短期可能反弹",
                indicator_value=f"J:{j_val:.1f}",
            ))

        vol_ratio = a.get('volume_ratio', 1)
        if vol_ratio > 2.0:
            stock_alerts.append(Alert(
                level=AlertLevel.WARNING, category=AlertCategory.VOLUME,
                symbol=symbol, name=name, price=price,
                title="异常放量",
                description=f"{name} 成交量为近20日均值的{vol_ratio:.1f}倍",
                indicator_value=f"量比:{vol_ratio:.1f}x",
            ))

        # ====== INFO ======
        if bb_pos == '收窄':
            stock_alerts.append(Alert(
                level=AlertLevel.INFO, category=AlertCategory.BB,
                symbol=symbol, name=name, price=price,
                title="布林带收窄",
                description=f"{name} 布林带宽度收窄，可能即将变盘",
                indicator_value=f"带宽:{bb.get('width', 0):.2f}%",
            ))

        atr = a.get('atr', {})
        atr_signal = atr.get('signal', '')
        if '高波动' in atr_signal:
            stock_alerts.append(Alert(
                level=AlertLevel.INFO, category=AlertCategory.ATR,
                symbol=symbol, name=name, price=price,
                title="高波动性",
                description=f"{name} ATR波动率{atr.get('pct', 0):.2f}%，波动显著扩大",
                indicator_value=f"ATR:{atr.get('value', 0):.2f}",
            ))

        support = a.get('support', 0)
        resistance = a.get('resistance', 0)
        if support > 0 and abs(price - support) / support <= 0.02:
            stock_alerts.append(Alert(
                level=AlertLevel.INFO, category=AlertCategory.VWAP,
                symbol=symbol, name=name, price=price,
                title="接近支撑位",
                description=f"{name} 当前价格接近近期支撑位 {support:.2f}",
                indicator_value=f"支撑:{support:.2f}",
            ))
        if resistance > 0 and abs(price - resistance) / resistance <= 0.02:
            stock_alerts.append(Alert(
                level=AlertLevel.INFO, category=AlertCategory.VWAP,
                symbol=symbol, name=name, price=price,
                title="接近阻力位",
                description=f"{name} 当前价格接近近期阻力位 {resistance:.2f}",
                indicator_value=f"阻力:{resistance:.2f}",
            ))

        # ====== Multi-indicator resonance (CRITICAL) ======
        bullish_count = 0
        bearish_count = 0

        if rsi_signal in ('超卖', '偏强'):
            bullish_count += 1
        if '金叉' in macd_signal or macd_signal == '多头':
            bullish_count += 1
        if bb_pos == '触下轨':
            bullish_count += 1
        if '金叉' in kdj_signal or kdj.get('j', 50) < 0:
            bullish_count += 1
        if '超卖' in cci_signal:
            bullish_count += 1
        if '底背离' in obv_signal:
            bullish_count += 1

        if rsi_signal in ('超买', '偏弱'):
            bearish_count += 1
        if '死叉' in macd_signal or macd_signal == '空头':
            bearish_count += 1
        if bb_pos == '触上轨':
            bearish_count += 1
        if '死叉' in kdj_signal or kdj.get('j', 50) > 100:
            bearish_count += 1
        if '超买' in cci_signal:
            bearish_count += 1
        if '顶背离' in obv_signal:
            bearish_count += 1

        if bullish_count >= 3:
            stock_alerts.append(Alert(
                level=AlertLevel.CRITICAL, category=AlertCategory.MULTI,
                symbol=symbol, name=name, price=price,
                title=f"多指标看多共振 ({bullish_count}个)",
                description=f"{name} 有{bullish_count}个指标同时发出看多信号",
                indicator_value=f"共振:{bullish_count}",
            ))
        elif bearish_count >= 3:
            stock_alerts.append(Alert(
                level=AlertLevel.CRITICAL, category=AlertCategory.MULTI,
                symbol=symbol, name=name, price=price,
                title=f"多指标看空共振 ({bearish_count}个)",
                description=f"{name} 有{bearish_count}个指标同时发出看空信号",
                indicator_value=f"共振:{bearish_count}",
            ))

        alerts.extend(stock_alerts)

    level_order = {AlertLevel.CRITICAL: 0, AlertLevel.WARNING: 1, AlertLevel.INFO: 2}
    alerts.sort(key=lambda x: level_order[x.level])

    return alerts
