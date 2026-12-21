"""Walk-forward E4, holdout lock, NO_FILL handling (v1.1.0-dev.2)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from engine.config_loader import load_strategy_params
from engine.research.calibrate_v12 import fill_rate_by_entry_style, run_calibration_pipeline
from engine.tests.test_tahap_c_calibration import _make_synthetic_dataset


def _with_no_fill(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["entry_style"] = ["limit_watch" if i % 3 == 0 else "market_confirm" for i in range(len(df))]
    df["filled"] = 1
    nf = df.index[df.index % 6 == 0]
    df.loc[nf, "filled"] = 0
    df.loc[nf, "outcome"] = "NO_FILL"
    df.loc[nf, "realized_r"] = 0.0
    df.loc[nf, "label_tp1_first"] = 0
    return df


def test_fill_rate_report_and_no_fill_excluded(tmp_path: Path) -> None:
    df = _with_no_fill(_make_synthetic_dataset(n_rows=520, seed=23, market="crypto"))
    rep = {r["entry_style"]: r for r in fill_rate_by_entry_style(df)}
    assert rep["limit_watch"]["fill_rate_pct"] < 100.0
    assert rep["market_confirm"]["fill_rate_pct"] == 100.0
    res = run_calibration_pipeline(df, market="crypto", strategy_type="intraday", strategy_version="vTEST",
                                   params=load_strategy_params(), log_trials=False, min_bucket_n=20,
                                   holdout_lock_dir=tmp_path)
    assert res["n_total"] == int((df["filled"] == 1).sum())


def test_holdout_sealed_by_default_and_locked_after_first_run(tmp_path: Path) -> None:
    df = _make_synthetic_dataset(n_rows=520, seed=23, market="crypto")
    params = load_strategy_params()
    kw = dict(market="crypto", strategy_type="intraday", strategy_version="vTEST", params=params,
              log_trials=False, min_bucket_n=20, holdout_lock_dir=tmp_path)
    sealed = run_calibration_pipeline(df, **kw)
    assert sealed["holdout_status"] == "SEALED"
    assert sealed["e5_summary"]["n_filled"] == 0
    first = run_calibration_pipeline(df, run_holdout=True, **kw)
    assert first["holdout_status"] == "RUN"
    again = run_calibration_pipeline(df, run_holdout=True, **kw)
    assert again["holdout_status"] == "ALREADY_USED"
    assert again["e5_summary"] == first["e5_summary"]
    forced = run_calibration_pipeline(df, run_holdout=True, force_holdout=True, **kw)
    assert forced["holdout_status"] == "FORCED_RERUN"


def test_walk_forward_scores_never_use_future_folds(tmp_path: Path) -> None:
    df = _make_synthetic_dataset(n_rows=520, seed=23, market="crypto")
    res = run_calibration_pipeline(df, market="crypto", strategy_type="intraday", strategy_version="vTEST",
                                   params=load_strategy_params(), log_trials=False, min_bucket_n=20,
                                   holdout_lock_dir=tmp_path)
    for lg in res["e3_walk_forward_log"]:
        assert all(f < lg["test_fold"] for f in lg["train_folds"])
    # Upload buckets describe the LIVE score (tech_score), not the reweighted one
    assert res["calibration_rows"] and all(r["strategy_version"] == "vTEST" for r in res["calibration_rows"])
    assert res["n_oos"] < res["n_validation"]  # fold 0 never gets an OOS score
