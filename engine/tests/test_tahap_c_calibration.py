"""Unit tests for Tahap C (E1 dataset builder, E2 Feature IC, E3 ICIR weights, E4 PAVA calibration, E5 holdout)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from engine.config_loader import load_strategy_params
from engine.research.ablation_v11 import generate_synthetic_candles
from engine.research.build_dataset import DATASET_COLUMNS, build_dataset_rows_for_symbol
from engine.research.calibrate_v12 import (
    SC1_COMPONENT_COLS,
    assign_time_folds,
    build_merged_score_buckets,
    compute_icir_weights,
    evaluate_e4_calibration,
    evaluate_feature_ic,
    fit_isotonic_pava,
    predict_isotonic_pava,
    run_calibration_pipeline,
    spearman_ic,
)


def _make_synthetic_dataset(n_rows: int = 400, seed: int = 42, market: str = "crypto") -> pd.DataFrame:
    """Create a realistic synthetic labeled dataset with known positive signal in zone_quality & trend_mtf."""
    rng = np.random.default_rng(seed)
    base_ts = 1_700_000_000_000  # ~Nov 2023
    # Span ~3 years so calendar 6m folds (crypto) or 12m folds (idx) trigger naturally
    step_ms = int((3.0 * 365 * 86_400_000) / max(n_rows, 1))
    ts = base_ts + np.arange(n_rows, dtype=np.int64) * step_ms

    # Latent quality driver in [0, 1]
    quality = rng.uniform(0.0, 1.0, size=n_rows)
    sc_zone = np.clip(45.0 + 50.0 * quality + rng.normal(0, 4.0, n_rows), 0.0, 100.0)
    sc_trend = np.clip(50.0 + 45.0 * quality + rng.normal(0, 6.0, n_rows), 0.0, 100.0)
    sc_trig = np.clip(60.0 + 20.0 * quality + rng.normal(0, 10.0, n_rows), 0.0, 100.0)
    sc_mom = np.clip(rng.uniform(30.0, 90.0, n_rows), 0.0, 100.0)  # pure noise
    sc_room = np.clip(55.0 + 25.0 * quality + rng.normal(0, 8.0, n_rows), 0.0, 100.0)
    sc_part = np.clip(rng.uniform(20.0, 80.0, n_rows), 0.0, 100.0)  # pure noise

    tech_score = np.clip(
        0.20 * sc_trend
        + 0.30 * sc_zone
        + 0.15 * sc_trig
        + 0.10 * sc_mom
        + 0.15 * sc_room
        + 0.10 * sc_part,
        0.0,
        100.0,
    )

    # Monotonic probability of TP1-first from ~15% at low quality to ~78% at high quality
    p_tp1 = np.clip(0.15 + 0.63 * quality, 0.05, 0.95)
    label_tp1 = (rng.uniform(0.0, 1.0, size=n_rows) < p_tp1).astype(int)
    realized_r = np.where(label_tp1 == 1, 1.45 + rng.normal(0, 0.15, n_rows), -1.05 + rng.normal(0, 0.05, n_rows))
    outcome = np.where(label_tp1 == 1, "HIT_TP1", "HIT_SL")

    return pd.DataFrame(
        {
            "market": market,
            "symbol": "BTCUSDT" if market == "crypto" else "BBCA.JK",
            "strategy_type": "intraday" if market == "crypto" else "swing",
            "direction": "LONG",
            "candle_ts_ms": ts,
            "candle_iso": "2024-01-01T00:00:00+00:00",
            "tech_score": np.round(tech_score, 2),
            "confidence_score": np.round(tech_score, 2),
            "sc_trend_mtf": np.round(sc_trend, 2),
            "sc_zone_quality": np.round(sc_zone, 2),
            "sc_trigger": np.round(sc_trig, 2),
            "sc_momentum": np.round(sc_mom, 2),
            "sc_room_risk": np.round(sc_room, 2),
            "sc_participation": np.round(sc_part, 2),
            "confluence_count": np.where(quality > 0.5, 3, 2),
            "has_fresh_ob": (quality > 0.4).astype(int),
            "zone_width_atr": np.round(0.3 + 0.5 * (1.0 - quality), 3),
            "sr_touches": np.where(quality > 0.6, 3, 2),
            "body_atr": np.round(0.6 + 0.3 * quality, 3),
            "close_location": np.round(0.65 + 0.3 * quality, 3),
            "vol_ratio": np.round(1.1 + 0.8 * quality, 3),
            "retrace_depth": 0.55,
            "rsi_exec": 52.0,
            "adx_setup": 26.0,
            "rr_tp2": 2.6,
            "headroom_r": 2.4,
            "sl_atr_mult": 1.6,
            "fees_r": 0.08,
            "bos_vol_ratio": 1.8,
            "obv_slope_exec": 1.0,
            "healthy_pb_vol": 1,
            "entry_style": "close_band",
            "regime_status": "NEUTRAL",
            "funding_rate": np.nan,
            "fear_greed_index": np.nan,
            "context_available": False,
            "outcome": outcome,
            "label_tp1_first": label_tp1,
            "realized_r": np.round(realized_r, 4),
            "mfe_r": np.where(label_tp1 == 1, 1.8, 0.3),
            "mae_r": np.where(label_tp1 == 1, -0.2, -1.0),
            "bars_held": 8,
        }
    )


def test_e1_build_dataset_idx_enforces_long_only_and_no_current_fundamental() -> None:
    params = load_strategy_params()
    candles = generate_synthetic_candles(260, 86_400_000, seed=7)
    rows = build_dataset_rows_for_symbol(
        market="idx",
        symbol="BBCA.JK",
        strategy_type="swing",
        exec_candles=candles,
        confirm_candles=candles,
        bias_candles=candles,
        params=params,
        regime_candles=candles,
    )
    # Even if few/zero rows pass on synthetic, any emitted row must respect IDX invariants
    for r in rows:
        assert set(r.keys()) == set(DATASET_COLUMNS)
        assert r["market"] == "idx"
        assert r["direction"] == "LONG"
        assert r["context_available"] is False


def test_e2_and_e3_spearman_ic_and_icir_weights() -> None:
    df = _make_synthetic_dataset(n_rows=420, seed=11, market="crypto")
    folded, val_folds, _holdout, split_mode = assign_time_folds(df, market="crypto")
    assert split_mode == "calendar_6m"
    assert len(val_folds) >= 3

    val_df = folded[folded["fold_id"].isin(val_folds)]
    ic_results = evaluate_feature_ic(val_df, val_folds)
    by_feat = {r.feature: r for r in ic_results}

    assert by_feat["sc_zone_quality"].passed is True
    assert by_feat["sc_zone_quality"].mean_ic > 0.20
    assert by_feat["sc_trend_mtf"].passed is True
    assert by_feat["sc_momentum"].passed is False

    weights, used_fallback = compute_icir_weights(ic_results)
    assert used_fallback is False
    assert set(weights.keys()) == set(SC1_COMPONENT_COLS.keys())
    assert abs(sum(weights.values()) - 1.0) < 1e-4
    assert weights["zone_quality"] > weights["momentum"]
    assert weights["momentum"] == 0.0


def test_e4_pava_isotonic_bucket_merge_and_brier() -> None:
    # 1. Verify PAVA enforces non-decreasing probabilities even on noisy step data
    x = np.array([60, 65, 70, 75, 80, 85, 90], dtype=float)
    y = np.array([0.2, 0.5, 0.3, 0.4, 0.7, 0.6, 0.9], dtype=float)
    blocks = fit_isotonic_pava(x, y)
    means = [b.y_mean for b in blocks]
    assert all(means[i] <= means[i + 1] + 1e-12 for i in range(len(means) - 1))
    preds = predict_isotonic_pava(blocks, [60, 75, 90])
    assert preds[0] <= preds[1] <= preds[2]

    # 2. Verify bucket merging when 90+ bucket has n < 30
    df_merge = _make_synthetic_dataset(n_rows=360, seed=19, market="crypto")
    df_merge.loc[df_merge["tech_score"] >= 90.0, "tech_score"] = 84.0
    df_merge.loc[:4, "tech_score"] = 92.0
    buckets = build_merged_score_buckets(df_merge, score_col="tech_score", min_bucket_n=30)
    assert all(b.n >= 30 for b in buckets)
    assert buckets[-1].score_high == 100.0

    # 3. Full E4 report on clean dataset should pass consistency, monotonicity, and Brier < base rate
    df_clean = _make_synthetic_dataset(n_rows=520, seed=23, market="crypto")
    folded, val_folds, _holdout, _ = assign_time_folds(df_clean, market="crypto")
    val_df = folded[folded["fold_id"].isin(val_folds)]
    rep = evaluate_e4_calibration(
        val_df,
        val_folds,
        market="crypto",
        strategy_type="intraday",
        strategy_version="v1.1.0-dev.1",
        score_col="tech_score",
        min_bucket_n=20,
    )
    assert rep.consistency_passed is True
    assert rep.monotonicity_passed is True
    assert rep.brier_passed is True
    assert rep.brier_calibrated < rep.brier_base_rate
    assert rep.all_passed is True
    assert rep.recommended_min_board_score >= 60.0


def test_e5_full_calibration_pipeline_and_trials_log(tmp_path: Path) -> None:
    params = load_strategy_params()
    df = _make_synthetic_dataset(n_rows=520, seed=23, market="crypto")
    trials_csv = tmp_path / "trials.csv"

    res = run_calibration_pipeline(
        df,
        market="crypto",
        strategy_type="intraday",
        strategy_version="v1.1.0-dev.1",
        params=params,
        baseline_tp1_first_rate=30.0,
        min_bucket_n=20,
        log_trials=True,
        trials_path=trials_csv,
        run_holdout=True,
        holdout_lock_dir=tmp_path / "locks",
    )
    assert res["holdout_status"] == "RUN"
    assert res["e4_report"]["all_passed"] is True  # walk-forward still finds the planted signal
    assert len(res["calibration_rows"]) >= 2
    assert res["e5_summary"]["n_filled"] > 0
    assert trials_csv.exists()
    logged = pd.read_csv(trials_csv)
    assert set(logged["run_kind"]) == {"E4_VAL", "E5_HOLDOUT"}


def test_spearman_ic_edge_cases() -> None:
    assert spearman_ic([1, 2, 3], [1, 2, 3]) == 0.0  # < 5 samples
    assert spearman_ic([5, 5, 5, 5, 5], [1, 2, 3, 4, 5]) == 0.0  # constant
    assert abs(spearman_ic([1, 2, 3, 4, 5, 6], [10, 20, 30, 40, 50, 60]) - 1.0) < 1e-9


def test_e1_ohlcv_cache_and_worker_parity(tmp_path: Path) -> None:
    from engine.research.build_dataset import (
        _eval_symbol_worker,
        _resolve_workers,
        load_candles_cache,
        ohlcv_cache_path,
        save_candles_cache,
    )

    candles = generate_synthetic_candles(120, 3_600_000, seed=13)
    cpath = ohlcv_cache_path("idx", "^JKSE", "1d", 5.0, cache_dir=tmp_path)
    assert "^" not in cpath.name
    assert load_candles_cache(cpath) is None

    save_candles_cache(cpath, candles)
    loaded = load_candles_cache(cpath)
    assert loaded == candles

    assert 1 <= _resolve_workers(0) <= 4
    assert _resolve_workers(3) == 3

    params = load_strategy_params()
    direct = build_dataset_rows_for_symbol(
        market="crypto",
        symbol="SYNUSDT",
        strategy_type="breakout",
        exec_candles=candles,
        confirm_candles=candles,
        bias_candles=candles,
        params=params,
        regime_candles=candles,
        regime_tf="4h",
        fng_by_day={},
    )
    sym, n_bars, _sec, worker_rows = _eval_symbol_worker(
        {
            "market": "crypto",
            "symbol": "SYNUSDT",
            "strategy_type": "breakout",
            "exec_candles": candles,
            "confirm_candles": candles,
            "bias_candles": candles,
            "params": params,
            "regime_candles": candles,
            "regime_tf": "4h",
            "fng_by_day": {},
            "progress_every": 0,
        }
    )
    assert sym == "SYNUSDT"
    assert n_bars == len(candles)
    assert worker_rows == direct
