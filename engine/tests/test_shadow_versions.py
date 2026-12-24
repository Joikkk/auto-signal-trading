"""Shadow versions (dev.1 / dev.2 rules re-run inside the live engine)."""
from __future__ import annotations

from datetime import datetime, timezone

from engine.config_loader import load_strategy_params
from engine.evaluation.validity import compute_signal_deadlines, effective_missed_ratio
from engine.strategies.shadow_versions import (
    board_gate_of,
    is_shadow_signal,
    is_shadow_version,
    params_for_version,
    shadow_version_labels,
    variant_params,
)


def test_labels_exclude_main_version():
    p = load_strategy_params()
    labels = shadow_version_labels(p)
    assert labels == ["v1.1.0-dev.1", "v1.1.0-dev.2"]
    assert p["strategy_version"] not in labels
    assert is_shadow_version(p, "v1.1.0-dev.1") and not is_shadow_version(p, p["strategy_version"])


def test_variant_rules_match_the_old_versions():
    p = load_strategy_params()
    d1, d2 = variant_params(p, "v1.1.0-dev.1"), variant_params(p, "v1.1.0-dev.2")
    assert d1["strategy_version"] == "v1.1.0-dev.1" and d2["strategy_version"] == "v1.1.0-dev.2"
    # main params untouched
    assert p["strategy_version"] == "v2.0.0-ob-radar" and p["strategies"]["swing"]["disable_timeout"] is True
    # dev.1: sr_touches bonus on, old Watch Zone rule, gate before context
    assert d1["scoring"]["zone_sr_touches_bonus"] is True and d2["scoring"]["zone_sr_touches_bonus"] is False
    assert effective_missed_ratio("limit_watch", d1) == p["general"]["missed_progress_ratio"]
    assert effective_missed_ratio("limit_watch", d2) == 1.0
    assert board_gate_of(p, "v1.1.0-dev.1") == "before_context" and board_gate_of(p, "v1.1.0-dev.2") == "after_context"
    # dev.1/dev.2 timeouts: intraday 24h, breakout 5 days, swing 20 days
    now = datetime(2026, 12, 21, tzinfo=timezone.utc)
    for v in (d1, d2):
        _, hold = compute_signal_deadlines(market="crypto", strategy_type="intraday", created_at=now, strategy_cfg=v["strategies"]["intraday"])
        assert (hold - now).total_seconds() == 24 * 3600
        _, hold = compute_signal_deadlines(market="crypto", strategy_type="breakout", created_at=now, strategy_cfg=v["strategies"]["breakout"])
        assert (hold - now).days == 5
        _, hold = compute_signal_deadlines(market="crypto", strategy_type="swing", created_at=now, strategy_cfg=v["strategies"]["swing"])
        assert (hold - now).days == 20
    _, hold = compute_signal_deadlines(market="crypto", strategy_type="swing", created_at=now, strategy_cfg=p["strategies"]["swing"])
    assert hold is None


def test_params_for_stored_signal_version():
    p = load_strategy_params()
    assert params_for_version(p, "v1.1.0-dev.1")["strategy_version"] == "v1.1.0-dev.1"
    assert params_for_version(p, "v1.1.0-dev.3") is p
    assert params_for_version(p, "trend-0.1") is p
    assert is_shadow_signal({"rule_breakdown": {"shadow": True}}) and not is_shadow_signal({"rule_breakdown": {}})


def test_disabled_means_no_shadows():
    p = load_strategy_params()
    p["shadow_versions"]["enabled"] = False
    assert shadow_version_labels(p) == []
