"""Unit tests for v1.1 Tahap B §6.1 foundations (B4–B8)."""
from __future__ import annotations

import pandas as pd

from engine.indicators.sr_detector import build_sr_zones
from engine.indicators.ta_core import add_core_indicators


def _make_stepped_pivot_df(atr_val: float = 10.0) -> pd.DataFrame:
    """Builds a synthetic OHLCV DataFrame with stepped swing highs spaced by 0.4 * ATR
    (which would chain into a > 2 ATR wide zone under last-element clustering)."""
    rows = []
    # Create 6 swing peaks at 100, 104, 108, 112, 116, 120 (0.4 ATR apart, total span 2.0 ATR)
    base = 90.0
    peaks = [100.0, 104.0, 108.0, 112.0, 116.0, 120.0]
    ts = 1_700_000_000_000
    for peak in peaks:
        # 5 bars leading up
        for _ in range(5):
            rows.append((ts, base, base + 2.0, base - 2.0, base, 1000.0, atr_val))
            ts += 3600_000
        # Peak bar
        rows.append((ts, base, peak, base - 1.0, base + 1.0, 1000.0, atr_val))
        ts += 3600_000
    # Trailing 6 bars so last peak is confirmed (window_n=5)
    for _ in range(6):
        rows.append((ts, base, base + 2.0, base - 2.0, base, 1000.0, atr_val))
        ts += 3600_000
    return pd.DataFrame(rows, columns=["ts_ms", "open", "high", "low", "close", "volume", "atr_14"])


def test_b4_sr_clustering_mean_and_max_width_atr():
    atr_val = 10.0
    df = _make_stepped_pivot_df(atr_val=atr_val)
    zones = build_sr_zones(df, window_n=5, merge_atr_mult=0.5, max_zone_width_atr=1.0)
    assert len(zones) >= 2, "Stepped pivots spanning 2 ATR must split into multiple zones"
    for z in zones:
        assert (z.high - z.low) <= 1.0 * atr_val + 1e-9, f"Zone width {z.high - z.low} exceeded 1 ATR"


def test_b6_vol_ma_20_excludes_current_candle():
    n = 25
    vols = [100.0] * (n - 1) + [200.0]
    df = pd.DataFrame(
        {
            "ts_ms": [1_700_000_000_000 + i * 3600_000 for i in range(n)],
            "open": [100.0] * n,
            "high": [101.0] * n,
            "low": [99.0] * n,
            "close": [100.5] * n,
            "volume": vols,
        }
    )
    out = add_core_indicators(df)
    assert pd.isna(out["vol_ma_20"].iloc[19]), "Need 20 prior candles before vol_ma_20 is valid"
    assert abs(float(out["vol_ma_20"].iloc[-1]) - 100.0) < 1e-9
    assert abs(float(out["vol_ratio"].iloc[-1]) - 2.0) < 1e-9
