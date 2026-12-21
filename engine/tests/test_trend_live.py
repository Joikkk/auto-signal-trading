"""Live trend-following (trend-0.1): signal rules, trailing forward test parity with research, publishing caps."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import numpy as np
import pytest

from engine.config_loader import load_strategy_params
from engine.evaluation.trend_forward import step_trend_forward_test
from engine.indicators.ta_core import add_core_indicators, candles_to_df
from engine.providers.base import Candle
from engine.research.trend_follow import simulate_trailing
from engine.strategies.trend_live import donchian_break, evaluate_trend_signal

DAY = 86_400_000
FIVE = 300_000
T0 = 1_735_689_600_000  # 2025-01-01 00:00 UTC (day aligned)


def _daily(closes: list[float], start: int = T0) -> list[Candle]:
    out = []
    prev = closes[0]
    for i, c in enumerate(closes):
        o = prev
        out.append(Candle(start + i * DAY, o, max(o, c) * 1.01, min(o, c) * 0.99, c, 1000.0))
        prev = c
    return out


def test_donchian_break_on_last_closed_bar():
    closes = [100 + (i % 5) for i in range(40)] + [120]
    df = add_core_indicators(candles_to_df(_daily(closes)))
    d, hi, lo = donchian_break(df, 20)
    assert d == "LONG" and hi < 120
    d2, _, _ = donchian_break(df.iloc[:-1], 20)
    assert d2 is None


def test_trend_1d_signal_plan():
    params = load_strategy_params()
    closes = [100 + (i % 5) for i in range(240)] + [120]
    draft = evaluate_trend_signal(
        symbol="TESTUSDT", strategy_type="trend_1d", exec_df=candles_to_df(_daily(closes)), bias_df=None, params=params
    )
    assert draft is not None and draft.direction == "LONG"
    tr = draft.rule_breakdown["trend"]
    assert draft.plan.stop_loss == pytest.approx(120 - 2.0 * tr["atr"], rel=1e-6)
    assert draft.plan.tp1 > draft.plan.entry_max and draft.strategy_version == params["trend_live"]["version"]
    assert draft.timeframe == "1d" and draft.confidence_score == params["trend_live"]["display_score"]


def test_trend_4h_filter_requires_bias_alignment():
    params = load_strategy_params()
    closes = [100 + (i % 7) for i in range(239)] + [80]  # SHORT break
    exec_c = [Candle(T0 + i * 14_400_000, c.open, c.high, c.low, c.close, 1.0) for i, c in enumerate(_daily(closes))]
    wave = [6 * np.sin(i / 3.0) for i in range(200)]  # swings so HH/HL or LH/LL pivots exist
    up_bias = candles_to_df(_daily([50 + i * 0.5 + w for i, w in enumerate(wave)]))
    down_bias = candles_to_df(_daily([200 - i * 0.5 + w for i, w in enumerate(wave)]))
    kw = dict(symbol="X", strategy_type="trend_4h", exec_df=candles_to_df(exec_c), params=params)
    assert evaluate_trend_signal(bias_df=up_bias, **kw) is None          # SHORT against an up-trend
    d = evaluate_trend_signal(bias_df=down_bias, **kw)
    assert d is not None and d.direction == "SHORT"
    assert evaluate_trend_signal(bias_df=None, **kw) is None              # filter needs the bias TF


def _walk5m(days: int, seed: int) -> list[Candle]:
    rng = np.random.default_rng(seed)
    p, out = 100.0, []
    for i in range(days * 288):
        o = p
        c = o * np.exp(rng.normal(0.00005, 0.003))
        out.append(Candle(T0 + i * FIVE, o, max(o, c) * (1 + abs(rng.normal(0, 0.0008))),
                          min(o, c) * (1 - abs(rng.normal(0, 0.0008))), c, 1.0))
        p = c
    return out


def _agg_daily(c5: list[Candle]) -> list[Candle]:
    out = []
    for k in range(0, len(c5), 288):
        g = c5[k:k + 288]
        out.append(Candle(g[0].ts_ms, g[0].open, max(x.high for x in g), min(x.low for x in g), g[-1].close, 1.0))
    return out


@pytest.mark.parametrize("seed,direction", [(1, "LONG"), (2, "SHORT"), (3, "LONG"), (4, "SHORT")])
def test_live_trailing_matches_research_exit_day(seed, direction):
    c5 = _walk5m(120, seed)
    daily = _agg_daily(c5)
    entry_day = 0
    entry = daily[entry_day].open
    atr = 1.5
    stop = entry - 2 * atr if direction == "LONG" else entry + 2 * atr
    res = simulate_trailing(direction=direction, entry=entry, stop=stop, future=daily, ttl_bars=1, max_hold_bars=None,
                            atr=atr, trail_atr_mult=3.0, activate_r=0.0, fees_cfg=None, market_fill=True)
    sig = {"direction": direction, "stop_loss": stop, "market": "crypto", "timeframe": "1d",
           "rule_breakdown": {"trend": {"atr": atr, "trail_atr_mult": 3.0, "trail_tf": "1d"}}}
    perf = {"outcome": "PENDING"}
    exit_ms = None
    for c in c5:
        close_ms = c.ts_ms + FIVE
        upd = step_trend_forward_test(sig, perf, candle_open=c.open, candle_high=c.high, candle_low=c.low,
                                      candle_close=c.close, candle_close_ms=close_ms,
                                      now=datetime.fromtimestamp(close_ms / 1000, tz=timezone.utc), fees_cfg=None)
        if upd:
            perf = {**perf, **upd}
        if perf["outcome"] not in {"PENDING", "OPEN"}:
            exit_ms = c.ts_ms
            break
    if res.outcome == "OPEN":
        assert exit_ms is None
        return
    assert perf["outcome"] == res.outcome
    assert (exit_ms - T0) // DAY == res.exit_idx                      # same exit day as the research backtest
    assert perf["realized_r"] == pytest.approx(res.realized_r, abs=0.25)  # 5m gaps may differ slightly


def test_trend_signal_dispatch_in_candle_feed():
    from engine.evaluation.candle_feed import evaluate_perf_on_candles

    sig = {"id": "s", "market": "crypto", "strategy_type": "trend_1d", "direction": "LONG", "stop_loss": 90.0,
           "timeframe": "1d", "entry_min": 100.0, "entry_max": 100.0, "tp1": 110.0, "tp2": 120.0, "tp3": 130.0,
           "created_at": datetime.fromtimestamp(T0 / 1000, tz=timezone.utc).isoformat(),
           "expires_at": datetime.fromtimestamp((T0 + DAY) / 1000, tz=timezone.utc).isoformat(),
           "rule_breakdown": {"trend": {"atr": 5.0, "trail_atr_mult": 3.0, "trail_tf": "1d"}}}
    c = [Candle(T0, 100, 101, 99, 100.5, 1), Candle(T0 + FIVE, 100.5, 102, 89, 95, 1)]
    upd, events = evaluate_perf_on_candles(sig, {"outcome": "PENDING"}, c, timeframe="5m", fees_cfg=None)
    assert upd["outcome"] == "SL" and upd["fill_price"] == 100 and events and events[0][0] == "SL"


class _FakeRepo:
    def __init__(self, open_keys, recent):
        self._open = open_keys
        self._recent = recent
        self.published = []

    def fetch_open_signal_performances(self):
        return [{"signals": {"asset_id": a, "strategy_type": s}} for a, s in self._open]

    def count_recent_signals_for_strategy(self, market, strategy_type, hours=24):
        return dict(self._recent)


def test_publish_trend_cap_and_open_position(monkeypatch):
    from engine.runners import main as m

    params = load_strategy_params()
    params["trend_live"]["max_new_per_day_per_direction"] = 2
    calls = []

    async def fake_publish(*, repo, asset_id, drafts, params, **kw):
        calls.append((asset_id, drafts[0].symbol))
        return 1

    monkeypatch.setattr(m, "_publish_drafts", fake_publish)

    class D:
        def __init__(self, sym):
            self.symbol, self.strategy_type, self.direction = sym, "trend_1d", "LONG"

    pairs = [("a1", D("A"), 10.0), ("a2", D("B"), 50.0), ("a3", D("C"), 30.0), ("a4", D("D"), 40.0)]
    repo = _FakeRepo(open_keys={("a2", "trend_1d")}, recent={"LONG": 1})
    n = asyncio.run(m._publish_trend_drafts(repo=repo, params=params, trend_pairs=pairs))
    # B has an open position; cap 2 with 1 already today -> only the most liquid remaining (D) is published
    assert n == 1 and calls == [("a4", "D")]


def test_illiquid_trend_samples_skip_the_daily_cap(monkeypatch):
    from engine.runners import main as m

    params = load_strategy_params()
    assert params["trend_live"]["only_liquid"] is False
    params["trend_live"]["max_new_per_day_per_direction"] = 0
    calls = []

    async def fake_publish(*, repo, asset_id, drafts, params, **kw):
        calls.append(asset_id)
        return 1

    monkeypatch.setattr(m, "_publish_drafts", fake_publish)

    class D:
        def __init__(self, sym, tier):
            self.symbol, self.strategy_type, self.direction, self.tier = sym, "trend_4h", "SHORT", tier

    pairs = [("liq", D("L", "signal"), 99.0), ("ill", D("I", "watchlist"), 1.0)]
    n = asyncio.run(m._publish_trend_drafts(repo=_FakeRepo(set(), {}), params=params, trend_pairs=pairs))
    assert n == 1 and calls == ["ill"]   # liquid one hits the (zero) cap, illiquid sample still recorded


def test_no_daily_cap_by_default(monkeypatch):
    from engine.runners import main as m

    params = load_strategy_params()
    assert params["trend_live"]["max_new_per_day_per_direction"] is None
    calls = []

    async def fake_publish(*, repo, asset_id, drafts, params, **kw):
        calls.append(asset_id)
        return 1

    monkeypatch.setattr(m, "_publish_drafts", fake_publish)

    class D:
        def __init__(self, i):
            self.symbol, self.strategy_type, self.direction, self.tier = f"S{i}", "trend_1d", "LONG", "signal"

    pairs = [(f"a{i}", D(i), float(i)) for i in range(20)]
    n = asyncio.run(m._publish_trend_drafts(repo=_FakeRepo(set(), {"LONG": 99}), params=params, trend_pairs=pairs))
    assert n == 20


def test_trend_watchlist_still_notifies():
    from engine.notifications import dispatcher as dsp

    class R:
        def __init__(self):
            self.prefs_called = False

        def fetch_all_user_preferences(self):
            self.prefs_called = True
            return []

    class Draft:
        tier, strategy_type = "watchlist", "trend_4h"

    r = R()
    asyncio.run(dsp.dispatch_new_signal_notifications(repo=r, asset_id="a", signal_id="s", draft=Draft(), cooldown_minutes=60))
    assert r.prefs_called  # did not return early for the illiquid trend sample
    r2 = R()
    Draft.strategy_type = "intraday"
    asyncio.run(dsp.dispatch_new_signal_notifications(repo=r2, asset_id="a", signal_id="s", draft=Draft(), cooldown_minutes=60))
    assert not r2.prefs_called  # v1.1 watchlist unchanged
