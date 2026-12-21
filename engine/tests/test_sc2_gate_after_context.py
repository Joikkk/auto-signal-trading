"""SC2: the live runner must apply the 65 gate on the combined score AFTER context."""
from __future__ import annotations

import dataclasses

from engine.config_loader import load_strategy_params
from engine.strategies.multi_strategy import apply_context, passes_board_gate
from engine.strategies.multi_strategy import SignalDraft


def _draft(tech: float) -> SignalDraft:
    fields = {f.name: None for f in dataclasses.fields(SignalDraft)}
    fields.update(
        market="crypto", symbol="TESTUSDT", strategy_type="intraday", direction="LONG", timeframe="15m",
        strategy_version="test", is_delayed_beta=False, confidence_score=tech, tech_score=tech,
        context_score=50.0, candle_ts_ms=0, rule_breakdown={}, chart_overlays={}, context_available=False,
    )
    fields["tier"] = "signal"
    return SignalDraft(**fields)


def test_weak_context_drops_combined_below_board_gate():
    params = load_strategy_params()
    weak_ctx = {"funding_rate": 0.0012, "oi_change_24h_pct": -15.0, "price_change_24h_pct": 6.0,
                "long_short_ratio": 3.2, "fear_greed_index": 88}
    d = apply_context(_draft(66.0), weak_ctx, params)
    assert d.context_available
    assert d.confidence_score < 65.0
    assert not passes_board_gate(d, params)


def test_no_context_falls_back_to_tech():
    params = load_strategy_params()
    d = apply_context(_draft(66.0), {}, params)
    assert not d.context_available
    assert passes_board_gate(d, params)
