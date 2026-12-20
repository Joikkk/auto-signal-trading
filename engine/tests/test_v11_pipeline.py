"""Unit tests for v1.1 Tahap B §6.6 scorer, pipeline_v11, T4 dedupe, and I2 IDX LONG-only."""
from __future__ import annotations

import pandas as pd

from engine.config_loader import load_strategy_params
from engine.strategies.pipeline_v11 import evaluate_strategy_v11
from engine.strategies.scorer_v11 import (
    compute_technical_score_v11,
    score_momentum_v11,
    score_participation_v11,
    score_room_risk_v11,
    score_trend_mtf_v11,
    score_trigger_v11,
    score_zone_quality_v11,
)


def test_sc1_six_component_rubric_and_weights():
    params = load_strategy_params()
    s1, _ = score_trend_mtf_v11(
        direction="LONG", bias_trend="UP", setup_struct_trend="UP",
        has_aligned_event=True, exec_close=105.0, exec_ema20=100.0, exec_micro_choch=True,
    )
    assert s1 == 100.0

    s2, _ = score_zone_quality_v11(
        is_breakout=False, confluence_count=3, has_fresh_ob=True,
        zone_width_atr=0.4, sr_touches=3, fib_depth=0.55,
    )
    assert s2 == 100.0

    s3, _ = score_trigger_v11(trigger_type="engulfing", body_atr=0.8, close_location=0.85, vol_ratio=1.6)
    assert s3 == 100.0

    s4, _ = score_momentum_v11(direction="LONG", rsi_tail=[38.0, 42.0, 46.0, 50.0], macd_hist_now=0.5, macd_hist_prev=0.2, adx_setup=24.0)
    assert s4 == 100.0

    # Headroom unknown capped at +10
    s5_unk, p5_unk = score_room_risk_v11(rr_tp2=3.0, headroom_r=None, headroom_known=False, sl_atr_mult=2.0, fees_r=0.10)
    assert p5_unk["headroom"] == 10.0
    assert s5_unk == 80.0

    s6, _ = score_participation_v11(direction="LONG", bos_vol_ratio=2.2, obv_slope_exec=10.0, healthy_pullback_vol=True)
    assert s6 == 100.0

    total, weights = compute_technical_score_v11(
        {"trend_mtf": s1, "zone_quality": s2, "trigger": s3, "momentum": s4, "room_risk": s5_unk, "participation": s6},
        params,
    )
    assert abs(sum(weights.values()) - 1.0) < 1e-6
    assert 95.0 <= total <= 100.0


def test_i2_idx_never_produces_short_in_v11():
    params = load_strategy_params()
    # Strong downtrend synthetic dataframe
    n = 60
    closes = [1000.0 - i * 5.0 for i in range(n)]
    df = pd.DataFrame(
        {
            "ts_ms": [1_700_000_000_000 + i * 86400_000 for i in range(n)],
            "open": [c + 2.0 for c in closes],
            "high": [c + 5.0 for c in closes],
            "low": [c - 5.0 for c in closes],
            "close": closes,
            "volume": [2_000_000.0] * n,
        }
    )
    for strat in ("breakout", "swing"):
        drafts = evaluate_strategy_v11(
            market="idx",
            symbol="BBCA.JK",
            strategy_type=strat,
            exec_df=df,
            confirm_df=df,
            bias_df=df,
            params=params,
        )
        assert all(d.direction == "LONG" for d in drafts), "IDX must NEVER emit SHORT signals"
