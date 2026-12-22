from __future__ import annotations

import asyncio
from argparse import Namespace
from pathlib import Path

import numpy as np

from engine.research.ablation_v11 import generate_synthetic_candles
from engine.research.backtest_smc_luxalgo_matrix import _main_async
from engine.strategies.smc_ob_luxalgo import run_luxalgo_structure


def test_luxalgo_structure_causal_truncation_invariance() -> None:
    candles = generate_synthetic_candles(420, 3_600_000, seed=77)
    h = np.array([c.high for c in candles], dtype=float)
    l = np.array([c.low for c in candles], dtype=float)
    c = np.array([c.close for c in candles], dtype=float)
    ts = np.array([c.ts_ms for c in candles], dtype=np.int64)

    cut = 300
    full = run_luxalgo_structure(h, l, c, ts, swing_size=50, internal_size=5, atr_len=200)
    part = run_luxalgo_structure(h[:cut], l[:cut], c[:cut], ts[:cut], swing_size=50, internal_size=5, atr_len=200)

    # Every OB and CHoCH event created before `cut` must be bit-for-bit identical when future bars are removed
    full_obs_before_cut = {k: v for k, v in full.obs_by_created_idx.items() if k < cut}
    assert full_obs_before_cut == part.obs_by_created_idx
    assert {k: v for k, v in full.internal_choch_bull_ob.items() if k < cut} == part.internal_choch_bull_ob
    assert {k: v for k, v in full.internal_choch_bear_ob.items() if k < cut} == part.internal_choch_bear_ob
    assert np.allclose(full.ltf_swing_low[:cut], part.ltf_swing_low, equal_nan=True)
    assert np.allclose(full.ltf_swing_high[:cut], part.ltf_swing_high, equal_nan=True)


def test_luxalgo_v2_matrix_writes_separate_prefix_and_preserves_v1(tmp_path: Path) -> None:
    out_dir = tmp_path / "matrix_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    # Plant a Baseline V1 sentinel file to prove V2 never overwrites it
    v1_sentinel = out_dir / "smc_matrix_summary.csv"
    v1_sentinel.write_text("V1_BASELINE_DO_NOT_TOUCH\n", encoding="utf-8")

    args = Namespace(
        tf_pairs="H4_M15,H1_M5",
        symbols="",
        top_n=3,
        years=1.0,
        workers=1,
        risk_pct=1.0,
        abnormal_atr=2.0,
        swing_len=50,
        internal_len=5,
        cache_dir=str(tmp_path / "cache"),
        no_cache=True,
        out_dir=str(out_dir),
        synthetic=True,
    )
    res = asyncio.run(_main_async(args))
    assert len(res["summary"]) == 16

    # All 4 required V2 files exist
    for fname in (
        "smc_luxalgo_matrix_summary.csv",
        "smc_luxalgo_matrix_by_tf.csv",
        "smc_luxalgo_matrix_trades.csv",
        "smc_luxalgo_matrix_report.txt",
    ):
        assert (out_dir / fname).exists(), f"Missing {fname}"

    # Baseline V1 sentinel completely untouched
    assert v1_sentinel.read_text(encoding="utf-8") == "V1_BASELINE_DO_NOT_TOUCH\n"
