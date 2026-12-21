"""Watch Zone / limit entries: MISSED only when TP1 is reached before fill."""
from __future__ import annotations

from engine.config_loader import load_strategy_params
from engine.evaluation.simulator import simulate_signal_outcome
from engine.evaluation.validity import effective_missed_ratio, entry_style_of
from engine.providers.base import Candle


def test_effective_missed_ratio_by_style():
    params = load_strategy_params()
    assert effective_missed_ratio("limit_watch", params) == 1.0
    assert effective_missed_ratio("zone_limit", params) == 1.0
    assert effective_missed_ratio("market_confirm", params) == float(params["general"]["missed_progress_ratio"])
    assert effective_missed_ratio(None, params) == float(params["general"]["missed_progress_ratio"])
    off = {**params, "entry": {**params["entry"], "watch_zone_missed_at_tp1": False}}
    assert effective_missed_ratio("limit_watch", off) == float(params["general"]["missed_progress_ratio"])


def test_entry_style_of_reads_plan():
    assert entry_style_of({"plan": {"entry_style": "limit_watch"}}) == "limit_watch"
    assert entry_style_of({}) is None
    assert entry_style_of(None) is None


def _c(i: int, o: float, h: float, l: float, c: float) -> Candle:
    return Candle(ts_ms=1_700_000_000_000 + i * 900_000, open=o, high=h, low=l, close=c, volume=1000.0)


def test_limit_watch_published_above_old_missed_level_can_still_fill():
    # LONG limit at zone high 100, SL 98 (R=2), TP1 103. Old MISSED level = 100 + 0.45*3 = 101.35.
    # Price starts at 102 (above old MISSED level), dips into 100 on bar 3, then reaches TP1.
    params = load_strategy_params()
    candles = [
        _c(0, 102.0, 102.3, 101.6, 101.8),
        _c(1, 101.8, 101.9, 100.9, 101.0),
        _c(2, 101.0, 101.1, 99.8, 100.2),
        _c(3, 100.2, 103.4, 100.1, 103.2),
    ] + [_c(4 + k, 103.2, 103.3, 103.0, 103.1) for k in range(20)]
    kw = dict(market="crypto", direction="LONG", entry_min=99.5, entry_max=100.0, stop_loss=98.0,
              tp1=103.0, tp2=105.0, tp3=108.0, future_candles=candles, ttl_bars=8, max_hold_bars=40,
              fees_cfg=params.get("fees"), apply_fees=True)
    old = simulate_signal_outcome(**kw, missed_ratio=0.45)
    new = simulate_signal_outcome(**kw, missed_ratio=effective_missed_ratio("limit_watch", params))
    assert old.outcome == "NO_FILL"
    assert new.outcome != "NO_FILL"
    assert new.tp1_hit


def test_limit_watch_missed_when_tp1_reached_before_fill():
    params = load_strategy_params()
    candles = [_c(0, 102.0, 103.5, 101.5, 103.2)] + [_c(1 + k, 103.2, 103.6, 103.0, 103.3) for k in range(10)]
    out = simulate_signal_outcome(market="crypto", direction="LONG", entry_min=99.5, entry_max=100.0,
                                  stop_loss=98.0, tp1=103.0, tp2=105.0, tp3=108.0, future_candles=candles,
                                  ttl_bars=8, max_hold_bars=40, missed_ratio=effective_missed_ratio("limit_watch", params),
                                  fees_cfg=params.get("fees"), apply_fees=True)
    assert out.outcome == "NO_FILL"
