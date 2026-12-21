"""
Walk-forward evidence-filter study (Tahap C follow-up).

For each candidate filter (fees_r max, headroom_r min, adx_setup min, sr_touches max) the threshold is
CHOSEN on past folds only and then APPLIED to the next fold. A filter is recommended only when it
improves out-of-sample expectancy (R after fees) in most folds without throwing away too many trades.

Usage (Local Runner, after build_dataset):
  python -m engine.research.filter_study --csv engine/data/research/dataset_crypto_intraday.csv
  python -m engine.research.filter_study --csv engine/data/research/dataset_idx_swing.csv --min-keep 0.4

Never touches the sealed holdout fold.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from engine.research.calibrate_v12 import IDX_SURVIVORSHIP_WARNING, _resolved_mask, assign_time_folds

# feature column, direction ("max" keeps rows <= threshold, "min" keeps rows >= threshold), YAML key
FILTER_SPECS: list[tuple[str, str, str]] = [
    ("fees_r", "max", "{market}_max_fees_r"),
    ("headroom_r", "min", "min_headroom_r"),
    ("adx_setup", "min", "min_adx_setup"),
    ("sr_touches", "max", "max_sr_touches"),
]


@dataclass(frozen=True)
class FilterStudyResult:
    feature: str
    direction: str
    yaml_key: str
    oos_folds: int
    folds_improved: int
    thresholds_per_fold: list[float | None]
    oos_n_base: int
    oos_n_kept: int
    keep_ratio: float
    oos_exp_base: float
    oos_exp_filtered: float
    oos_tp1_base: float
    oos_tp1_filtered: float
    recommended: bool
    recommended_threshold: float | None


def _keep_mask(values: pd.Series, direction: str, thr: float) -> pd.Series:
    v = pd.to_numeric(values, errors="coerce")
    if direction == "max":
        return v.isna() | (v <= thr)
    # headroom_r NaN = no opposing level (unlimited room) -> keep
    return v.isna() | (v >= thr)


def _candidate_thresholds(values: pd.Series) -> list[float]:
    v = pd.to_numeric(values, errors="coerce").dropna()
    if v.empty:
        return []
    qs = np.unique(np.round(np.quantile(v, np.linspace(0.1, 0.9, 9)), 4))
    return [float(q) for q in qs]


def choose_threshold(train: pd.DataFrame, feature: str, direction: str, *, min_keep: float, min_n: int) -> float | None:
    """Threshold maximizing train expectancy subject to keeping >= min_keep of rows and >= min_n rows."""
    if feature not in train.columns or len(train) < min_n:
        return None
    base_exp = float(train["realized_r"].mean())
    best_thr: float | None = None
    best_exp = base_exp
    for thr in _candidate_thresholds(train[feature]):
        keep = _keep_mask(train[feature], direction, thr)
        kept = train[keep]
        if len(kept) < max(min_n, int(np.ceil(min_keep * len(train)))):
            continue
        exp = float(kept["realized_r"].mean())
        if exp > best_exp + 1e-9:
            best_exp, best_thr = exp, thr
    return best_thr


def study_filter(
    val_df: pd.DataFrame,
    val_folds: list[int],
    feature: str,
    direction: str,
    yaml_key: str,
    *,
    min_keep: float = 0.3,
    min_n: int = 30,
    min_fold_improve_ratio: float = 0.7,
    min_gain_r: float = 0.05,
) -> FilterStudyResult:
    ordered = sorted(val_folds)
    thrs: list[float | None] = []
    base_parts: list[pd.DataFrame] = []
    kept_parts: list[pd.DataFrame] = []
    improved = 0
    used_folds = 0
    for pos, fid in enumerate(ordered):
        if pos == 0:
            continue
        train = val_df[val_df["fold_id"].isin(ordered[:pos])]
        test = val_df[val_df["fold_id"] == fid]
        if test.empty:
            continue
        thr = choose_threshold(train, feature, direction, min_keep=min_keep, min_n=min_n)
        thrs.append(thr)
        used_folds += 1
        base_parts.append(test)
        kept = test if thr is None else test[_keep_mask(test[feature], direction, thr)]
        kept_parts.append(kept)
        if thr is not None and len(kept) > 0 and float(kept["realized_r"].mean()) > float(test["realized_r"].mean()):
            improved += 1

    base = pd.concat(base_parts, ignore_index=True) if base_parts else val_df.iloc[0:0]
    kept_all = pd.concat(kept_parts, ignore_index=True) if kept_parts else val_df.iloc[0:0]

    def _exp(d: pd.DataFrame) -> float:
        return round(float(d["realized_r"].mean()), 4) if len(d) else 0.0

    def _tp1(d: pd.DataFrame) -> float:
        return round(float(d["label_tp1_first"].mean() * 100.0), 2) if len(d) else 0.0

    keep_ratio = (len(kept_all) / len(base)) if len(base) else 0.0
    active = [t for t in thrs if t is not None]
    # Gain must beat noise: >= min_gain_r AND >= one standard error of the filtered mean.
    se = float(kept_all["realized_r"].std(ddof=1) / np.sqrt(len(kept_all))) if len(kept_all) > 1 else float("inf")
    gain = _exp(kept_all) - _exp(base)
    recommended = (
        used_folds >= 2
        and len(active) == used_folds
        and improved / used_folds >= min_fold_improve_ratio
        and gain >= max(min_gain_r, se)
        and keep_ratio >= min_keep
        and len(kept_all) >= min_n
    )
    rec_thr = None
    if recommended:
        # deploy threshold: re-choose on ALL validation folds (holdout untouched)
        rec_thr = choose_threshold(val_df, feature, direction, min_keep=min_keep, min_n=min_n)
        recommended = rec_thr is not None
    return FilterStudyResult(
        feature=feature,
        direction=direction,
        yaml_key=yaml_key,
        oos_folds=used_folds,
        folds_improved=improved,
        thresholds_per_fold=thrs,
        oos_n_base=len(base),
        oos_n_kept=len(kept_all),
        keep_ratio=round(keep_ratio, 4),
        oos_exp_base=_exp(base),
        oos_exp_filtered=_exp(kept_all),
        oos_tp1_base=_tp1(base),
        oos_tp1_filtered=_tp1(kept_all),
        recommended=recommended,
        recommended_threshold=rec_thr,
    )


def run_filter_study(df: pd.DataFrame, *, market: str, min_keep: float = 0.3, min_n: int = 30) -> dict[str, Any]:
    df = df[_resolved_mask(df)].copy()
    folded, val_folds, holdout_fold, split_mode = assign_time_folds(df, market=market)
    val_df = folded[folded["fold_id"].isin(val_folds)].copy()
    results: list[FilterStudyResult] = []
    for feat, direction, key in FILTER_SPECS:
        if feat not in val_df.columns:
            continue
        if feat == "fees_r" and market != "crypto":
            key = "idx_max_fees_r"
        results.append(
            study_filter(val_df, val_folds, feat, direction, key.format(market=market), min_keep=min_keep, min_n=min_n)
        )
    yaml_lines = [f"  {r.yaml_key}: {r.recommended_threshold}" for r in results if r.recommended]
    return {
        "market": market,
        "split_mode": split_mode,
        "n_filled": len(folded),
        "n_validation": len(val_df),
        "holdout_fold_untouched": int(holdout_fold),
        "results": [asdict(r) for r in results],
        "yaml_suggestion": (["evidence_filters:", "  enabled: true", *yaml_lines] if yaml_lines else []),
    }


def _print(res: dict[str, Any]) -> None:
    print(f"\n=== Filter Study walk-forward ({res['market'].upper()}) ===")
    print(f"Split: {res['split_mode']} | filled={res['n_filled']} | val={res['n_validation']} | holdout tidak disentuh")
    if res["market"] == "idx":
        print(IDX_SURVIVORSHIP_WARNING)
    print(f"{'fitur':12s} {'arah':4s} {'fold+':>6s} {'keep':>6s} {'Exp base':>9s} {'Exp filt':>9s} {'TP1 base':>9s} {'TP1 filt':>9s}  saran")
    for r in res["results"]:
        rec = f"YA -> {r['recommended_threshold']}" if r["recommended"] else "tidak"
        print(
            f"{r['feature']:12s} {r['direction']:4s} {r['folds_improved']:>2d}/{r['oos_folds']:<3d} "
            f"{r['keep_ratio']*100:5.1f}% {r['oos_exp_base']:+9.4f} {r['oos_exp_filtered']:+9.4f} "
            f"{r['oos_tp1_base']:8.2f}% {r['oos_tp1_filtered']:8.2f}%  {rec}"
        )
        print(f"{'':12s} threshold per fold (dipilih dari fold sebelumnya): {r['thresholds_per_fold']}")
    if res["yaml_suggestion"]:
        print("\nCatatan: tiap filter diuji SENDIRI. Kalau menyalakan >1 filter, rerun backtest/kalibrasi dulu.")
        print("Saran strategy_params.yaml (filter yang lolos walk-forward):")
        print("\n".join(res["yaml_suggestion"]))
    else:
        print("\nTidak ada filter yang lolos walk-forward -> biarkan evidence_filters.enabled: false.")


def main() -> None:
    p = argparse.ArgumentParser(description="Walk-forward evidence filter study")
    p.add_argument("--csv", required=True)
    p.add_argument("--market", choices=["crypto", "idx"], default=None)
    p.add_argument("--min-keep", type=float, default=0.3, help="Minimal porsi trade yang dipertahankan (0-1)")
    p.add_argument("--min-n", type=int, default=30)
    p.add_argument("--out-json", default=None)
    args = p.parse_args()
    df = pd.read_csv(args.csv)
    market = args.market or str(df["market"].iloc[0])
    res = run_filter_study(df, market=market, min_keep=args.min_keep, min_n=args.min_n)
    _print(res)
    if args.out_json:
        Path(args.out_json).write_text(json.dumps(res, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
