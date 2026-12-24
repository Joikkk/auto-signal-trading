"""Intraday on the frozen v1.0.0 algorithm (engine/legacy_v10)."""
from __future__ import annotations

import numpy as np

from engine.config_loader import load_strategy_params
from engine.indicators.ta_core import candles_to_df
from engine.providers.base import Candle
from engine.strategies.legacy_intraday import evaluate_legacy_intraday, legacy_params

T0 = 1_735_689_600_000


def _walk(n, step, seed, drift):
    rng = np.random.default_rng(seed)
    p, out = 100.0, []
    for i in range(n):
        o = p
        c = o * np.exp(rng.normal(drift, 0.003))
        v = float(rng.lognormal(0, 0.6))
        out.append(Candle(T0 + i * step, o, max(o, c) * 1.002, min(o, c) * 0.998, c, v))
        p = c
    return out


def test_frozen_params_are_v1_0_0():
    lp = legacy_params()
    assert lp["strategy_version"] == "v1.0.0"
    assert lp["general"]["min_board_score"] == 65
    assert lp["strategies"]["intraday"]["min_volume_ratio"] == 1.3
    p = load_strategy_params()
    assert p["legacy_intraday"]["enabled"] is False
    assert p["strategies"]["intraday"]["max_hold_days_crypto"] == 3  # current timeout untouched


def test_legacy_intraday_produces_current_format_drafts():
    found = []
    for seed in range(80):
        for drift in (0.001, -0.001):
            e = _walk(200, 900_000, seed, drift)
            ds = evaluate_legacy_intraday(
                symbol="XUSDT", exec_df=candles_to_df(e), confirm_df=candles_to_df(_walk(160, 3_600_000, seed, drift)),
                bias_df=candles_to_df(_walk(120, 14_400_000, seed, drift)), tick_size=None,
                fear_greed=50, price_change_24h_pct=1.0, version="v1.0.0-intraday",
            )
            found += ds
    assert found, "no v1.0 intraday draft on synthetic data"
    for d in found:
        assert d.strategy_version == "v1.0.0-intraday" and d.strategy_type == "intraday" and d.timeframe == "15m"
        assert d.rule_breakdown["notify_all_tiers"] is True
        assert max(d.tech_score, d.context_score, d.confidence_score) >= 65   # v1.0 board gate
        assert (d.plan.stop_loss < d.plan.entry_min) if d.direction == "LONG" else (d.plan.stop_loss > d.plan.entry_max)


def test_only_top_n_liquid_pairs_are_scanned(monkeypatch, tmp_path):
    import asyncio

    from engine.providers.base import AssetCandidate
    from engine.runners import main as m
    from engine.storage.local_ohlcv_cache import LocalDataCache

    params = load_strategy_params()
    assert params["legacy_intraday"]["top_n_liquid"] == 250
    params["ob_radar"]["disable_all_signal_calls"] = False
    params["legacy_intraday"]["enabled"] = True
    params["legacy_intraday"]["top_n_liquid"] = 3
    params["trend_live"]["enabled"] = False
    params["shadow_versions"]["enabled"] = False
    n = 6
    cands = [
        AssetCandidate(market="crypto", instrument_type="perp", symbol=f"C{i}USDT", base_code=f"C{i}",
                       display_name=f"C{i}", avg_daily_value=float(10 ** (9 - i)), last_price=1.0,
                       price_change_24h_pct=0.0, tick_size=0.0001)
        for i in range(n)
    ]

    class Prov:
        def __init__(self, *a, **k):
            pass

        async def fetch_universe(self):
            return list(reversed(cands))  # unsorted on purpose

        async def fetch_ohlcv(self, sym, tf, limit=120):
            step = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000, "1w": 604_800_000}[tf]
            return _walk(limit, step, 1, 0.0)

    class Sent:
        async def fetch_fear_greed(self):
            return 50

        async def fetch_all_premium_index(self):
            return {}

        async def fetch_funding_history_7d(self, s):
            return []

        async def fetch_symbol_sentiment(self, *a, **k):
            raise RuntimeError

    class Repo:
        enabled = True

        def upsert_assets(self, c):
            pass

        def fetch_assets_map(self, mk):
            return {c.symbol: {"id": c.symbol} for c in cands}

        def count_recent_signals_by_direction(self, *a, **k):
            return {}

    seen = []

    def spy(**k):
        seen.append(k["symbol"])
        return []

    monkeypatch.setattr(m, "BinanceFuturesProvider", Prov)
    monkeypatch.setattr(m, "CryptoSentimentProvider", Sent)
    monkeypatch.setattr(m, "evaluate_legacy_intraday", spy)
    monkeypatch.setattr(m, "evaluate_strategy_v11", lambda **k: [])
    asyncio.run(m.run_crypto_cycle(params, LocalDataCache(tmp_path / "c.db"), Repo()))
    assert sorted(seen) == ["C0USDT", "C1USDT", "C2USDT"]  # the 3 highest 24h volumes only
