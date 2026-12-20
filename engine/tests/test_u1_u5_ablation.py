"""Unit tests for Section 7 (U1–U5) ablation suite, U4 decision rule, and U5 release gate."""
from __future__ import annotations

import csv
from pathlib import Path

from engine.config_loader import load_strategy_params
from engine.research.ablation_v11 import (
    evaluate_u4_decision,
    evaluate_u5_release_criteria,
    format_u3_report,
    generate_synthetic_candles,
    run_ablation_suite,
)


def test_u4_decision_rule_and_inconclusive_threshold():
    # n < 30 -> INCONCLUSIVE
    assert "INCONCLUSIVE" in evaluate_u4_decision({"n_filled": 20, "expectancy_r": 0.2, "max_drawdown_r": 3.0}, {"n_filled": 25, "expectancy_r": 0.1, "max_drawdown_r": 4.0})
    # Disabling lowers expectancy -> KEEP
    assert "KEEP" in evaluate_u4_decision({"n_filled": 50, "expectancy_r": 0.25, "max_drawdown_r": 4.0}, {"n_filled": 55, "expectancy_r": 0.10, "max_drawdown_r": 4.0})
    # Disabling raises drawdown without raising expectancy -> KEEP
    assert "KEEP" in evaluate_u4_decision({"n_filled": 50, "expectancy_r": 0.20, "max_drawdown_r": 3.0}, {"n_filled": 50, "expectancy_r": 0.20, "max_drawdown_r": 6.0})
    # Disabling improves expectancy -> DROP_OR_REVISE
    assert "DROP" in evaluate_u4_decision({"n_filled": 50, "expectancy_r": 0.10, "max_drawdown_r": 4.0}, {"n_filled": 50, "expectancy_r": 0.30, "max_drawdown_r": 3.0})


def test_u5_release_criteria_crypto_and_idx():
    # Passes crypto: n=110 >= 100, exp=0.15 > 0, tp1=48 >= 40+5, pf=1.25 >= 1.1
    ok = evaluate_u5_release_criteria(
        market="crypto",
        holdout_summary={"n_filled": 110, "expectancy_r": 0.15, "tp1_first_rate": 48.0, "profit_factor": 1.25},
        baseline_summary={"tp1_first_rate": 40.0},
    )
    assert ok.passed is True and ok.reasons == []

    # Fails IDX: n=30 < 50, tp1=41 < 38+5
    fail = evaluate_u5_release_criteria(
        market="idx",
        holdout_summary={"n_filled": 30, "expectancy_r": -0.05, "tp1_first_rate": 41.0, "profit_factor": 0.95},
        baseline_summary={"tp1_first_rate": 38.0},
    )
    assert fail.passed is False and len(fail.reasons) == 4


def test_u1_u3_ablation_suite_smoke_and_trials_csv(tmp_path: Path):
    params = load_strategy_params()
    sym_data = {
        "SYN1": {"candles": generate_synthetic_candles(140, 3_600_000, seed=42), "tick_size": 0.01},
    }
    trials_csv = tmp_path / "trials.csv"
    report = run_ablation_suite(
        market="idx",
        strategy_type="swing",
        symbol_data=sym_data,
        params=params,
        period_label="smoke",
        trials_path=trials_csv,
        run_ids=["full", "a", "l"],
    )
    assert report["baseline"]["n_filled"] > 0
    assert "tp1_first_rate" in report["baseline"]
    assert report["idx_survivorship_warning"] is not None
    assert "full" in report["runs"] and "a" in report["runs"] and "l" in report["runs"]
    text = format_u3_report(report)
    assert "SURVIVORSHIP" in text and "BASELINE (U1)" in text
    rows = list(csv.DictReader(trials_csv.open()))
    assert len(rows) == 4  # 1 baseline + 3 ablation runs
    assert int(rows[0]["n_filled"]) > 0
