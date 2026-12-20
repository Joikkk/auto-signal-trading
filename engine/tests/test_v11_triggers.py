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
