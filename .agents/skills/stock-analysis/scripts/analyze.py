#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Quick Stock Analysis Script
Usage: python analyze.py SYMBOL [NAME]

Example:
    python analyze.py NVDA NVIDIA
    python analyze.py TSLA Tesla
    python analyze.py 0700.HK Tencent
"""

import sys
import os

# Ensure UTF-8 output on Windows
if sys.platform == 'win32':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

import yfinance as yf
from indicators import calculate_all_indicators
from analyzers import analyze_stock
from alerts import generate_alerts
from summary_generator import generate_stock_summary


def main():
    if len(sys.argv) < 2:
        print("Usage: python analyze.py SYMBOL [NAME]")
        print("Example: python analyze.py NVDA NVIDIA")
        sys.exit(1)

    symbol = sys.argv[1].upper()
    name = sys.argv[2] if len(sys.argv) > 2 else symbol

    print(f"Fetching data for {name} ({symbol})...")
    df = yf.Ticker(symbol).history(period='60d')

    if df.empty:
        print(f"Error: No data found for {symbol}")
        sys.exit(1)

    result = analyze_stock(symbol, name, df)
    alerts = generate_alerts([result])

    print(f"\n{'='*50}")
    print(f"  {name} ({symbol}) Analysis")
    print(f"{'='*50}")
    print(f"Price: {result['price']:.2f}")
    print(f"Daily Change: {result['daily_change']:+.2f}%")
    print(f"Weekly Change: {result['weekly_change']:+.2f}%")
    print(f"Monthly Change: {result['monthly_change']:+.2f}%")
    print(f"Trend: {result['trend']}")
    print(f"Composite Signal: {result['composite_signal']}")
    print(f"Composite Score: {result['composite_score']}")
    print(f"\n--- Indicators ---")
    print(f"RSI: {result['rsi']:.1f} | {result['rsi_signal']}")
    print(f"MACD: {result['macd']['value']:.4f} | Hist: {result['macd']['histogram']:.4f} | {result['macd']['signal_text']}")
    print(f"BB: Upper={result['bollinger']['upper']:.2f} Mid={result['bollinger']['middle']:.2f} Lower={result['bollinger']['lower']:.2f} | {result['bollinger']['position']}")
    print(f"KDJ: K={result['kdj']['k']:.1f} D={result['kdj']['d']:.1f} J={result['kdj']['j']:.1f} | {result['kdj']['signal_text']}")
    print(f"ATR: {result['atr']['value']:.2f} ({result['atr']['pct']:.2f}%) | {result['atr']['signal']}")
    print(f"OBV: {result['obv']['value']:.0f} | MA5={result['obv']['ma5']:.0f} | {result['obv']['signal']}")
    print(f"CCI: {result['cci']['value']:.1f} | {result['cci']['signal']}")
    print(f"VWAP: {result['vwap']['value']:.2f} | Dev={result['vwap']['deviation']:.2f}% | {result['vwap']['signal']}")
    print(f"\n--- Key Levels ---")
    print(f"MA5={result['ma5']:.2f} MA10={result['ma10']:.2f} MA20={result['ma20']:.2f}")
    print(f"Support: {result['support']:.2f} | Resistance: {result['resistance']:.2f}")
    print(f"Volume: {result['volume_signal']} | Ratio={result['volume_ratio']:.2f}")

    if alerts:
        print(f"\n--- Alerts ---")
        for al in alerts:
            print(f"  [{al.level.value.upper()}] [{al.category.value}] {al.title}: {al.description}")

    print(f"\n--- Summary ---")
    print(generate_stock_summary(result))


if __name__ == '__main__':
    main()
