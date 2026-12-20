"""Unit tests for v1.1 Tahap B §6.5 vetoes (V2–V8), C2 funding veto, and C4/I6 regime hysteresis."""
from __future__ import annotations

import pandas as pd

from engine.indicators.regime import update_regime_with_hysteresis
from engine.strategies.vetoes import check_funding_veto, evaluate_vetoes


def test_c4_i6_regime_hysteresis_requires_2_bars_to_exit():
    # Enter Strong Bearish on 1 bar
    st, streak = update_regime_with_hysteresis("NEUTRAL", 0, "STRONG_BEARISH", exit_bars=2)
    assert st == "STRONG_BEARISH" and streak == 0

    # 1st NEUTRAL bar -> stays STRONG_BEARISH (streak=1)
    st, streak = update_regime_with_hysteresis(st, streak, "NEUTRAL", exit_bars=2)
    assert st == "STRONG_BEARISH" and streak == 1

    # 2nd consecutive NEUTRAL bar -> exits to NEUTRAL
    st, streak = update_regime_with_hysteresis(st, streak, "NEUTRAL", exit_bars=2)
    assert st == "NEUTRAL" and streak == 0


def test_c2_funding_veto_long_and_short():
    params = {
        "crypto_funding": {
            "veto_enabled": True,
            "overheated_long_avg_7d": 0.0003,
            "extreme_long_latest": 0.0005,
            "overheated_short_avg_7d": -0.0002,
            "extreme_short_latest": -0.0002,
        }
    }
    # Extreme latest positive funding vetoes LONG
    assert check_funding_veto("LONG", latest_funding=0.0006, funding_history_7d=[], params=params).triggered is True
    # Overheated 7d avg > 0.0003 and last 3 > 0 vetoes LONG
    assert check_funding_veto("LONG", latest_funding=0.0002, funding_history_7d=[0.0004] * 10, params=params).triggered is True
    # Normal funding passes
    assert check_funding_veto("LONG", latest_funding=0.0001, funding_history_7d=[0.0001] * 10, params=params).triggered is False
    # Extreme negative funding vetoes SHORT
    assert check_funding_veto("SHORT", latest_funding=-0.0003, funding_history_7d=[], params=params).triggered is True


def test_v2_v5_v6_v7_v8_vetoes():
    params = {
        "vetoes": {
            "overextended": {"enabled": True, "max_atr_from_ema20": 3.0},
            "idx_daily_spike": {"enabled": True, "max_daily_change_pct": 15.0},
            "breakout_min_adx": {"enabled": True, "value": 18.0},
            "max_atr_percentile": {"enabled": False, "value": 95.0},
        },
        "regime": {"btc_brake_enabled": True, "ihsg_brake_enabled": True},
        "crypto_funding": {"veto_enabled": True},
    }
    edf = pd.DataFrame(
        {
            "close": [100.0, 120.0],  # +20% spike -> triggers V7 on IDX; close-ema20 = 10 = 5 ATR -> triggers V2
            "ema_20": [100.0, 110.0],
            "atr_14": [2.0, 2.0],
            "adx_14": [14.0, 14.0],  # < 18 -> triggers V8_ADX on breakout
        }
    )
    # Crypto altcoin with BTC STRONG_BEARISH -> V2, V5, V8_ADX triggered
    res_alt = evaluate_vetoes(
        market="crypto", symbol="ETHUSDT", strategy_type="breakout", direction="LONG",
        exec_df=edf, setup_df=edf, params=params, btc_regime="STRONG_BEARISH",
    )
    triggered_alt = {v.code for v in res_alt if v.triggered}
    assert {"V2", "V5", "V8_ADX"}.issubset(triggered_alt)

    # BTCUSDT itself is exempt from V5
    res_btc = evaluate_vetoes(
        market="crypto", symbol="BTCUSDT", strategy_type="intraday", direction="LONG",
        exec_df=edf, setup_df=edf, params=params, btc_regime="STRONG_BEARISH",
    )
    assert "V5" not in {v.code for v in res_btc if v.triggered}

    # IDX with IHSG STRONG_BEARISH and +20% spike -> V6 and V7 triggered
    res_idx = evaluate_vetoes(
        market="idx", symbol="BBCA.JK", strategy_type="swing", direction="LONG",
        exec_df=edf, setup_df=edf, params=params, ihsg_regime="STRONG_BEARISH",
    )
    triggered_idx = {v.code for v in res_idx if v.triggered}
    assert {"V6", "V7"}.issubset(triggered_idx)
