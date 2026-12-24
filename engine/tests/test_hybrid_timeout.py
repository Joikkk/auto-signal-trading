"""Hybrid TIMEOUT rule (v1.1.0-dev.3): intraday 3d, breakout 14d / 10 IDX days, swing no timeout."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from engine.backtest.cli import _bars_for_strategy, idx_bars_per_trading_day
from engine.config_loader import load_strategy_params
from engine.evaluation.forward_test import step_forward_test
from engine.evaluation.simulator import simulate_signal_outcome
from engine.evaluation.validity import WIB, add_idx_trading_days, compute_signal_deadlines
from engine.providers.base import Candle

NOW = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)  # Mon 10:00 WIB


def _cfg(strategy: str) -> dict:
    return load_strategy_params()["strategies"][strategy]


def test_yaml_hybrid_timeout_values():
    p = load_strategy_params()
    s = p["strategies"]
    assert p["strategy_version"] == "v2.0.0-ob-radar"
    assert s["scalping"]["max_hold_hours_crypto"] == 4 and s["scalping"]["max_hold_hours_idx"] == 4
    assert s["intraday"]["max_hold_days_crypto"] == 3 and "max_hold_hours_crypto" not in s["intraday"]
    assert s["intraday"]["max_hold_trading_days_idx"] == 3 and "max_hold_same_day_idx" not in s["intraday"]
    assert s["breakout"]["max_hold_days_crypto"] == 14 and s["breakout"]["max_hold_trading_days_idx"] == 10
    assert s["swing"]["disable_timeout"] is True
    for name in ("scalping", "intraday", "breakout"):
        assert not s[name].get("disable_timeout", False)


def test_deadlines_crypto():
    _, intraday = compute_signal_deadlines(market="crypto", strategy_type="intraday", created_at=NOW, strategy_cfg=_cfg("intraday"))
    _, breakout = compute_signal_deadlines(market="crypto", strategy_type="breakout", created_at=NOW, strategy_cfg=_cfg("breakout"))
    _, scalp = compute_signal_deadlines(market="crypto", strategy_type="scalping", created_at=NOW, strategy_cfg=_cfg("scalping"))
    exp_sw, swing = compute_signal_deadlines(market="crypto", strategy_type="swing", created_at=NOW, strategy_cfg=_cfg("swing"))
    assert intraday == NOW + timedelta(days=3)
    assert breakout == NOW + timedelta(days=14)
    assert scalp == NOW + timedelta(hours=4)
    assert swing is None
    assert exp_sw == NOW + timedelta(minutes=int(_cfg("swing")["ttl_minutes_crypto"]))  # TTL unaffected


def test_deadlines_idx():
    _, intraday = compute_signal_deadlines(market="idx", strategy_type="intraday", created_at=NOW, strategy_cfg=_cfg("intraday"))
    _, breakout = compute_signal_deadlines(market="idx", strategy_type="breakout", created_at=NOW, strategy_cfg=_cfg("breakout"))
    _, swing = compute_signal_deadlines(market="idx", strategy_type="swing", created_at=NOW, strategy_cfg=_cfg("swing"))
    exp3 = add_idx_trading_days(NOW, 3, None).replace(hour=16, minute=0, second=0, microsecond=0)
    exp10 = add_idx_trading_days(NOW, 10, None).replace(hour=16, minute=0, second=0, microsecond=0)
    assert intraday == exp3
    assert breakout == exp10
    assert swing is None
    # 10 trading days from Monday = two weeks later (no holidays passed)
    assert breakout.astimezone(WIB).date() == (NOW + timedelta(days=14)).astimezone(WIB).date()


def test_bars_for_strategy():
    assert _bars_for_strategy("intraday", "crypto", "15m", _cfg("intraday"))[1] == 3 * 96
    assert _bars_for_strategy("breakout", "crypto", "1h", _cfg("breakout"))[1] == 14 * 24
    assert _bars_for_strategy("scalping", "crypto", "5m", _cfg("scalping"))[1] == 48
    assert _bars_for_strategy("swing", "crypto", "4h", _cfg("swing"))[1] is None
    assert _bars_for_strategy("swing", "idx", "1d", _cfg("swing"))[1] is None
    assert _bars_for_strategy("breakout", "idx", "1d", _cfg("breakout"))[1] == 10
    # IDX intraday runs on 1h bars: 3 trading days x bars per session day (not 3 bars)
    assert _bars_for_strategy("intraday", "idx", "1h", _cfg("intraday"))[1] == 3 * idx_bars_per_trading_day("1h")
    assert idx_bars_per_trading_day("1h") == 5 and idx_bars_per_trading_day("1d") == 1


def _signal(market: str = "crypto") -> dict:
    return {"market": market, "direction": "LONG", "entry_min": 99.5, "entry_max": 100.0, "stop_loss": 98.0,
            "tp1": 103.0, "tp2": 105.0, "tp3": 108.0, "expires_at": (NOW + timedelta(hours=4)).isoformat()}


@pytest.mark.parametrize("market", ["crypto", "idx"])
def test_forward_test_never_times_out_without_max_hold(market):
    perf = {"outcome": "OPEN", "fill_price": 100.0, "max_hold_until": None, "highest_r_reached": 0.0}
    for days in (1, 30, 365):
        upd = step_forward_test(_signal(market), perf, candle_open=100.2, candle_high=101.0, candle_low=99.5,
                                candle_close=100.5, now=NOW + timedelta(days=days))
        assert upd is None or upd.get("outcome") is None
    # SL still closes it
    sl = step_forward_test(_signal(market), perf, candle_open=99.0, candle_high=99.2, candle_low=97.5,
                           candle_close=97.8, now=NOW + timedelta(days=400))
    assert sl is not None and sl["outcome"] == "SL"


def test_simulator_without_hold_limit_runs_to_exit_or_open():
    flat = [Candle(i, 100.0, 101.0, 99.6, 100.5, 100) for i in range(1, 600)]
    # no limit, no exit before data ends -> OPEN (still running), not TIMEOUT
    out = simulate_signal_outcome(market="crypto", direction="LONG", entry_min=99.5, entry_max=100.0, stop_loss=98.0,
                                  tp1=103.0, tp2=105.0, tp3=108.0, future_candles=flat, ttl_bars=2,
                                  max_hold_bars=None, apply_fees=False)
    assert out.outcome == "OPEN"
    # no limit, TP3 reached after 500 bars -> TP3 (a 48-bar limit would have timed out)
    path = flat[:500] + [Candle(501, 100.5, 104.0, 100.4, 103.8, 100), Candle(502, 103.8, 106.0, 103.5, 105.5, 100),
                         Candle(503, 105.5, 109.0, 105.0, 108.5, 100)]
    no_limit = simulate_signal_outcome(market="crypto", direction="LONG", entry_min=99.5, entry_max=100.0, stop_loss=98.0,
                                       tp1=103.0, tp2=105.0, tp3=108.0, future_candles=path, ttl_bars=2,
                                       max_hold_bars=None, apply_fees=False)
    limited = simulate_signal_outcome(market="crypto", direction="LONG", entry_min=99.5, entry_max=100.0, stop_loss=98.0,
                                      tp1=103.0, tp2=105.0, tp3=108.0, future_candles=path, ttl_bars=2,
                                      max_hold_bars=48, apply_fees=False)
    assert no_limit.outcome == "TP3"
    assert limited.outcome == "TIMEOUT"


def test_simulator_marks_open_when_data_ends_before_limit():
    short = [Candle(i, 100.0, 101.0, 99.6, 100.5, 100) for i in range(1, 10)]
    out = simulate_signal_outcome(market="crypto", direction="LONG", entry_min=99.5, entry_max=100.0, stop_loss=98.0,
                                  tp1=103.0, tp2=105.0, tp3=108.0, future_candles=short, ttl_bars=2,
                                  max_hold_bars=48, apply_fees=False)
    assert out.outcome == "OPEN"
