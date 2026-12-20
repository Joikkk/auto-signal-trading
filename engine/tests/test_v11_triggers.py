"""Unit tests for v1.1 Tahap B §6.3 triggers, anti-chase, and breakout retest (T1–T5)."""
from __future__ import annotations

import pandas as pd

from engine.indicators.fibonacci import FibRetracement
from engine.strategies.triggers import evaluate_trigger_t1_t3, make_setup_set_id


def _base_params() -> dict:
    return {
        "trigger": {
            "type": "either",
            "touch_window_bars": 3,
            "min_body_atr": 0.3,
            "max_body_atr": 1.5,
            "close_location_min": 0.6,
            "min_vol_ratio": 1.0,
        },
        "anti_chase": {
            "enabled": True,
            "min_retrace": 0.236,
            "max_close_above_zone_atr": 0.5,
            "rsi_max_long": 70,
            "rsi_min_short": 30,
        },
    }


def _make_exec_df(
    last_open: float,
    last_high: float,
    last_low: float,
    last_close: float,
    atr: float = 10.0,
    vol_ratio: float = 1.4,
    rsi: float = 55.0,
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ts_ms": [1_700_000_000_000 + i * 900_000 for i in range(4)],
            "open": [150.0, 148.0, 147.0, last_open],
            "high": [151.0, 149.0, 147.5, last_high],
            "low": [147.0, 145.0, 143.0, last_low],
            "close": [148.0, 146.5, 144.0, last_close],  # prev candle bearish: 147 -> 144 (body 3)
            "volume": [1000.0, 1000.0, 1000.0, 1400.0],
            "atr_14": [atr] * 4,
            "vol_ratio": [1.0, 1.0, 1.0, vol_ratio],
            "rsi_14": [50.0, 48.0, 46.0, rsi],
        }
    )


def test_t1_t3_valid_engulfing_and_body_bounds():
    params = _base_params()
    fib = FibRetracement("LONG", 100.0, 200.0, 138.2, 150.0, 121.4, False)

    # Valid engulfing: open=143.5 <= 144, close=149.5 >= 147, body=6.0 = 0.6 ATR, close_loc=(149.5-143)/(150-143)=0.93
    df_ok = _make_exec_df(last_open=143.5, last_high=150.0, last_low=143.0, last_close=149.5, atr=10.0)
    res = evaluate_trigger_t1_t3(df_ok, direction="LONG", zone_low=140.0, zone_high=148.0, params=params, fib=fib)
    assert res.passed is True
    assert res.trigger_type == "engulfing"

    # T3: body = 1.8 ATR (> 1.5 ATR max) -> rejected
    df_big = _make_exec_df(last_open=134.0, last_high=152.5, last_low=133.5, last_close=152.0, atr=10.0)
    res_big = evaluate_trigger_t1_t3(df_big, direction="LONG", zone_low=140.0, zone_high=148.0, params=params, fib=fib)
    assert res_big.passed is False and res_big.reject_reason == "t3_body_too_large"

    # T3: body = 0.2 ATR (< 0.3 ATR min) -> rejected (break_prev_high with tiny body)
    df_tiny = _make_exec_df(last_open=146.0, last_high=148.2, last_low=145.8, last_close=148.0, atr=10.0)
    res_tiny = evaluate_trigger_t1_t3(df_tiny, direction="LONG", zone_low=140.0, zone_high=148.0, params=params, fib=fib)
    assert res_tiny.passed is False and res_tiny.reject_reason == "t3_body_too_small"


def test_t2_anti_chase_rejects_shallow_fib_01():
    params = _base_params()
    # Fib origin=100, extreme=200 -> price 190 has r(190) = 0.10 < 0.236 -> rejected
    fib = FibRetracement("LONG", 100.0, 200.0, 138.2, 150.0, 121.4, False)
    df_chase = pd.DataFrame(
        {
            "ts_ms": [1, 2, 3, 4],
            "open": [191.0, 190.0, 188.0, 184.0],
            "high": [192.0, 191.0, 189.0, 191.0],
            "low": [188.0, 186.0, 184.0, 183.5],
            "close": [190.0, 188.0, 184.5, 190.0],
            "volume": [1000.0] * 4,
            "atr_14": [10.0] * 4,
            "vol_ratio": [1.5] * 4,
            "rsi_14": [60.0] * 4,
        }
    )
    res = evaluate_trigger_t1_t3(df_chase, direction="LONG", zone_low=182.0, zone_high=188.0, params=params, fib=fib)
    assert res.passed is False
    assert res.reject_reason == "t2_shallow_retrace"

    # T4: deterministic setup set ID
    id1 = make_setup_set_id("BTCUSDT", "intraday", "LONG", 1700000000000, 140.0, 148.0)
    id2 = make_setup_set_id("BTCUSDT", "intraday", "LONG", 1700000000000, 140.0, 148.0)
    id3 = make_setup_set_id("BTCUSDT", "intraday", "SHORT", 1700000000000, 140.0, 148.0)
    assert id1 == id2 and id1 != id3


def test_t5_breakout_retest_expiry_and_invalidation():
    from engine.strategies.triggers import detect_breakout_setup

    params = {
        "strategies": {
            "breakout": {
                "entry_mode": "retest",
                "retest_max_setup_bars": 5,
                "min_body_range_ratio": 0.60,
                "min_volume_ratio": 1.8,
            }
        }
    }
    # 21 flat bars (high=100), bar 21 breaks out strongly (open=99, close=108, high=109, low=99, vol=2.5)
    base_rows = [(1000 + i * 3600_000, 96.0, 100.0, 95.0, 97.0, 1000.0, 4.0, 1.0) for i in range(21)]
    break_bar = (1000 + 21 * 3600_000, 99.0, 109.0, 99.0, 108.0, 2500.0, 4.0, 2.5)

    # 3 bars after breakout holding above 100 -> valid retest setup (age=3 <= 5)
    hold_3 = [(1000 + (22 + i) * 3600_000, 106.0, 107.0, 100.5, 103.0, 900.0, 4.0, 0.9) for i in range(3)]
    df_ok = pd.DataFrame(base_rows + [break_bar] + hold_3, columns=["ts_ms", "open", "high", "low", "close", "volume", "atr_14", "vol_ratio"])
    setup = detect_breakout_setup(df_ok, direction="LONG", setup_sr_zones=[], params=params)
    assert setup is not None
    assert setup.broken_level == 100.0
    assert abs(setup.zone_low - 99.0) < 1e-6 and abs(setup.zone_high - 101.0) < 1e-6

    # 6 bars after breakout -> expired (age=6 > 5) -> rejected
    hold_6 = [(1000 + (22 + i) * 3600_000, 106.0, 107.0, 100.5, 103.0, 900.0, 4.0, 0.9) for i in range(6)]
    df_exp = pd.DataFrame(base_rows + [break_bar] + hold_6, columns=["ts_ms", "open", "high", "low", "close", "volume", "atr_14", "vol_ratio"])
    assert detect_breakout_setup(df_exp, direction="LONG", setup_sr_zones=[], params=params) is None

    # Close back below broken_level - 0.25*ATR (99.0) -> invalidated
    df_inv = df_ok.copy()
    df_inv.loc[23, "close"] = 98.0
    assert detect_breakout_setup(df_inv, direction="LONG", setup_sr_zones=[], params=params) is None


def test_saran1_soft_volume_rejection_and_saran2_watch_zone():
    from engine.strategies.triggers import evaluate_watch_zone_limit

    params = _base_params()
    params["trigger"]["allow_rejection_candle"] = True
    params["trigger"]["soft_volume_gate"] = True
    params["entry"] = {"allow_watch_zone": True, "watch_zone_max_dist_atr": 2.5}

    # Bullish rejection candle inside zone with low vol (0.5x) -> passes when soft_volume_gate=True
    df_rej = _make_exec_df(last_open=143.5, last_high=147.2, last_low=143.0, last_close=146.8, atr=10.0, vol_ratio=0.5)
    res = evaluate_trigger_t1_t3(df_rej, direction="LONG", zone_low=140.0, zone_high=148.0, params=params, fib=None, require_retrace_depth=False)
    assert res.passed is True and res.trigger_type == "rejection_close"

    # Price 1.5 ATR above zone_high (148 + 15 = 163) -> watch zone limit passes
    df_watch = _make_exec_df(last_open=162.0, last_high=164.0, last_low=161.0, last_close=163.0, atr=10.0, rsi=55.0)
    w = evaluate_watch_zone_limit(df_watch, direction="LONG", zone_low=140.0, zone_high=148.0, params=params)
    assert w.passed is True and w.trigger_type == "limit_watch"

    # Price 4.0 ATR above zone_high (188) -> outside watch_zone_max_dist_atr -> rejected
    df_far = _make_exec_df(last_open=187.0, last_high=189.0, last_low=186.0, last_close=188.0, atr=10.0, rsi=55.0)
    w_far = evaluate_watch_zone_limit(df_far, direction="LONG", zone_low=140.0, zone_high=148.0, params=params)
    assert w_far.passed is False
