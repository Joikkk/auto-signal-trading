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
    assert p["legacy_intraday"]["enabled"] is True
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
