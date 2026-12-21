"""Evidence filters (default off), sr_touches bonus flag, walk-forward filter study."""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.config_loader import load_strategy_params
from engine.research.filter_study import run_filter_study
from engine.strategies.evidence_filters import evidence_filter_reject
from engine.strategies.scorer_v11 import score_zone_quality_v11


def _p(**cfg):
    params = load_strategy_params()
    return {**params, "evidence_filters": {**params["evidence_filters"], **cfg}}


def test_filters_off_by_default():
    params = load_strategy_params()
    assert params["evidence_filters"]["enabled"] is False
    assert evidence_filter_reject(market="crypto", fees_r=0.9, headroom_r=0.1, adx_setup=5, sr_touches=9, params=params) is None


def test_each_filter_when_enabled():
    kw = dict(market="crypto", fees_r=0.05, headroom_r=2.0, adx_setup=30, sr_touches=1)
    assert evidence_filter_reject(**kw, params=_p(enabled=True)) is None  # enabled but all null
    assert evidence_filter_reject(**{**kw, "fees_r": 0.3}, params=_p(enabled=True, crypto_max_fees_r=0.15))
    assert evidence_filter_reject(**{**kw, "headroom_r": 0.5}, params=_p(enabled=True, min_headroom_r=1.0))
    assert evidence_filter_reject(**{**kw, "headroom_r": None}, params=_p(enabled=True, min_headroom_r=1.0)) is None
    assert evidence_filter_reject(**{**kw, "adx_setup": 12}, params=_p(enabled=True, min_adx_setup=20))
    assert evidence_filter_reject(**{**kw, "sr_touches": 4}, params=_p(enabled=True, max_sr_touches=2))
    # crypto fee cap does not apply to IDX
    assert evidence_filter_reject(**{**kw, "market": "idx", "fees_r": 0.3}, params=_p(enabled=True, crypto_max_fees_r=0.15)) is None


def test_sr_touches_bonus_flag():
    base = dict(is_breakout=False, confluence_count=2, has_fresh_ob=False, zone_width_atr=0.4, sr_touches=3, fib_depth=None)
    with_bonus, _ = score_zone_quality_v11(**base, sr_touches_bonus=True)
    without, pts = score_zone_quality_v11(**base, sr_touches_bonus=False)
    assert with_bonus - without == 15.0 and pts["sr_touches"] == 0.0
    assert load_strategy_params()["scoring"]["zone_sr_touches_bonus"] is False


def _dataset(n=900, seed=7):
    rng = np.random.default_rng(seed)
    ts = 1_700_000_000_000 + np.sort(rng.integers(0, int(2.5 * 365 * 86_400_000), n))
    fees = rng.uniform(0.02, 0.4, n)
    noise_feat = rng.uniform(0, 50, n)
    r = rng.normal(0.3, 1.0, n) - 3.0 * fees  # high fees_r -> worse R (planted signal)
    return pd.DataFrame({
        "market": "crypto", "candle_ts_ms": ts, "fees_r": fees, "adx_setup": noise_feat,
        "headroom_r": rng.uniform(0.5, 4, n), "sr_touches": rng.integers(0, 5, n),
        "realized_r": r, "label_tp1_first": (r > 0).astype(int), "filled": 1, "outcome": "SL",
    })


def test_filter_study_finds_planted_fee_filter_and_skips_noise():
    res = run_filter_study(_dataset(), market="crypto", min_keep=0.3, min_n=30)
    by = {r["feature"]: r for r in res["results"]}
    assert by["fees_r"]["recommended"] is True
    assert by["fees_r"]["oos_exp_filtered"] > by["fees_r"]["oos_exp_base"]
    assert any("crypto_max_fees_r" in line for line in res["yaml_suggestion"])
    for noise in ("headroom_r", "adx_setup", "sr_touches"):
        assert by[noise]["recommended"] is False, noise
