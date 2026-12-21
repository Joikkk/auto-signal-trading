"""
Tahap C — E2 (Feature IC), E3 (ICIR Weights), E4 (PAVA Score Calibration), E5 (Sealed Holdout).
Implements docs/PLAN_V1.1.md §8 in pure Python/NumPy (zero new runtime ML dependencies).

Usage (Local Runner):
  python -m engine.research.calibrate_v12 --csv engine/data/research/dataset_crypto_intraday.csv
  python -m engine.research.calibrate_v12 --csv engine/data/research/dataset_idx_swing.csv --baseline-tp1 18.4
  python -m engine.research.calibrate_v12 --csv engine/data/research/dataset_crypto_intraday.csv --upload-calibration
  python -m engine.research.calibrate_v12 --csv ... --run-holdout   # E5, sekali per strategy_version
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from engine.config_loader import get_research_dir, load_env, load_strategy_params
from engine.research.ablation_v11 import ReleaseCheck, evaluate_u5_release_criteria
from engine.research.trials_log import log_trial_row

SC1_COMPONENT_COLS: dict[str, str] = {
    "trend_mtf": "sc_trend_mtf",
    "zone_quality": "sc_zone_quality",
    "trigger": "sc_trigger",
    "momentum": "sc_momentum",
    "room_risk": "sc_room_risk",
    "participation": "sc_participation",
}

NUMERIC_RAW_FEATURES: list[str] = [
    "confluence_count",
    "has_fresh_ob",
    "zone_width_atr",
    "sr_touches",
    "body_atr",
    "close_location",
    "vol_ratio",
    "retrace_depth",
    "rsi_exec",
    "adx_setup",
    "rr_tp2",
    "headroom_r",
    "sl_atr_mult",
    "fees_r",
    "bos_vol_ratio",
    "obv_slope_exec",
    "healthy_pb_vol",
    "funding_rate",
    "fear_greed_index",
]

IDX_SURVIVORSHIP_WARNING = (
    "[WARNING IDX SURVIVORSHIP BIAS] idx_tickers.txt hanya berisi saham yang masih tercatat "
    "saat ini, sehingga hasil historis IDX cenderung optimistis."
)


# ---------------------------------------------------------------------------
# Pure-NumPy Statistics: Spearman Rank Correlation & Isotonic PAVA
# ---------------------------------------------------------------------------

def _rankdata_avg(arr: np.ndarray) -> np.ndarray:
    """Average-tie ranking equivalent to scipy.stats.rankdata(..., method='average')."""
    n = len(arr)
    if n == 0:
        return np.array([], dtype=float)
    order = np.argsort(arr, kind="mergesort")
    ranks = np.empty(n, dtype=float)
    sorted_vals = arr[order]
    i = 0
    while i < n:
        j = i
        while j + 1 < n and sorted_vals[j + 1] == sorted_vals[i]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0
        ranks[order[i : j + 1]] = avg_rank
        i = j + 1
    return ranks


def spearman_ic(x: np.ndarray | list[float], y: np.ndarray | list[float]) -> float:
    """Spearman rank correlation between two 1D arrays, ignoring NaN/inf pairs."""
    xa = np.asarray(x, dtype=float)
    ya = np.asarray(y, dtype=float)
    mask = np.isfinite(xa) & np.isfinite(ya)
    xa = xa[mask]
    ya = ya[mask]
    if len(xa) < 5:
        return 0.0
    if np.all(xa == xa[0]) or np.all(ya == ya[0]):
        return 0.0
    rx = _rankdata_avg(xa)
    ry = _rankdata_avg(ya)
    rx = rx - rx.mean()
    ry = ry - ry.mean()
    denom = float(np.sqrt(np.sum(rx * rx) * np.sum(ry * ry)))
    if denom <= 1e-12:
        return 0.0
    return float(np.sum(rx * ry) / denom)


@dataclass(frozen=True)
class IsotonicBlock:
    x_min: float
    x_max: float
    y_mean: float
    count: int


def fit_isotonic_pava(x: np.ndarray | list[float], y: np.ndarray | list[float]) -> list[IsotonicBlock]:
    """
    Pool Adjacent Violators Algorithm (PAVA) for non-decreasing isotonic regression.
    Maps score x -> calibrated probability P(y=1) in [0, 1].
    """
    xa = np.asarray(x, dtype=float)
    ya = np.asarray(y, dtype=float)
    mask = np.isfinite(xa) & np.isfinite(ya)
    xa = xa[mask]
    ya = ya[mask]
    if len(xa) == 0:
        return []

    order = np.argsort(xa, kind="mergesort")
    xa = xa[order]
    ya = ya[order]

    # Group identical x values first so ties share one initial block
    blocks: list[list[float]] = []  # [x_min, x_max, sum_y, count]
    i = 0
    n = len(xa)
    while i < n:
        j = i
        while j + 1 < n and xa[j + 1] == xa[i]:
            j += 1
        blocks.append([float(xa[i]), float(xa[j]), float(np.sum(ya[i : j + 1])), float(j - i + 1)])
        # Merge backwards while previous mean > current mean
        while len(blocks) >= 2:
            prev = blocks[-2]
            curr = blocks[-1]
            if (prev[2] / prev[3]) > (curr[2] / curr[3]):
                prev[1] = curr[1]
                prev[2] += curr[2]
                prev[3] += curr[3]
                blocks.pop()
            else:
                break
        i = j + 1

    return [
        IsotonicBlock(
            x_min=b[0],
            x_max=b[1],
            y_mean=float(np.clip(b[2] / b[3], 0.0, 1.0)),
            count=int(b[3]),
        )
        for b in blocks
    ]


def predict_isotonic_pava(blocks: list[IsotonicBlock], x_vals: np.ndarray | list[float]) -> np.ndarray:
    """Predict calibrated probabilities from fitted PAVA blocks (linear interpolation between block centers)."""
    xa = np.asarray(x_vals, dtype=float)
    if not blocks:
        return np.full(len(xa), 0.5, dtype=float)
    centers = np.array([0.5 * (b.x_min + b.x_max) for b in blocks], dtype=float)
    means = np.array([b.y_mean for b in blocks], dtype=float)
    return np.interp(xa, centers, means)


# ---------------------------------------------------------------------------
# Time-Fold Splitting (Crypto: 6m folds, IDX: 12m folds, last fold = Holdout)
# ---------------------------------------------------------------------------

def assign_time_folds(
    df: pd.DataFrame,
    market: str,
    *,
    min_val_folds: int = 2,
) -> tuple[pd.DataFrame, list[int], int, str]:
    """
    Assign chronological `fold_id` (0..K-1) where the last fold (K-1) is the sealed E5 holdout.
    - Crypto: 6-month calendar folds (holdout = last 6 months).
    - IDX: 12-month calendar folds (holdout = last 12 months).
    Falls back to chronological quantile folds when dataset span is shorter than 3 calendar periods.
    """
    work = df.copy()
    if "candle_ts_ms" not in work.columns or work.empty:
        work["fold_id"] = 0
        return work, [], 0, "empty"

    work = work.sort_values("candle_ts_ms").reset_index(drop=True)
    ts_min = int(work["candle_ts_ms"].min())
    ts_max = int(work["candle_ts_ms"].max())
    fold_days = 182.5 if market == "crypto" else 365.0
    fold_ms = int(fold_days * 86_400_000)

    span_ms = max(0, ts_max - ts_min)
    n_calendar_folds = int(span_ms // fold_ms) + 1

    if n_calendar_folds >= min_val_folds + 1:
        # Anchor holdout strictly to the last 6m (crypto) or 12m (idx)
        holdout_start = ts_max - fold_ms
        fold_ids = np.zeros(len(work), dtype=int)
        # Assign validation folds working forward from ts_min up to holdout_start
        val_span = max(1, holdout_start - ts_min)
        n_val = max(min_val_folds, int(round(val_span / fold_ms)))
        val_step = val_span / n_val
        ts_arr = work["candle_ts_ms"].to_numpy(dtype=np.int64)
        for idx, t in enumerate(ts_arr):
            if t >= holdout_start:
                fold_ids[idx] = n_val
            else:
                f = int((t - ts_min) // val_step)
                fold_ids[idx] = min(max(f, 0), n_val - 1)
        work["fold_id"] = fold_ids
        val_folds = sorted(int(f) for f in set(fold_ids) if f < n_val)
        return work, val_folds, n_val, f"calendar_{'6m' if market == 'crypto' else '12m'}"

    # Short/synthetic fallback: split into 4 equal chronological chunks (3 val + 1 holdout)
    n_total_folds = min(4, max(2, len(work) // 10))
    idx_arr = np.arange(len(work))
    fold_ids = np.floor(idx_arr * n_total_folds / max(len(work), 1)).astype(int)
    fold_ids = np.clip(fold_ids, 0, n_total_folds - 1)
    work["fold_id"] = fold_ids
    holdout_fold = n_total_folds - 1
    val_folds = [f for f in range(holdout_fold)]
    return work, val_folds, holdout_fold, f"quantile_{n_total_folds}f"


# ---------------------------------------------------------------------------
# E2 — Feature IC Screening
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FeatureICResult:
    feature: str
    n_folds: int
    fold_ics: list[float]
    mean_ic: float
    std_ic: float
    icir: float
    sign_consistency: float
    passed: bool


def evaluate_feature_ic(
    val_df: pd.DataFrame,
    val_folds: list[int],
    features: list[str] | None = None,
    *,
    min_sign_consistency: float = 0.70,
    min_abs_mean_ic: float = 0.02,
) -> list[FeatureICResult]:
    """E2: Compute per-fold Spearman IC against realized_r on validation folds only."""
    target_features = features or (list(SC1_COMPONENT_COLS.values()) + NUMERIC_RAW_FEATURES)
    results: list[FeatureICResult] = []

    for feat in target_features:
        if feat not in val_df.columns:
            continue
        fold_ics: list[float] = []
        for fid in val_folds:
            sub = val_df[val_df["fold_id"] == fid]
            if len(sub) < 5:
                continue
            ic = spearman_ic(sub[feat].to_numpy(dtype=float), sub["realized_r"].to_numpy(dtype=float))
            fold_ics.append(round(ic, 6))

        if not fold_ics:
            results.append(
                FeatureICResult(
                    feature=feat,
                    n_folds=0,
                    fold_ics=[],
                    mean_ic=0.0,
                    std_ic=0.0,
                    icir=0.0,
                    sign_consistency=0.0,
                    passed=False,
                )
            )
            continue

        arr = np.asarray(fold_ics, dtype=float)
        mean_ic = float(np.mean(arr))
        std_ic = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
        if std_ic > 1e-9:
            icir = mean_ic / std_ic
        elif abs(mean_ic) > 1e-9:
            icir = float(np.sign(mean_ic) * 10.0)
        else:
            icir = 0.0

        if mean_ic > 0:
            sign_cons = float(np.mean(arr > 0))
        elif mean_ic < 0:
            sign_cons = float(np.mean(arr < 0))
        else:
            sign_cons = 0.0

        passed = (sign_cons >= min_sign_consistency) and (abs(mean_ic) >= min_abs_mean_ic)
        results.append(
            FeatureICResult(
                feature=feat,
                n_folds=len(fold_ics),
                fold_ics=fold_ics,
                mean_ic=round(mean_ic, 6),
                std_ic=round(std_ic, 6),
                icir=round(icir, 4),
                sign_consistency=round(sign_cons, 4),
                passed=passed,
            )
        )

    results.sort(key=lambda r: (r.passed, abs(r.icir), abs(r.mean_ic)), reverse=True)
    return results


# ---------------------------------------------------------------------------
# E3 — ICIR Component Weights
# ---------------------------------------------------------------------------

def compute_icir_weights(
    feature_results: list[FeatureICResult],
    *,
    prior_weights: dict[str, float] | None = None,
) -> tuple[dict[str, float], bool]:
    """
    E3: Compute SC1 component weights proportional to max(0, ICIR) for components passing E2.
    Returns (normalized_weights, used_fallback_prior).
    """
    by_col = {r.feature: r for r in feature_results}
    raw: dict[str, float] = {}
    for comp, col in SC1_COMPONENT_COLS.items():
        res = by_col.get(col)
        if res is not None and res.passed and res.icir > 0:
            raw[comp] = float(res.icir)
        else:
            raw[comp] = 0.0

    total = sum(raw.values())
    if total <= 1e-9:
        # Soft fallback: try positive ICIR across components even if below strict threshold
        for comp, col in SC1_COMPONENT_COLS.items():
            res = by_col.get(col)
            raw[comp] = max(0.0, float(res.icir)) if res is not None else 0.0
        total = sum(raw.values())
        if total <= 1e-9:
            fallback = prior_weights or {
                "trend_mtf": 0.20,
                "zone_quality": 0.30,
                "trigger": 0.15,
                "momentum": 0.10,
                "room_risk": 0.15,
                "participation": 0.10,
            }
            s = sum(fallback.values()) or 1.0
            return {k: round(v / s, 4) for k, v in fallback.items()}, True

    norm = {k: round(v / total, 4) for k, v in raw.items()}
    # Adjust rounding residual on largest component so weights sum exactly to 1.0
    diff = round(1.0 - sum(norm.values()), 4)
    if abs(diff) > 0:
        top_k = max(norm, key=lambda k: norm[k])
        norm[top_k] = round(norm[top_k] + diff, 4)
    return norm, False


def compute_reweighted_scores(df: pd.DataFrame, weights: dict[str, float]) -> np.ndarray:
    """Compute weighted SC1 tech_score (0..100) from sub-score columns."""
    score = np.zeros(len(df), dtype=float)
    for comp, col in SC1_COMPONENT_COLS.items():
        if col in df.columns:
            score += float(weights.get(comp, 0.0)) * df[col].to_numpy(dtype=float)
    return np.clip(np.round(score, 2), 0.0, 100.0)


# ---------------------------------------------------------------------------
# E4 — Score Calibration, Bucket Monotonicity, Out-of-Fold PAVA Brier
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CalibrationBucket:
    score_low: float
    score_high: float
    n: int
    tp1_first_rate: float  # percentage 0..100
    expectancy_r: float


@dataclass(frozen=True)
class E4CalibrationReport:
    market: str
    strategy_type: str
    strategy_version: str
    score_ic_per_fold: list[float]
    score_ic_positive_ratio: float
    consistency_passed: bool
    buckets: list[CalibrationBucket]
    monotonicity_violations: int
    max_violation_pp: float
    monotonicity_passed: bool
    brier_calibrated: float
    brier_base_rate: float
    brier_passed: bool
    recommended_min_board_score: float
    all_passed: bool


def build_merged_score_buckets(
    df: pd.DataFrame,
    score_col: str = "tech_score",
    *,
    min_bucket_n: int = 30,
) -> list[CalibrationBucket]:
    """
    E4 Bucket table: [60-69], [70-79], [80-89], [90-100].
    Any bucket with n < min_bucket_n is merged into the bucket directly below it.
    If there are also rows < 60, we keep a [0-59.99] base bucket only if >=60 buckets are empty;
    otherwise we strictly bucket >= 60 per PLAN_V1.1 §8 E4.
    """
    edges: list[tuple[float, float]] = [
        (60.0, 69.99),
        (70.0, 79.99),
        (80.0, 89.99),
        (90.0, 100.0),
    ]
    scores = df[score_col].to_numpy(dtype=float)
    if not np.any(scores >= 60.0) and len(df) > 0:
        edges = [(0.0, 59.99)] + edges

    # Represent active buckets as list of [low, high, indices]
    raw_buckets: list[list[Any]] = []
    for idx, (lo, hi) in enumerate(edges):
        if idx == len(edges) - 1:
            mask = (scores >= lo) & (scores <= hi + 1e-6)
        else:
            mask = (scores >= lo) & (scores < edges[idx + 1][0])
        sub = df.loc[mask]
        raw_buckets.append([lo, hi, sub])

    # Drop completely empty trailing buckets first, then merge small buckets (< min_bucket_n) downward
    merged: list[list[Any]] = []
    for lo, hi, sub in raw_buckets:
        if len(sub) == 0:
            continue
        if merged and len(sub) < min_bucket_n:
            merged[-1][1] = hi
            merged[-1][2] = pd.concat([merged[-1][2], sub], ignore_index=True)
        else:
            merged.append([lo, hi, sub])

    # If the very first bucket is still < min_bucket_n and there is a second bucket, merge upward into it
    if len(merged) >= 2 and len(merged[0][2]) < min_bucket_n:
        merged[1][0] = merged[0][0]
        merged[1][2] = pd.concat([merged[0][2], merged[1][2]], ignore_index=True)
        merged.pop(0)

    out: list[CalibrationBucket] = []
    for lo, hi, sub in merged:
        n = len(sub)
        if n == 0:
            continue
        tp1_rate = float(np.mean(sub["label_tp1_first"].to_numpy(dtype=float)) * 100.0)
        exp_r = float(np.mean(sub["realized_r"].to_numpy(dtype=float)))
        out.append(
            CalibrationBucket(
                score_low=round(lo, 2),
                score_high=round(hi, 2),
                n=n,
                tp1_first_rate=round(tp1_rate, 2),
                expectancy_r=round(exp_r, 4),
            )
        )
    return out


def evaluate_e4_calibration(
    val_df: pd.DataFrame,
    val_folds: list[int],
    *,
    market: str,
    strategy_type: str,
    strategy_version: str,
    score_col: str = "tech_score",
    min_bucket_n: int = 30,
) -> E4CalibrationReport:
    """Run all 4 E4 checks on validation folds."""
    # 1. Consistency: Spearman IC(score, realized_r) > 0 in >= 70% of validation folds
    fold_ics: list[float] = []
    for fid in val_folds:
        sub = val_df[val_df["fold_id"] == fid]
        if len(sub) >= 5:
            fold_ics.append(
                round(
                    spearman_ic(
                        sub[score_col].to_numpy(dtype=float),
                        sub["realized_r"].to_numpy(dtype=float),
                    ),
                    6,
                )
            )
    pos_ratio = float(np.mean(np.asarray(fold_ics) > 0)) if fold_ics else 0.0
    consistency_passed = (len(fold_ics) > 0) and (pos_ratio >= 0.70)

    # 2. Monotonicity on merged buckets (allow at most 1 small violation <= 2pp)
    buckets = build_merged_score_buckets(val_df, score_col=score_col, min_bucket_n=min_bucket_n)
    violations = 0
    max_viol_pp = 0.0
    for i in range(1, len(buckets)):
        drop_pp = buckets[i - 1].tp1_first_rate - buckets[i].tp1_first_rate
        if drop_pp > 1e-9:
            violations += 1
            max_viol_pp = max(max_viol_pp, drop_pp)
        if buckets[i].expectancy_r < buckets[i - 1].expectancy_r - 1e-9:
            # Count expectancy drop only if TP1 didn't already flag this pair
            if drop_pp <= 1e-9:
                violations += 1
    monotonicity_passed = (len(buckets) >= 2) and (violations <= 1) and (max_viol_pp <= 2.0)

    # 3. Out-of-fold PAVA isotonic Brier score vs constant base-rate Brier score
    oof_preds: list[float] = []
    oof_base: list[float] = []
    oof_y: list[float] = []
    for fid in val_folds:
        train_sub = val_df[val_df["fold_id"] != fid]
        test_sub = val_df[val_df["fold_id"] == fid]
        if len(train_sub) < 5 or len(test_sub) == 0:
            continue
        blocks = fit_isotonic_pava(
            train_sub[score_col].to_numpy(dtype=float),
            train_sub["label_tp1_first"].to_numpy(dtype=float),
        )
        preds = predict_isotonic_pava(blocks, test_sub[score_col].to_numpy(dtype=float))
        base_p = float(np.mean(train_sub["label_tp1_first"].to_numpy(dtype=float)))
        oof_preds.extend(preds.tolist())
        oof_base.extend([base_p] * len(test_sub))
        oof_y.extend(test_sub["label_tp1_first"].to_numpy(dtype=float).tolist())

    if oof_y:
        y_arr = np.asarray(oof_y, dtype=float)
        brier_cal = float(np.mean((np.asarray(oof_preds, dtype=float) - y_arr) ** 2))
        brier_base = float(np.mean((np.asarray(oof_base, dtype=float) - y_arr) ** 2))
        brier_passed = brier_cal < brier_base
    else:
        brier_cal = 1.0
        brier_base = 1.0
        brier_passed = False

    # 4. Data-driven min_board_score: lowest bucket with expectancy_r > 0
    pos_buckets = [b for b in buckets if b.expectancy_r > 0.0]
    rec_min_score = float(pos_buckets[0].score_low) if pos_buckets else 65.0

    all_passed = consistency_passed and monotonicity_passed and brier_passed and bool(pos_buckets)

    return E4CalibrationReport(
        market=market,
        strategy_type=strategy_type,
        strategy_version=strategy_version,
        score_ic_per_fold=fold_ics,
        score_ic_positive_ratio=round(pos_ratio, 4),
        consistency_passed=consistency_passed,
        buckets=buckets,
        monotonicity_violations=violations,
        max_violation_pp=round(max_viol_pp, 2),
        monotonicity_passed=monotonicity_passed,
        brier_calibrated=round(brier_cal, 6),
        brier_base_rate=round(brier_base, 6),
        brier_passed=brier_passed,
        recommended_min_board_score=rec_min_score,
        all_passed=all_passed,
    )


# ---------------------------------------------------------------------------
# E5 — Sealed Holdout Evaluation
# ---------------------------------------------------------------------------

def summarize_dataset_slice(df: pd.DataFrame) -> dict[str, Any]:
    """Compute U3/U5-compatible summary metrics on a dataset slice."""
    n = len(df)
    if n == 0:
        return {
            "n_signals": 0,
            "n_filled": 0,
            "tp1_first_rate": 0.0,
            "expectancy_r": 0.0,
            "profit_factor": 0.0,
            "max_drawdown_r": 0.0,
            "avg_hold_bars": 0.0,
            "timeout_pct": 0.0,
        }
    r_vals = df["realized_r"].to_numpy(dtype=float)
    tp1_rate = float(np.mean(df["label_tp1_first"].to_numpy(dtype=float)) * 100.0)
    exp_r = float(np.mean(r_vals))
    gross_win = float(np.sum(r_vals[r_vals > 0]))
    gross_loss = float(abs(np.sum(r_vals[r_vals < 0])))
    pf = (gross_win / gross_loss) if gross_loss > 1e-9 else (99.0 if gross_win > 0 else 0.0)

    cum = np.cumsum(r_vals)
    peak = np.maximum.accumulate(np.concatenate([[0.0], cum]))[1:]
    max_dd = float(np.max(peak - cum)) if len(cum) else 0.0
    avg_hold = float(np.mean(df["bars_held"].to_numpy(dtype=float))) if "bars_held" in df.columns else 0.0
    timeout_pct = (
        float(np.mean(df["outcome"].astype(str) == "TIMEOUT") * 100.0)
        if "outcome" in df.columns
        else 0.0
    )
    return {
        "n_signals": n,
        "n_filled": n,
        "tp1_first_rate": round(tp1_rate, 2),
        "expectancy_r": round(exp_r, 4),
        "profit_factor": round(pf, 3),
        "max_drawdown_r": round(max_dd, 3),
        "avg_hold_bars": round(avg_hold, 2),
        "timeout_pct": round(timeout_pct, 2),
    }


def evaluate_e5_holdout(
    holdout_df: pd.DataFrame,
    *,
    market: str,
    score_col: str,
    min_board_score: float,
    baseline_tp1_first_rate: float,
) -> tuple[dict[str, Any], ReleaseCheck]:
    """E5: Run ONCE on the sealed holdout fold using the validated min_board_score."""
    filtered = holdout_df[holdout_df[score_col] >= min_board_score]
    summary = summarize_dataset_slice(filtered)
    check = evaluate_u5_release_criteria(
        market=market,
        holdout_summary=summary,
        baseline_summary={"tp1_first_rate": baseline_tp1_first_rate},
    )
    return summary, check


# ---------------------------------------------------------------------------
# Fill-rate report + filled-only filter
# ---------------------------------------------------------------------------

def fill_rate_by_entry_style(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Fill rate per entry_style (dataset keeps NO_FILL rows with filled=0 since v1.1.0-dev.2)."""
    if df.empty or "entry_style" not in df.columns:
        return []
    filled = _filled_mask(df)
    out: list[dict[str, Any]] = []
    for style, sub_idx in df.groupby(df["entry_style"].astype(str)).groups.items():
        f = filled.loc[sub_idx]
        out.append({"entry_style": style, "n_signals": int(len(f)), "n_filled": int(f.sum()),
                    "fill_rate_pct": round(float(f.mean() * 100.0), 2) if len(f) else 0.0})
    out.sort(key=lambda r: r["n_signals"], reverse=True)
    return out


def _resolved_mask(df: pd.DataFrame) -> pd.Series:
    """Filled trades with a FINAL outcome (excludes OPEN = candles ran out before an exit)."""
    m = _filled_mask(df)
    if "outcome" in df.columns:
        m &= df["outcome"].astype(str) != "OPEN"
    return m


def _filled_mask(df: pd.DataFrame) -> pd.Series:
    if "filled" in df.columns:
        return pd.to_numeric(df["filled"], errors="coerce").fillna(1).astype(int) == 1
    if "outcome" in df.columns:
        return ~df["outcome"].astype(str).isin(["NO_FILL", "UNFILLED"])
    return pd.Series(True, index=df.index)


# ---------------------------------------------------------------------------
# Walk-forward (out-of-sample) E3 scores
# ---------------------------------------------------------------------------

def walk_forward_e3_scores(
    val_df: pd.DataFrame,
    val_folds: list[int],
    *,
    prior_weights: dict[str, float] | None = None,
) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """
    For every validation fold k >= 1: fit ICIR weights on folds < k ONLY, then score fold k.
    Returns (rows of folds 1..K-1 with column `wf_score`, per-fold weight log).
    Fold 0 has no past data, so it never receives an out-of-sample score.
    """
    parts: list[pd.DataFrame] = []
    log: list[dict[str, Any]] = []
    ordered = sorted(val_folds)
    for pos, fid in enumerate(ordered):
        if pos == 0:
            continue
        train_folds = ordered[:pos]
        train = val_df[val_df["fold_id"].isin(train_folds)]
        test = val_df[val_df["fold_id"] == fid].copy()
        if len(train) < 10 or test.empty:
            continue
        res = evaluate_feature_ic(train, train_folds, features=list(SC1_COMPONENT_COLS.values()))
        w, used_fb = compute_icir_weights(res, prior_weights=prior_weights)
        test["wf_score"] = compute_reweighted_scores(test, w)
        parts.append(test)
        log.append({"test_fold": int(fid), "train_folds": [int(f) for f in train_folds],
                    "weights": w, "fallback_prior": used_fb})
    if not parts:
        return val_df.iloc[0:0].assign(wf_score=pd.Series(dtype=float)), log
    return pd.concat(parts, ignore_index=True), log


def evaluate_e4_walk_forward(
    oos_df: pd.DataFrame,
    oos_folds: list[int],
    *,
    market: str,
    strategy_type: str,
    strategy_version: str,
    score_col: str,
    min_bucket_n: int = 30,
) -> E4CalibrationReport:
    """
    E4 on out-of-sample rows only. Identical to `evaluate_e4_calibration` except the Brier check:
    the isotonic map for fold k is fit on EARLIER OOS folds only (never on future folds).
    """
    base = evaluate_e4_calibration(
        oos_df, oos_folds, market=market, strategy_type=strategy_type, strategy_version=strategy_version,
        score_col=score_col, min_bucket_n=min_bucket_n,
    )
    preds: list[float] = []
    base_p: list[float] = []
    ys: list[float] = []
    ordered = sorted(oos_folds)
    for pos, fid in enumerate(ordered):
        if pos == 0:
            continue
        train = oos_df[oos_df["fold_id"].isin(ordered[:pos])]
        test = oos_df[oos_df["fold_id"] == fid]
        if len(train) < 10 or test.empty:
            continue
        blocks = fit_isotonic_pava(train[score_col].to_numpy(dtype=float), train["label_tp1_first"].to_numpy(dtype=float))
        preds.extend(predict_isotonic_pava(blocks, test[score_col].to_numpy(dtype=float)).tolist())
        bp = float(np.mean(train["label_tp1_first"].to_numpy(dtype=float)))
        base_p.extend([bp] * len(test))
        ys.extend(test["label_tp1_first"].to_numpy(dtype=float).tolist())
    if ys:
        y = np.asarray(ys, dtype=float)
        brier_cal = float(np.mean((np.asarray(preds) - y) ** 2))
        brier_base = float(np.mean((np.asarray(base_p) - y) ** 2))
        brier_passed = brier_cal < brier_base
    else:
        brier_cal, brier_base, brier_passed = 1.0, 1.0, False
    pos_buckets = any(b.expectancy_r > 0 for b in base.buckets)
    all_passed = base.consistency_passed and base.monotonicity_passed and brier_passed and pos_buckets
    return E4CalibrationReport(**{**asdict(base), "buckets": base.buckets, "brier_calibrated": round(brier_cal, 6),
                                  "brier_base_rate": round(brier_base, 6), "brier_passed": brier_passed,
                                  "all_passed": all_passed})


# ---------------------------------------------------------------------------
# Sealed holdout lock
# ---------------------------------------------------------------------------

DEFAULT_HOLDOUT_LOCK_DIR = get_research_dir() / "holdout_locks"


def holdout_lock_path(market: str, strategy_type: str, strategy_version: str, lock_dir: Path | None = None) -> Path:
    base = lock_dir or DEFAULT_HOLDOUT_LOCK_DIR
    safe_v = strategy_version.replace("/", "_")
    return base / f"{market}_{strategy_type}_{safe_v}.json"


# ---------------------------------------------------------------------------
# Full Orchestrator (E2 -> E3 -> walk-forward E4 -> optional sealed E5)
# ---------------------------------------------------------------------------

def run_calibration_pipeline(
    df: pd.DataFrame,
    *,
    market: str,
    strategy_type: str,
    strategy_version: str,
    params: dict[str, Any],
    baseline_tp1_first_rate: float = 25.0,
    min_bucket_n: int = 30,
    log_trials: bool = True,
    trials_path: Path | None = None,
    run_holdout: bool = False,
    force_holdout: bool = False,
    holdout_lock_dir: Path | None = None,
) -> dict[str, Any]:
    """
    E2/E3 on validation folds, E4 judged WALK-FORWARD (weights from past folds only, scored on the
    next fold), E5 sealed holdout only when `run_holdout=True` and never twice for the same
    (market, strategy, strategy_version) unless `force_holdout=True`.
    """
    if df.empty:
        raise ValueError("Dataset kosong — tidak ada baris kandidat untuk dikalibrasi.")

    fill_report = fill_rate_by_entry_style(df)
    df = df[_resolved_mask(df)].copy()
    if df.empty:
        raise ValueError("Tidak ada baris yang terisi (filled=1) untuk dikalibrasi.")

    folded, val_folds, holdout_fold, split_mode = assign_time_folds(df, market=market)
    val_df = folded[folded["fold_id"].isin(val_folds)].copy()
    holdout_df = folded[folded["fold_id"] == holdout_fold].copy()

    prior_weights = (params.get("scoring_weights") or {}).get("technical_v11") or {}
    if market in prior_weights and isinstance(prior_weights[market], dict):
        prior_weights = prior_weights[market]

    # E2: Feature IC on validation folds (descriptive; screening only)
    e2_results = evaluate_feature_ic(val_df, val_folds)

    # E3 deploy candidate: weights from ALL validation folds (only adopt if walk-forward E4 passes)
    e3_weights, used_fallback_weights = compute_icir_weights(e2_results, prior_weights=prior_weights)

    # Walk-forward OOS: weights fit on folds < k, scored on fold k
    oos_df, wf_log = walk_forward_e3_scores(val_df, val_folds, prior_weights=prior_weights)
    oos_folds = sorted(int(f) for f in oos_df["fold_id"].unique()) if not oos_df.empty else []

    e4_report = evaluate_e4_walk_forward(
        oos_df, oos_folds, market=market, strategy_type=strategy_type, strategy_version=strategy_version,
        score_col="wf_score", min_bucket_n=min_bucket_n,
    )
    # Same OOS rows scored with the CURRENT live weights (tech_score) — is reweighting better at all?
    e4_current = evaluate_e4_walk_forward(
        oos_df, oos_folds, market=market, strategy_type=strategy_type, strategy_version=strategy_version,
        score_col="tech_score", min_bucket_n=min_bucket_n,
    )
    # Buckets for the web (live tech_score = current weights, nothing fitted) on all validation rows
    live_buckets = build_merged_score_buckets(val_df, score_col="tech_score", min_bucket_n=min_bucket_n)

    val_filtered_summary = summarize_dataset_slice(
        oos_df[oos_df["wf_score"] >= e4_report.recommended_min_board_score] if not oos_df.empty else oos_df
    )

    # E5: sealed holdout — explicit opt-in + one-shot lock
    holdout_status = "SEALED"
    e5_summary: dict[str, Any] = summarize_dataset_slice(holdout_df.iloc[0:0])
    e5_check_dict: dict[str, Any] = {"passed": False, "reasons": ["holdout masih disegel (jalankan dengan --run-holdout)"],
                                     "baseline_tp1_first_rate": baseline_tp1_first_rate}
    lock_p = holdout_lock_path(market, strategy_type, strategy_version, holdout_lock_dir)
    if run_holdout:
        if lock_p.exists() and not force_holdout:
            prev = json.loads(lock_p.read_text(encoding="utf-8"))
            holdout_status = "ALREADY_USED"
            e5_summary = prev.get("e5_summary", e5_summary)
            e5_check_dict = prev.get("e5_release_check", e5_check_dict)
            e5_check_dict = {**e5_check_dict, "reasons": list(e5_check_dict.get("reasons", []))
                             + [f"holdout sudah dipakai {prev.get('ran_at')} — hasil lama ditampilkan, tidak dihitung ulang"]}
        else:
            holdout_df["e3_tech_score"] = compute_reweighted_scores(holdout_df, e3_weights)
            e5_summary, e5_check = evaluate_e5_holdout(
                holdout_df, market=market, score_col="e3_tech_score",
                min_board_score=e4_report.recommended_min_board_score,
                baseline_tp1_first_rate=baseline_tp1_first_rate,
            )
            e5_check_dict = asdict(e5_check)
            holdout_status = "FORCED_RERUN" if lock_p.exists() else "RUN"
            lock_p.parent.mkdir(parents=True, exist_ok=True)
            lock_p.write_text(json.dumps({
                "ran_at": datetime.now(timezone.utc).isoformat(), "market": market, "strategy_type": strategy_type,
                "strategy_version": strategy_version, "n_holdout": len(holdout_df), "e3_weights": e3_weights,
                "min_board_score": e4_report.recommended_min_board_score, "e5_summary": e5_summary,
                "e5_release_check": e5_check_dict, "forced": bool(force_holdout and holdout_status == "FORCED_RERUN"),
            }, indent=2), encoding="utf-8")

    if log_trials:
        log_trial_row(
            run_kind="E4_VAL",
            run_id=f"cal_{market}_{strategy_type}",
            market=market,
            strategy=strategy_type,
            pipeline="v1_1",
            period=f"{split_mode}:walkforward({len(oos_folds)}f)",
            flags=[f"min_score={e4_report.recommended_min_board_score}", f"fallback_w={used_fallback_weights}"],
            params=params,
            summary=val_filtered_summary,
            notes=f"e4_wf_passed={e4_report.all_passed};brier={e4_report.brier_calibrated:.4f}/{e4_report.brier_base_rate:.4f}",
            trials_path=trials_path,
        )
        if holdout_status in {"RUN", "FORCED_RERUN"}:
            log_trial_row(
                run_kind="E5_HOLDOUT",
                run_id=f"holdout_{market}_{strategy_type}",
                market=market,
                strategy=strategy_type,
                pipeline="v1_1",
                period=f"{split_mode}:holdout(f{holdout_fold})",
                flags=[f"min_score={e4_report.recommended_min_board_score}", f"status={holdout_status}"],
                params=params,
                summary=e5_summary,
                notes=f"e5_passed={e5_check_dict.get('passed')};reasons={'|'.join(e5_check_dict.get('reasons', [])) or 'OK'}",
                trials_path=trials_path,
            )

    now_iso = datetime.now(timezone.utc).isoformat()
    return {
        "market": market,
        "strategy_type": strategy_type,
        "strategy_version": strategy_version,
        "split_mode": split_mode,
        "n_total": len(folded),
        "n_validation": len(val_df),
        "n_oos": len(oos_df),
        "n_holdout": len(holdout_df),
        "fill_rate_by_entry_style": fill_report,
        "e2_features": [asdict(r) for r in e2_results],
        "e3_weights": e3_weights,
        "e3_used_fallback_weights": used_fallback_weights,
        "e3_walk_forward_log": wf_log,
        "e4_report": asdict(e4_report),
        "e4_current_weights_report": asdict(e4_current),
        "holdout_status": holdout_status,
        "holdout_lock_path": str(lock_p),
        "e5_summary": e5_summary,
        "e5_release_check": e5_check_dict,
        # Web lookup uses signal.tech_score (CURRENT weights) -> upload buckets of tech_score, not E3 score.
        "calibration_rows": [
            {
                "market": market,
                "strategy_type": strategy_type,
                "strategy_version": strategy_version,
                "score_low": b.score_low,
                "score_high": b.score_high,
                "n": b.n,
                "tp1_first_rate": b.tp1_first_rate,
                "expectancy_r": b.expectancy_r,
                "computed_at": now_iso,
            }
            for b in live_buckets
        ],
    }


def _print_e4(title: str, e4: dict[str, Any]) -> None:
    print(f"\n--- {title} ---")
    print(f"  1) IC > 0 per fold   : {e4['score_ic_positive_ratio']*100:.1f}% folds={e4['score_ic_per_fold']} "
          f"({'PASS' if e4['consistency_passed'] else 'FAIL'})")
    print(f"  2) Bucket monotonic  : violations={e4['monotonicity_violations']} max_drop={e4['max_violation_pp']:.2f}pp "
          f"({'PASS' if e4['monotonicity_passed'] else 'FAIL'})")
    for b in e4["buckets"]:
        print(f"       [{b['score_low']:5.1f} - {b['score_high']:5.1f}] n={b['n']:4d} | "
              f"TP1-first={b['tp1_first_rate']:5.2f}% | Exp={b['expectancy_r']:+.4f}R")
    print(f"  3) Brier (past-only) : cal={e4['brier_calibrated']:.5f} vs base={e4['brier_base_rate']:.5f} "
          f"({'PASS' if e4['brier_passed'] else 'FAIL'})")
    print(f"  4) Saran min_board_score: {e4['recommended_min_board_score']:.1f}")
    print(f"  => {'PASS' if e4['all_passed'] else 'FAIL'}")


def _print_report(res: dict[str, Any]) -> None:
    print(f"\n=== Tahap C Calibration Report ({res['market'].upper()} | {res['strategy_type']} | {res['strategy_version']}) ===")
    print(f"Split: {res['split_mode']} | filled={res['n_total']} | val={res['n_validation']} | "
          f"walk-forward OOS={res['n_oos']} | holdout={res['n_holdout']} ({res['holdout_status']})")
    if res["market"] == "idx":
        print(IDX_SURVIVORSHIP_WARNING)

    if res.get("fill_rate_by_entry_style"):
        print("\n--- Fill rate per entry_style (semua sinyal, termasuk NO_FILL) ---")
        for r in res["fill_rate_by_entry_style"]:
            print(f"  {r['entry_style']:16s} sinyal={r['n_signals']:5d} terisi={r['n_filled']:5d} ({r['fill_rate_pct']:.1f}%)")

    print("\n--- E2: Top Feature IC (Validation Folds, deskriptif) ---")
    for r in res["e2_features"][:14]:
        tag = "PASS" if r["passed"] else "drop"
        print(f"  [{tag:4s}] {r['feature']:22s} mean_ic={r['mean_ic']:+.4f} "
              f"icir={r['icir']:+.3f} sign={r['sign_consistency']*100:5.1f}% (folds={r['n_folds']})")

    print("\n--- E3: Kandidat bobot ICIR (dari semua fold validasi) ---")
    print(f"  fallback_prior={res['e3_used_fallback_weights']}  (JANGAN dipakai kalau E4 walk-forward FAIL)")
    for k, v in res["e3_weights"].items():
        print(f"    {k:16s}: {v:.4f}")
    for lg in res.get("e3_walk_forward_log", []):
        top = ", ".join(f"{k}={v:.2f}" for k, v in sorted(lg["weights"].items(), key=lambda kv: -kv[1]) if v > 0)
        print(f"    fold {lg['test_fold']} <- train {lg['train_folds']}: {top or '-'}")

    _print_e4("E4 WALK-FORWARD: skor bobot E3 (bobot dari fold lalu, diuji di fold berikut)", res["e4_report"])
    _print_e4("E4 PEMBANDING: skor bobot LIVE sekarang (tech_score) di baris OOS yang sama", res["e4_current_weights_report"])

    e5s = res["e5_summary"]
    e5c = res["e5_release_check"]
    print(f"\n--- E5: Sealed Holdout [{res['holdout_status']}] ---")
    if res["holdout_status"] == "SEALED":
        print("  Holdout belum dibuka. Buka SEKALI saja dengan --run-holdout setelah E4 walk-forward PASS.")
    else:
        print(f"  n={e5s['n_filled']} | TP1-first={e5s['tp1_first_rate']:.2f}% (base={e5c.get('baseline_tp1_first_rate', 0):.2f}%) | "
              f"Exp={e5s['expectancy_r']:+.4f}R | PF={e5s['profit_factor']:.3f} | MaxDD={e5s['max_drawdown_r']:.2f}R")
        print(f"  => E5 Release Gate (v1.2.0): {'PASS' if e5c.get('passed') else 'FAIL'}")
        for reason in e5c.get("reasons", []):
            print(f"     - {reason}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Tahap C E2-E5 Calibration (walk-forward) & Holdout CLI")
    parser.add_argument("--csv", required=True, help="Path to E1 research dataset CSV")
    parser.add_argument("--market", choices=["crypto", "idx"], default=None)
    parser.add_argument("--strategy", default=None)
    parser.add_argument("--baseline-tp1", type=float, default=25.0, help="Random baseline TP1-first %")
    parser.add_argument("--min-bucket-n", type=int, default=30)
    parser.add_argument("--out-json", default=None, help="Optional JSON report output path")
    parser.add_argument("--run-holdout", action="store_true", help="Buka sealed holdout E5 (sekali per versi)")
    parser.add_argument("--force-holdout", action="store_true", help="Paksa buka ulang holdout (dicatat di trials.csv)")
    parser.add_argument("--upload-calibration", action="store_true",
                        help="Upsert bucket tech_score (bobot live) ke Supabase score_calibration")
    args = parser.parse_args()

    load_env()
    params = load_strategy_params()
    df = pd.read_csv(args.csv)
    market = args.market or str(df["market"].iloc[0])
    strategy = args.strategy or str(df["strategy_type"].iloc[0])
    yaml_version = str(params.get("strategy_version", "unknown"))
    ds_versions = sorted(set(df["strategy_version"].dropna().astype(str))) if "strategy_version" in df.columns else []
    if len(ds_versions) > 1:
        raise SystemExit(f"Dataset berisi beberapa strategy_version {ds_versions} — bangun ulang dataset.")
    strategy_version = ds_versions[0] if ds_versions else yaml_version
    if not ds_versions:
        print(f"[!] Dataset lama tanpa kolom strategy_version -> dianggap {yaml_version}. Sebaiknya bangun ulang dataset.")

    res = run_calibration_pipeline(
        df,
        market=market,
        strategy_type=strategy,
        strategy_version=strategy_version,
        params=params,
        baseline_tp1_first_rate=args.baseline_tp1,
        min_bucket_n=args.min_bucket_n,
        run_holdout=args.run_holdout,
        force_holdout=args.force_holdout,
    )
    _print_report(res)

    if args.out_json:
        out_p = Path(args.out_json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
        print(f"\nSaved JSON report -> {out_p}")

    if args.upload_calibration and res["calibration_rows"]:
        if strategy_version != yaml_version:
            raise SystemExit(f"Upload ditolak: dataset {strategy_version} != strategy_params.yaml {yaml_version}.")
        from engine.storage.supabase_repo import SupabaseRepo

        repo = SupabaseRepo()
        count = repo.upsert_score_calibration(res["calibration_rows"])
        print(f"Uploaded {count} calibration bucket rows ({strategy_version}) to public.score_calibration.")


if __name__ == "__main__":
    main()
