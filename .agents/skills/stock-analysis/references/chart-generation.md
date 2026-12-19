# Chart Generation Reference

## Static Charts (matplotlib)

Location: `scripts/charts/static_charts.py`

### Single Stock Composite Chart

Generates a 5-panel PNG chart:
1. **K-line + MA + Bollinger Bands** (with latest price, high/low annotations, composite badge)
2. **Volume** (color-coded by price direction)
3. **MACD** (gradient histogram bars)
4. **RSI** (with 30/70 threshold lines)
5. **KDJ** (K, D, J lines)

Supports light/dark themes. Uses Chinese convention (red = up, green = down).

### Quick Generation

```bash
cd <skill-root>/scripts
python -c "
import yfinance as yf
from indicators import calculate_all_indicators
from analyzers import analyze_stock

symbol = 'NVDA'
df = yf.Ticker(symbol).history(period='60d')
result = analyze_stock(symbol, 'NVIDIA', df)

from charts.static_charts import generate_stock_chart
chart_path = generate_stock_chart(result, output_dir='./output/charts')
print(f'Chart saved to: {chart_path}')
"
```

### Heatmap and Comparison Charts

```python
from charts.static_charts import generate_heatmap_chart, generate_comparison_chart

# Heatmap: daily/weekly/monthly change grid for all stocks
generate_heatmap_chart(all_analyses, output_dir='./output/charts')

# Normalized comparison: all stocks from 100% baseline
generate_comparison_chart(all_analyses, output_dir='./output/charts')
```

## Interactive Charts (Plotly)

Location: `scripts/charts/interactive_charts.py`

Generates a self-contained HTML file with:
- K-line + MA + Bollinger Bands (with buy/sell signal triangles)
- Volume + 5-day average volume line
- MACD/RSI/KDJ subplots
- TreeMap for market overview
- Normalized trend comparison with hover tooltips
- Theme toggle, back-to-top button, sticky table headers

```bash
cd <skill-root>/scripts
python -c "
from charts.interactive_charts import generate_interactive_report
# Generates output/stock_report_YYYYMMDD_interactive.html
generate_interactive_report(all_analyses)
"
```

## Output Locations

| Type | Path Pattern |
|------|-------------|
| Static charts | `output/charts/*.png` |
| Interactive report | `output/stock_report_YYYYMMDD_interactive.html` |
