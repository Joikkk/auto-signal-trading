"""
Section 7 (U1–U5) Ablation, Decision Rule, and Holdout Verification CLI for v1.1.

Usage (Local Runner with real market data):
  python -m engine.research.ablation_v11 --market crypto --symbols BTCUSDT,ETHUSDT,SOLUSDT --strategy intraday
  python -m engine.research.ablation_v11 --market idx --symbols BBCA.JK,BBRI.JK,BMRI.JK --strategy swing
  python -m engine.research.ablation_v11 --synthetic --market crypto --strategy intraday
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from engine.backtest.cli import (
    apply_flag_overrides,
    run_multi_symbol_backtest,
)
from engine.config_loader import load_env, load_strategy_params
from engine.providers.base import Candle
from engine.research.random_baseline import run_random_baseline_on_candles
from engine.research.trials_log import log_trial_row


# U2: Exact ablation matrix from docs/PLAN_V1.1.md §7
ABLATION_RUNS: list[tuple[str, str, list[str]]] = [
    ("full", "v1_1", []),
    ("a", "v1_1", ["zone.min_confluence=1"]),
    ("b", "v1_1", ["ob.require_fresh=false"]),
    ("c_engulf", "v1_1", ["trigger.type=engulfing"]),
    ("c_bph", "v1_1", ["trigger.type=break_prev_high"]),
    ("d", "v1_1", ["anti_chase.enabled=false"]),
    ("e", "v1_1", ["entry.mode=zone_limit"]),
    ("f", "v1_1", ["sl.include_fib_invalidation=true"]),
    ("g", "v1_1", ["tp.dynamic_enabled=false"]),
    ("h_half_r", "v1_1", ["management.after_tp1=minus_half_r"]),
    ("h_struct", "v1_1", ["management.after_tp1=structure"]),
    ("h_none", "v1_1", ["management.after_tp1=none"]),
    ("i", "v1_1", ["strategies.breakout.entry_mode=close"]),
    ("j_v2", "v1_1", ["vetoes.overextended.enabled=false"]),
    ("j_v4", "v1_1", ["crypto_funding.veto_enabled=false"]),
    ("j_v5", "v1_1", ["regime.btc_brake_enabled=false"]),
    ("j_v6", "v1_1", ["regime.ihsg_brake_enabled=false"]),
    ("j_v7", "v1_1", ["vetoes.idx_daily_spike.enabled=false"]),
    ("j_v8", "v1_1", ["vetoes.breakout_min_adx.enabled=false"]),
    ("k", "v1_1", ["correlation.enabled=false"]),
    ("l", "v1_0", []),
]


@dataclass(frozen=True)
class ReleaseCheck:
    passed: bool
    market: str
    n_filled: int
    min_trades: int
    expectancy_r: float
    tp1_first_rate: float
    baseline_tp1_first_rate: float
    profit_factor: float
    reasons: list[str]


def evaluate_u4_decision(
    full_summary: dict[str, Any],
    ablated_summary: dict[str, Any],
    min_sample: int = 30,
) -> str:
    """
    U4 decision rule:
    - If ablated or full n_filled < 30 -> INCONCLUSIVE.
    - Keep component if disabling it lowers expectancy OR raises max drawdown without raising expectancy.
    """
    n_full = int(full_summary.get("n_filled", 0))
    n_abl = int(ablated_summary.get("n_filled", 0))
    if n_full < min_sample or n_abl < min_sample:
        return "INCONCLUSIVE (n < 30)"

    exp_full = float(full_summary.get("expectancy_r", 0.0))
    exp_abl = float(ablated_summary.get("expectancy_r", 0.0))
    dd_full = float(full_summary.get("max_drawdown_r", 0.0))
    dd_abl = float(ablated_summary.get("max_drawdown_r", 0.0))

    if exp_abl < exp_full - 1e-6:
        return "KEEP (disabling lowers expectancy)"
    if dd_abl > dd_full + 1e-6 and exp_abl <= exp_full + 1e-6:
        return "KEEP (disabling raises drawdown)"
    return "DROP_OR_REVISE (no benefit on validation)"


def evaluate_u5_release_criteria(
    *,
    market: str,
    holdout_summary: dict[str, Any],
    baseline_summary: dict[str, Any],
) -> ReleaseCheck:
    """U5 release gate for v1.1.0 (PLAN_V1.1 §7)."""
    min_trades = 100 if market == "crypto" else 50
    n_filled = int(holdout_summary.get("n_filled", 0))
    exp_r = float(holdout_summary.get("expectancy_r", 0.0))
    tp1_rate = float(holdout_summary.get("tp1_first_rate", 0.0))
    base_tp1 = float(baseline_summary.get("tp1_first_rate", 0.0))
    pf = float(holdout_summary.get("profit_factor", 0.0))

    reasons: list[str] = []
    if n_filled < min_trades:
        reasons.append(f"n_filled={n_filled} < {min_trades}")
    if exp_r <= 0.0:
        reasons.append(f"expectancy_r={exp_r:.4f} <= 0")
    if tp1_rate < base_tp1 + 5.0:
        reasons.append(f"tp1_first_rate={tp1_rate:.2f}% < baseline+5pp ({base_tp1 + 5.0:.2f}%)")
    if pf < 1.1:
        reasons.append(f"profit_factor={pf:.2f} < 1.10")

    return ReleaseCheck(
        passed=(len(reasons) == 0),
        market=market,
        n_filled=n_filled,
        min_trades=min_trades,
        expectancy_r=exp_r,
        tp1_first_rate=tp1_rate,
        baseline_tp1_first_rate=base_tp1,
        profit_factor=pf,
        reasons=reasons,
    )


def generate_synthetic_candles(
    n_bars: int = 350, step_ms: int = 3_600_000, seed: int = 42, start_price: float = 100.0
) -> list[Candle]:
    """Generates deterministic multi-wave OHLCV series for offline U1–U5 pipeline verification."""
    rng = np.random.default_rng(seed)
    ts0 = 1_700_000_000_000
    price = start_price
    candles: list[Candle] = []
    for i in range(n_bars):
        wave = 0.004 * np.sin(i / 14.0) + 0.0015 * np.cos(i / 35.0)
        shock = float(rng.normal(0.0, 0.012))
        ret = wave + shock
        o = price
        c = max(1.0, o * (1.0 + ret))
        hi = max(o, c) * (1.0 + abs(float(rng.normal(0.0, 0.005))))
        lo = max(0.5, min(o, c) * (1.0 - abs(float(rng.normal(0.0, 0.005)))))
        vol = float(1000.0 * (1.0 + abs(ret) * 40.0 + rng.uniform(0.0, 0.6)))
        candles.append(Candle(ts0 + i * step_ms, round(o, 4), round(hi, 4), round(lo, 4), round(c, 4), round(vol, 2)))
        price = c
    return candles


def run_ablation_suite(
    *,
    market: str,
    strategy_type: str,
    symbol_data: dict[str, dict[str, Any]],
    params: dict[str, Any],
    period_label: str = "validation",
    trials_path: Path | None = None,
    regime_candles: list[Candle] | None = None,
    regime_tf: str | None = None,
    run_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Runs U1 (random baseline) + U2 (ablation matrix) + U3/U4 reporting and logs all runs to D3 trials.csv."""
    # U1: Random baseline aggregated across all symbols
    all_base_outcomes = []
    for sym, cfg in symbol_data.items():
        exec_list = cfg.get("exec_candles") or cfg.get("candles") or []
        b_outcomes, _ = run_random_baseline_on_candles(
            market=market,
            symbol=sym,
            strategy_type=strategy_type,
            candles=exec_list,
            params=params,
            tick_size=cfg.get("tick_size"),
            n_samples=150,
            seed=42,
        )
        all_base_outcomes.extend(row[3] for row in b_outcomes)

    from engine.backtest.cli import summarize_backtest_outcomes
    exec_tf = str(params["strategies"][strategy_type]["crypto_tf" if market == "crypto" else "idx_tf"]["exec"])
    baseline_summary = summarize_backtest_outcomes(all_base_outcomes, exec_tf=exec_tf)
    log_trial_row(
        run_kind="baseline_u1",
        run_id="random_baseline",
        market=market,
        strategy=strategy_type,
        pipeline="v1_1",
        period=period_label,
        flags=[],
        params=params,
        summary=baseline_summary,
        notes="U1 M5 random baseline",
        trials_path=trials_path,
    )

    # U2: Run ablation matrix (skip market/strategy-irrelevant runs to save time)
    import time

    def _is_relevant(rid: str) -> bool:
        if market == "crypto" and rid in {"j_v6", "j_v7"}:
            return False
        if market == "idx" and rid in {"j_v4", "j_v5", "k"}:
            return False
        if strategy_type != "breakout" and rid in {"i", "j_v8"}:
            return False
        return True

    selected = [
        r for r in ABLATION_RUNS
        if (run_ids is not None and r[0] in run_ids) or (run_ids is None and _is_relevant(r[0]))
    ]
    total_runs = len(selected)
    print(
        f"[U1] baseline selesai: n={baseline_summary['n_signals']} fill={baseline_summary['n_filled']} "
        f"TP1={baseline_summary['tp1_first_rate']:.2f}% Exp={baseline_summary['expectancy_r']:+.4f}R",
        flush=True,
    )
    run_summaries: dict[str, dict[str, Any]] = {}
    for idx, (run_id, pipe, flags) in enumerate(selected, start=1):
        t0 = time.monotonic()
        run_params = apply_flag_overrides(params, flags) if flags else params
        _, summary = run_multi_symbol_backtest(
            market=market,
            strategy_type=strategy_type,
            symbols_data=symbol_data,
            params=run_params,
            mode="technical",
            pipeline=pipe,
            regime_candles=regime_candles,
            regime_tf=regime_tf or ("1d" if market == "idx" or strategy_type == "swing" else "4h"),
        )
        dt = time.monotonic() - t0
        run_summaries[run_id] = summary
        print(
            f"[U2 {idx}/{total_runs}] {run_id:<10} n={int(summary.get('n_signals', 0)):>3} "
            f"fill={int(summary.get('n_filled', 0)):>3} TP1={float(summary.get('tp1_first_rate', 0.0)):>5.1f}% "
            f"Exp={float(summary.get('expectancy_r', 0.0)):>+7.4f}R ({dt:.1f}s)",
            flush=True,
        )
        log_trial_row(
            run_kind="ablation_u2",
            run_id=run_id,
            market=market,
            strategy=strategy_type,
            pipeline=pipe,
            period=period_label,
            flags=flags,
            params=run_params,
            summary=summary,
            trials_path=trials_path,
        )

    # U4: Evaluate decisions vs `full`
    full_sum = run_summaries.get("full", {})
    decisions = {
        rid: evaluate_u4_decision(full_sum, s)
        for rid, s in run_summaries.items()
        if rid != "full"
    }

    return {
        "market": market,
        "strategy": strategy_type,
        "baseline": baseline_summary,
        "runs": run_summaries,
        "decisions": decisions,
        "idx_survivorship_warning": (
            "PERINGATAN SURVIVORSHIP [IDX]: idx_tickers.txt hanya berisi saham yang masih tercatat saat ini, "
            "sehingga hasil historis cenderung overestimate."
            if market == "idx"
            else None
        ),
    }


def format_u3_report(report: dict[str, Any]) -> str:
    lines = [
        f"=== U3 Ablation Report: {report['market'].upper()} | {report['strategy']} ===",
    ]
    if report.get("idx_survivorship_warning"):
        lines.append(f"NOTE: {report['idx_survivorship_warning']}")
    b = report["baseline"]
    lines.append(
        f"BASELINE (U1): n={b['n_signals']} fill={b['n_filled']} "
        f"TP1-first={b['tp1_first_rate']:.2f}% Exp={b['expectancy_r']:+.4f}R PF={b['profit_factor']:.2f}"
    )
    lines.append("-" * 92)
    lines.append(f"{'Run':<10} {'n':>4} {'fill':>4} {'TP1%':>7} {'Exp(R)':>8} {'PF':>6} {'MaxDD':>7} {'TO%':>6}  Decision (U4)")
    for rid, s in report["runs"].items():
        dec = report["decisions"].get(rid, "REFERENCE")
        lines.append(
            f"{rid:<10} {int(s.get('n_signals', 0)):>4} {int(s.get('n_filled', 0)):>4} "
            f"{float(s.get('tp1_first_rate', 0.0)):>6.2f}% {float(s.get('expectancy_r', 0.0)):>+8.4f} "
            f"{float(s.get('profit_factor', 0.0)):>6.2f} {float(s.get('max_drawdown_r', 0.0)):>7.2f} "
            f"{float(s.get('timeout_pct', 0.0)):>5.1f}%  {dec}"
        )
    return "\n".join(lines)


async def _main_async(args: argparse.Namespace) -> None:
    load_env()
    params = load_strategy_params()
    regime_candles = None
    regime_tf = "1d" if args.market == "idx" or args.strategy == "swing" else "4h"
    if args.synthetic:
        step = 86_400_000 if args.market == "idx" else 3_600_000
        sym_data = {
            "SYN1": {"exec_candles": generate_synthetic_candles(320, step, seed=42), "tick_size": 0.01},
            "SYN2": {"exec_candles": generate_synthetic_candles(320, step, seed=99), "tick_size": 0.01},
        }
        period_label = "synthetic_smoke"
    else:
        from engine.backtest.cli import _load_candles
        from engine.indicators.resample import resample_weekly
        from engine.indicators.ta_core import candles_to_df

        syms = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
        tf_cfg = params["strategies"][args.strategy]["crypto_tf" if args.market == "crypto" else "idx_tf"]
        sym_data = {}
        for sym in syms:
            if args.market == "crypto":
                exec_c = await _load_candles("crypto", sym, str(tf_cfg["exec"]), limit=args.limit)
                conf_c = await _load_candles("crypto", sym, str(tf_cfg["confirm"]), limit=args.limit)
                bias_c = await _load_candles("crypto", sym, str(tf_cfg["bias"]), limit=args.limit)
                if exec_c:
                    sym_data[sym] = {"exec_candles": exec_c, "confirm_candles": conf_c, "bias_candles": bias_c, "tick_size": None}
            else:
                exec_c = await _load_candles("idx", sym, "1d", limit=args.limit)
                if exec_c:
                    df_w = resample_weekly(candles_to_df(exec_c))
                    conf_c = [
                        Candle(int(r["ts_ms"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), float(r["volume"]))
                        for _, r in df_w.iterrows()
                    ] if len(df_w) >= 25 else exec_c
                    sym_data[sym] = {"exec_candles": exec_c, "confirm_candles": conf_c, "bias_candles": exec_c, "tick_size": None}

        regime_sym = "BTCUSDT" if args.market == "crypto" else "^JKSE"
        regime_candles = await _load_candles(args.market, regime_sym, regime_tf, limit=args.limit)
        period_label = f"live_limit_{args.limit}"

    report = run_ablation_suite(
        market=args.market,
        strategy_type=args.strategy,
        symbol_data=sym_data,
        params=params,
        period_label=period_label,
        regime_candles=regime_candles,
        regime_tf=regime_tf,
    )
    print(format_u3_report(report))

    full_sum = report["runs"].get("full", {})
    rel = evaluate_u5_release_criteria(
        market=args.market,
        holdout_summary=full_sum,
        baseline_summary=report["baseline"],
    )
    print("\n=== U5 Release Criteria Check ===")
    print(f"PASSED: {rel.passed}")
    if not rel.passed:
        print("NOT RELEASED (strategy_version stays at current dev version). Unmet criteria:")
        for r in rel.reasons:
            print(f"  - {r}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Tahap B Section 7 (U1–U5) Ablation & Holdout CLI")
    parser.add_argument("--market", choices=["crypto", "idx"], default="crypto")
    parser.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    parser.add_argument("--strategy", choices=["intraday", "breakout", "swing"], default="intraday")
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--synthetic", action="store_true", help="Run offline smoke test on synthetic multi-wave data")
    args = parser.parse_args()
    asyncio.run(_main_async(args))


if __name__ == "__main__":
    main()
