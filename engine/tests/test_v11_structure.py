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


def test_s4_order_block_freshness_and_mitigation():
    from engine.indicators.order_blocks import detect_order_block
    from engine.indicators.structure import ImpulseLeg

    # idx 4 is bearish OB candle: open=104, close=101, low=100, high=105
    # impulse origin=idx 5, extreme=idx 8 (high=130)
    # idx 9..11 pull back without touching 105 (lows >= 110) -> fresh
    df_fresh = pd.DataFrame(
        {
            "ts_ms": [1_700_000_000_000 + i * 3600_000 for i in range(12)],
            "open":  [103, 103, 103, 103, 104, 101, 108, 115, 122, 125, 120, 115],
            "high":  [104, 104, 104, 104, 105, 108, 116, 123, 130, 126, 121, 116],
            "low":   [102, 102, 102, 102, 100, 100, 107, 114, 121, 118, 112, 104],  # idx 11 is current bar
            "close": [103, 103, 103, 103, 101, 107, 115, 122, 128, 120, 115, 110],
            "volume": [1000.0] * 12,
        }
    )
    imp = ImpulseLeg("LONG", origin_idx=5, origin_price=100.0, extreme_idx=8, extreme_price=130.0, extreme_confirmed=True, range_atr=3.0, bos_body_ratio=0.8, bos_vol_ratio=2.0, valid=True)
    ob = detect_order_block(df_fresh, imp, lookback_bars=5, zone_mode="full", require_fresh=True)
    assert ob is not None
    assert ob.candle_idx == 4
    assert ob.low == 100.0 and ob.high == 105.0 and ob.is_fresh is True

    # If idx 10 already touched OB (low=104 <= 105) before current bar idx 11 -> NOT fresh -> rejected when require_fresh=True
    df_touched = df_fresh.copy()
    df_touched.loc[10, "low"] = 104.0
    assert detect_order_block(df_touched, imp, require_fresh=True) is None
    ob_relaxed = detect_order_block(df_touched, imp, require_fresh=False)
    assert ob_relaxed is not None and ob_relaxed.is_fresh is False

    # If idx 10 closed below OB.low (99 < 100) -> mitigated -> always None
    df_mitigated = df_fresh.copy()
    df_mitigated.loc[10, "close"] = 99.0
    assert detect_order_block(df_mitigated, imp, require_fresh=False) is None


def test_s5_fibonacci_golden_zone_and_invalidation():
    from engine.indicators.fibonacci import compute_fib_retracement
    from engine.indicators.structure import ImpulseLeg

    df = pd.DataFrame(
        {
            "ts_ms": [1_700_000_000_000 + i * 3600_000 for i in range(10)],
            "open": [100.0] * 10,
            "high": [105.0, 120.0, 140.0, 160.0, 200.0, 180.0, 160.0, 150.0, 145.0, 142.0],
            "low": [98.0, 110.0, 130.0, 150.0, 170.0, 155.0, 145.0, 140.0, 138.0, 138.0],
            "close": [100.0, 118.0, 138.0, 158.0, 195.0, 175.0, 155.0, 148.0, 142.0, 141.0],
            "volume": [1000.0] * 10,
        }
    )
    # Unconfirmed extreme -> None when require_confirmed_extreme=True
    imp_unconf = ImpulseLeg("LONG", 0, 100.0, 4, 200.0, False, 4.0, 0.8, 2.0, True)
    assert compute_fib_retracement(df, imp_unconf, require_confirmed_extreme=True) is None

    # Confirmed extreme: origin=100, extreme=200 -> golden [138.2, 150.0], inv=121.4
    imp_conf = ImpulseLeg("LONG", 0, 100.0, 4, 200.0, True, 4.0, 0.8, 2.0, True)
    fib = compute_fib_retracement(df, imp_conf, require_confirmed_extreme=True)
    assert fib is not None
    assert abs(fib.golden_low - 138.2) < 1e-6
    assert abs(fib.golden_high - 150.0) < 1e-6
    assert abs(fib.invalidation_level - 121.4) < 1e-6
    assert fib.invalidated is False
    assert abs(fib.depth(150.0) - 0.5) < 1e-6

    # Close below 121.4 invalidates setup
    df_inv = df.copy()
    df_inv.loc[9, "close"] = 120.0
    fib_inv = compute_fib_retracement(df_inv, imp_conf)
    assert fib_inv is not None and fib_inv.invalidated is True


def test_s7_confluence_zone_gate_and_width():
    from engine.indicators.fibonacci import FibRetracement
    from engine.indicators.order_blocks import OrderBlock
    from engine.indicators.sr_detector import SRZone
    from engine.indicators.zones import build_confluence_zone

    fib = FibRetracement("LONG", origin=100.0, extreme=200.0, golden_low=138.2, golden_high=150.0, invalidation_level=121.4, invalidated=False)
    ob_far = OrderBlock("LONG", 2, 1000, low=102.0, high=108.0, is_fresh=True, is_mitigated=False)
    sr_near = SRZone(low=140.0, high=148.0, kind="SUPPORT", touches=3, last_touch_idx=5, is_major=True)

    # Only Fib (no overlap with ob_far, no SR) -> confluence=1 rejected when min_confluence=2
    assert build_confluence_zone(
        direction="LONG",
        atr_setup=12.0,
        impulse_extreme=200.0,
        order_block=ob_far,
        fib=fib,
        setup_sr_zones=[],
        min_confluence=2,
    ) is None

    # Same with min_confluence=1 -> accepted (width 11.8 / 12.0 <= 1.0 ATR)
    z1 = build_confluence_zone(
        direction="LONG",
        atr_setup=12.0,
        impulse_extreme=200.0,
        order_block=ob_far,
        fib=fib,
        setup_sr_zones=[],
        min_confluence=1,
    )
    assert z1 is not None and z1.confluence_count == 1

    # Fib + overlapping OB + overlapping SR -> confluence=3, intersection <= 1 ATR
    ob_overlap = OrderBlock("LONG", 2, 1000, low=139.0, high=146.0, is_fresh=True, is_mitigated=False)
    z3 = build_confluence_zone(
        direction="LONG",
        atr_setup=10.0,
        impulse_extreme=200.0,
        order_block=ob_overlap,
        fib=fib,
        setup_sr_zones=[sr_near],
        min_confluence=2,
        max_width_atr=1.0,
    )
    assert z3 is not None
    assert z3.confluence_count == 3
    assert set(z3.components) == {"ob", "fib", "sr"}
    assert z3.low == 140.0 and z3.high == 146.0
    assert z3.width_atr <= 1.0
