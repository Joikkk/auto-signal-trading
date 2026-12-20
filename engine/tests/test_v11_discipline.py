"""Unit tests for D1 benchmark alpha, D2 kill switch, and D3 trials.csv logger."""
from __future__ import annotations

import csv
from pathlib import Path

from engine.evaluation.kill_switch import compute_benchmark_alpha, evaluate_kill_switch
from engine.research.trials_log import log_trial_row


def test_d1_benchmark_alpha_and_btc_exemption():
    # Crypto altcoin +5%, BTC +2% -> alpha +3%
    b_ret, alpha = compute_benchmark_alpha(
        market="crypto", symbol="ETHUSDT", direction="LONG",
        fill_price=100.0, exit_price=105.0, bench_fill_close=50000.0, bench_exit_close=51000.0,
    )
    assert abs(b_ret - 2.0) < 1e-6 and abs(alpha - 3.0) < 1e-6

    # BTCUSDT itself returns (None, None)
    assert compute_benchmark_alpha(
        market="crypto", symbol="BTCUSDT", direction="LONG",
        fill_price=50000.0, exit_price=51000.0, bench_fill_close=50000.0, bench_exit_close=51000.0,
    ) == (None, None)


def test_d2_kill_switch_triggers_on_negative_expectancy_or_10r_drawdown():
    # Fewer than 30 trades -> never pauses
    d_small = evaluate_kill_switch([-1.0] * 15, window_trades=30, max_drawdown_r=10.0)
    assert d_small.should_pause is False

    # 30 trades with negative expectancy -> pauses
    d_neg = evaluate_kill_switch([-0.2] * 30, window_trades=30, max_drawdown_r=10.0)
    assert d_neg.should_pause is True and "expectancy_r" in str(d_neg.reason)

    # 30 trades positive expectancy overall (+0.2R) but 11R peak-to-trough drawdown -> pauses
    seq = [2.0] * 10 + [-1.0] * 11 + [0.0] * 9
    d_dd = evaluate_kill_switch(seq, window_trades=30, max_drawdown_r=10.0)
    assert d_dd.should_pause is True and "drawdown_r" in str(d_dd.reason)

    # Healthy 30 trades -> does not pause
    d_ok = evaluate_kill_switch([0.5, -0.2] * 15, window_trades=30, max_drawdown_r=10.0)
    assert d_ok.should_pause is False


def test_d3_trials_csv_logger(tmp_path: Path):
    p = tmp_path / "trials.csv"
    log_trial_row(
        run_kind="ablation_u2",
        run_id="a",
        market="crypto",
        strategy="intraday",
        pipeline="v1_1",
        period="2025-01..2025-12",
        flags=["zone.min_confluence=1"],
        params={"strategy_version": "v1.1.0-dev.1"},
        summary={"n_signals": 40, "n_filled": 35, "tp1_first_rate": 48.5, "expectancy_r": 0.15, "profit_factor": 1.25},
        trials_path=p,
    )
    rows = list(csv.DictReader(p.open()))
    assert len(rows) == 1
    assert rows[0]["run_id"] == "a"
    assert rows[0]["flags"] == "zone.min_confluence=1"
    assert float(rows[0]["expectancy_r"]) == 0.15
