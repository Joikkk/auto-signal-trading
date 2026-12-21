"""
Report for S/R Reaction research datasets (sr_<package>.csv).

  python -m engine.research.sr_report                    # all packages found
  python -m engine.research.sr_report --package intraday_5m --detail

Numbers are per entry mode (market vs limit). "Akhir 25%" = the last quarter of the period, never used
to pick filters: use it as the honest check. "BE+1R" = same trades with the stop moved to break-even
after +1R.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from engine.research.build_dataset import DEFAULT_DATASET_DIR

RESOLVED = {"SL", "TP1_BE", "TP2_BE", "TP3", "TIMEOUT", "BE_EARLY", "TRAIL"}
VARIANTS = {"realized_r": "outcome", "realized_r_be1r": "outcome_be1r", "realized_r_trail": "outcome_trail"}


def stats(df: pd.DataFrame, col: str = "realized_r") -> dict[str, float]:
    out_col = VARIANTS.get(col, "outcome")
    if col not in df.columns or out_col not in df.columns:
        return {"n": 0}
    f = df[df["filled"] == 1]
    f = f[f[out_col].isin(RESOLVED)]
    if f.empty:
        return {"n": 0}
    f = f.sort_values("signal_ts_ms")
    r = f[col].to_numpy(dtype=float)
    span_m = max(1.0, (f["signal_ts_ms"].max() - f["signal_ts_ms"].min()) / 1000 / 86400 / 30.44)
    cum = np.cumsum(r)
    dd = float(np.max(np.maximum.accumulate(np.concatenate([[0.0], cum]))[1:] - cum))
    monthly = f.assign(m=pd.to_datetime(f["signal_ts_ms"], unit="ms").dt.to_period("M")).groupby("m")[col].sum()
    wins, losses = r[r > 0].sum(), -r[r < 0].sum()
    return {
        "n": len(r),
        "per_bln": round(len(r) / span_m, 1),
        "win%": round(float(np.mean(r > 0)) * 100, 1),
        "tp1%": round(float(f["label_tp1_first"].mean()) * 100, 1),
        "avgR": round(float(r.mean()), 3),
        "PF": round(float(wins / losses), 2) if losses > 0 else 99.0,
        "totalR": round(float(r.sum()), 1),
        "R/bln": round(float(r.sum()) / span_m, 2),
        "maxDD": round(dd, 1),
        "bln+%": round(float((monthly > 0).mean()) * 100, 0),
        "fees_r": round(float(f["fees_r"].mean()), 3),
        "_col": col,
    }


def split_stats(df: pd.DataFrame, col: str = "realized_r") -> tuple[dict, dict]:
    if df.empty:
        return {"n": 0}, {"n": 0}
    cut = df["signal_ts_ms"].quantile(0.75)
    return stats(df[df["signal_ts_ms"] <= cut], col), stats(df[df["signal_ts_ms"] > cut], col)


def trend_subsets(g: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Direction filters compared on the same trades (EMA 20/50 vs market structure on the bias TF)."""
    out = {"semua": g}
    if "alignment" in g.columns:
        out["EMA searah"] = g[g["alignment"] == "with"]
        out["EMA bukan-lawan"] = g[g["alignment"] != "counter"]
    if "struct_alignment" in g.columns and g["struct_alignment"].notna().any():
        out["Struktur searah"] = g[g["struct_alignment"] == "with"]
        out["Struktur searah+awal"] = g[g["struct_alignment"].isin(["with", "early"])]
        out["Struktur awal (ChoCH)"] = g[g["struct_alignment"] == "early"]
        out["EMA+Struktur searah"] = g[(g["alignment"] == "with") & (g["struct_alignment"].isin(["with", "early"]))]
        out["Melawan keduanya"] = g[(g["alignment"] == "counter") & (g["struct_alignment"] == "counter")]
    if "supertrend_align" in g.columns and g["supertrend_align"].notna().any():
        out["Supertrend searah"] = g[g["supertrend_align"] == "with"]
        out["Warna candle searah"] = g[g["internal_align"] == "with"]
        out["OB utuh (wick tdk tembus)"] = g[g["ob_wicked"] == 0]
    return out


def fmt(s: dict) -> str:
    if not s.get("n"):
        return "n=0"
    return (
        f"n={s['n']:>4} {s['per_bln']:>5}/bln win={s['win%']:>5}% TP1={s['tp1%']:>5}% "
        f"avg={s['avgR']:+.3f}R PF={s['PF']:>5} total={s['totalR']:+7.1f}R ({s['R/bln']:+.2f}/bln) "
        f"DD={s['maxDD']:>5}R bln+={s['bln+%']:>3.0f}% fee={s['fees_r']}"
    )


def breakdown(df: pd.DataFrame, col: str, bins: list[float] | None = None) -> None:
    work = df.copy()
    key = col
    if bins is not None:
        work["_b"] = pd.cut(pd.to_numeric(work[col], errors="coerce"), bins)
        key = "_b"
    print(f"    -- per {col}")
    for k, g in work.groupby(key, observed=True):
        s = stats(g)
        if s.get("n", 0) >= 10:
            print(f"      {str(k):<22} {fmt(s)}")


def report(path: Path, detail: bool) -> list[tuple[str, str, dict, dict, dict, dict]]:
    df = pd.read_csv(path)
    name = path.stem.replace("sr_", "", 1)
    out = []
    if df.empty:
        print(f"\n=== {name}: kosong ===")
        return out
    span = (df["signal_ts_ms"].max() - df["signal_ts_ms"].min()) / 1000 / 86400 / 30.44
    print(f"\n=== {name} | {df['symbol'].nunique()} koin | {span:.0f} bulan ===")
    for mode, g in df.groupby("entry_mode"):
        fill = g["filled"].mean() * 100
        s_all = stats(g)
        s_be = stats(g, "realized_r_be1r")
        early, late = split_stats(g)
        s_tr = stats(g, "realized_r_trail")
        tr_early, tr_late = split_stats(g, "realized_r_trail")
        print(f"  [{mode:<6}] fill={fill:5.1f}%  {fmt(s_all)}")
        print(f"           BE+1R      {fmt(s_be)}")
        print(f"           TRAILING   {fmt(s_tr)}")
        print(f"           awal 75%   {fmt(early)}")
        print(f"           akhir 25%  {fmt(late)}")
        print(f"           TRAIL akhir25% {fmt(tr_late)}")
        print("    -- filter arah (TP tetap | trailing)")
        for lab, sub_df in trend_subsets(g).items():
            a, b = stats(sub_df), stats(sub_df, "realized_r_trail")
            if a.get("n", 0) >= 10:
                print(f"      {lab:<22} n={a['n']:>5} TP: avg={a['avgR']:+.3f} PF={a['PF']:>5} | "
                      f"TRAIL: avg={b.get('avgR', 0):+.3f} PF={b.get('PF', 0):>5} R/bln={b.get('R/bln', 0):+.2f}")
        out.append((name, str(mode), s_all, s_be, early, late, s_tr, tr_late))
        if detail:
            for col in ("zone_source", "confluence", "alignment", "struct_alignment", "pattern", "direction", "zone_fresh", "htf_zone"):
                breakdown(g, col)
            if "ob_kind" in g.columns and g["ob_kind"].notna().any():
                for col in ("ob_kind", "ob_tag", "ob_wicked", "supertrend_align", "internal_align"):
                    breakdown(g, col)
                breakdown(g, "bars_since_touch", [-1, 3, 12, 24, 48])
            breakdown(g, "zone_touches", [-1, 0, 1, 2, 3, 99])
            breakdown(g, "sl_loc_atr", [0, 0.6, 0.8, 1.0, 1.5, 3])
            breakdown(g, "room_r", [0, 1.5, 2.5, 4, 100])
            breakdown(g, "fees_r", [0, 0.1, 0.15, 0.2, 1])
    return out


def main() -> None:
    p = argparse.ArgumentParser(description="S/R Reaction package report")
    p.add_argument("--package", default="", help="Only this package (default: every sr_*.csv)")
    p.add_argument("--dir", default="")
    p.add_argument("--detail", action="store_true", help="Breakdowns per zone source, pattern, trend, ...")
    args = p.parse_args()
    base = Path(args.dir) if args.dir else DEFAULT_DATASET_DIR
    files = [base / f"sr_{args.package}.csv"] if args.package else sorted(base.glob("sr_*.csv"))
    files = [f for f in files if f.exists()]
    if not files:
        raise SystemExit(f"Tidak ada file sr_*.csv di {base}. Jalankan build_sr_dataset dulu.")
    rows = []
    for f in files:
        rows += report(f, args.detail)
    print("\n=== RINGKASAN (urut hasil terbaik antara TP tetap dan trailing) ===")
    rows.sort(key=lambda x: max(x[2].get("avgR", -9), x[6].get("avgR", -9)), reverse=True)
    for name, mode, s, be, early, late, tr, tr_late in rows:
        if not s.get("n"):
            continue
        print(
            f"  {name:<14} {mode:<6} n={s['n']:>5} {s['per_bln']:>6}/bln | TP: avg={s['avgR']:+.3f} PF={s['PF']:>5} "
            f"akhir={late.get('avgR', 0):+.3f} | TRAIL: avg={tr.get('avgR', 0):+.3f} PF={tr.get('PF', 0):>5} "
            f"R/bln={tr.get('R/bln', 0):+.2f} DD={tr.get('maxDD', 0)}R akhir={tr_late.get('avgR', 0):+.3f}"
        )
    print("\nCatatan: R/bln dihitung dari koin yang diuji di riset (live memindai lebih banyak koin).")


if __name__ == "__main__":
    main()
