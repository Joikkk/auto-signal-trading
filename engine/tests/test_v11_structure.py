"""Unit tests for v1.1 Tahap B §6.2 deterministic structure (S1–S7)."""
from __future__ import annotations

import pandas as pd

from engine.indicators.structure import (
    bias_gate_passes,
    detect_structural_trend,
    get_role_pivots,
)


def _df_from_hlc(highs: list[float], lows: list[float], closes: list[float], opens: list[float] | None = None, vols: list[float] | None = None) -> pd.DataFrame:
    n = len(closes)
    opens = opens or closes
    vols = vols or [1000.0] * n
    return pd.DataFrame(
        {
            "ts_ms": [1_700_000_000_000 + i * 3600_000 for i in range(n)],
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": vols,
        }
    )


def test_s1_pivot_anti_lookahead_and_structural_trend():
    # Construct a clear UP sequence: L1(90) -> H1(110) -> L2(95) -> H2(120)
    # Followed by only 3 trailing bars after H2: with N=5, H2 is NOT confirmed yet; with N=3, H2 IS confirmed.
    closes = [
        100, 98, 96, 94, 92, 90,  # idx 5 = L1 (90)
        93, 97, 101, 105, 108, 110,  # idx 11 = H1 (110)
        107, 104, 101, 98, 96, 95,  # idx 17 = L2 (95)
        99, 104, 109, 114, 118, 120,  # idx 23 = H2 (120)
        117, 115, 114,  # only 3 right bars (idx 24, 25, 26)
    ]
    highs = [c + 1.0 for c in closes]
    lows = [c - 1.0 for c in closes]
    df = _df_from_hlc(highs, lows, closes)

    # Setup N=5: pivot at idx 23 needs idx 28 -> must NOT be confirmed at len=27
    pivots_setup = get_role_pivots(df, role="setup")
    assert all(p.index != 23 for p in pivots_setup), "Pivot must not be used before N right bars close"

    # Exec N=3: pivot at idx 23 needs idx 26 -> confirmed at len=27
    pivots_exec = get_role_pivots(df, role="exec")
    assert any(p.index == 23 and p.kind == "HIGH" for p in pivots_exec)
    assert detect_structural_trend(df, window_n=3) == "UP"

    # Add 2 more trailing bars so idx 23 is confirmed for N=5 as well
    closes_more = closes + [113, 112]
    df_more = _df_from_hlc([c + 1.0 for c in closes_more], [c - 1.0 for c in closes_more], closes_more)
    assert detect_structural_trend(df_more, window_n=5) == "UP"

    # Hard bias gate
    assert bias_gate_passes("LONG", "UP") is True
    assert bias_gate_passes("LONG", "NEUTRAL") is True
    assert bias_gate_passes("LONG", "DOWN") is False
    assert bias_gate_passes("SHORT", "UP") is False
    assert bias_gate_passes("SHORT", "DOWN") is True


def test_s2_bos_close_only_and_choch_flag():
    from engine.indicators.structure import detect_bos_choch

    # Build a confirmed pivot high at idx 5 (price 110), then 6 bars below 110 so it's confirmed by idx 10
    closes = [100, 102, 104, 106, 108, 109, 106, 104, 102, 101, 103, 105]
    highs = [101, 103, 105, 107, 109, 110, 107, 105, 103, 102, 104, 112]  # idx 11 wicks to 112 but closes at 105!
    lows = [c - 1.0 for c in closes]
    df_wick = _df_from_hlc(highs, lows, closes)
    assert detect_bos_choch(df_wick, "LONG", window_n=5) is None, "Wick-only break must NOT trigger BOS"

    # Now close strictly above 110 on idx 12
    closes2 = closes + [112.0]
    highs2 = highs + [113.0]
    lows2 = lows + [105.0]
    df_close = _df_from_hlc(highs2, lows2, closes2)
    ev = detect_bos_choch(df_close, "LONG", window_n=5)
    assert ev is not None
    assert ev.event_type == "BOS"
    assert ev.break_idx == 12
    assert ev.broken_level == 110.0

    # Downtrend (H1=120 > H2=110, L1=100 > L2=90) then close > 110 -> CHOCH
    down_c = [
        110, 112, 114, 116, 118, 119,  # idx 5 = H1 (120)
        115, 110, 106, 103, 101, 100,  # idx 11 = L1 (99)
        103, 105, 107, 108, 109, 109.5,  # idx 17 = H2 (110)
        106, 102, 98, 94, 92, 90,  # idx 23 = L2 (89)
        94, 98, 102, 105, 108,  # idx 28 confirms L2
        113,  # idx 29 closes above H2 (110) -> CHOCH
    ]
    down_h = [c + 1.0 if i not in (5, 17) else (120.0 if i == 5 else 110.0) for i, c in enumerate(down_c)]
    down_l = [c - 1.0 for c in down_c]
    df_choch = _df_from_hlc(down_h, down_l, down_c)
    ev_ch = detect_bos_choch(df_choch, "LONG", window_n=5, allow_choch=True)
    assert ev_ch is not None and ev_ch.event_type == "CHOCH"
    assert detect_bos_choch(df_choch, "LONG", window_n=5, allow_choch=False) is None


def test_s3_impulse_displacement_and_confirmed_extreme():
    from engine.indicators.structure import StructureEvent, detect_impulse

    # Weak impulse (< 2.0 ATR): origin=100, extreme=115, ATR=10 -> 1.5 ATR -> rejected
    n = 20
    df = pd.DataFrame(
        {
            "ts_ms": [1_700_000_000_000 + i * 3600_000 for i in range(n)],
            "open": [101.0] * 10 + [102.0] + [110.0] * 9,
            "high": [105.0] * 10 + [115.0] + [112.0] * 9,
            "low": [100.0] * 10 + [101.5] + [108.0] * 9,
            "close": [102.0] * 10 + [114.0] + [109.0] * 9,
            "volume": [1000.0] * n,
            "atr_14": [10.0] * n,
            "vol_ratio": [2.0] * n,
        }
    )
    ev = StructureEvent("BOS", "LONG", break_idx=10, break_ts_ms=int(df["ts_ms"].iloc[10]), broken_level=105.0, broken_pivot_idx=5)
    imp_weak = detect_impulse(df, ev, window_n=5, impulse_min_atr=2.0)
    assert imp_weak.valid is False
    assert imp_weak.range_atr < 2.0

    # Strong impulse (>= 2.0 ATR) where extreme is at last bar -> NOT confirmed yet (anti-lookahead)
    df_strong = df.copy()
    df_strong.loc[19, "high"] = 125.0  # origin=100, extreme=125 -> 2.5 ATR, but at idx 19 (0 right bars)
    imp_unconf = detect_impulse(df_strong, ev, window_n=5, impulse_min_atr=2.0)
    assert imp_unconf.valid is True
    assert imp_unconf.extreme_confirmed is False

    # Extreme at idx 12 with 7 trailing lower bars -> confirmed for N=5
    df_conf = df.copy()
    df_conf.loc[12, "high"] = 126.0
    imp_conf = detect_impulse(df_conf, ev, window_n=5, impulse_min_atr=2.0)
    assert imp_conf.valid is True
    assert imp_conf.extreme_idx == 12
    assert imp_conf.extreme_confirmed is True
