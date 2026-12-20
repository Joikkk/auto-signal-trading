from __future__ import annotations

import argparse
import asyncio
import csv
import random
from pathlib import Path
from typing import Any

import pandas as pd

from engine.backtest.cli import _bars_for_strategy, _load_candles
from engine.config_loader import load_env, load_strategy_params
from engine.evaluation.simulator import TradeOutcome, simulate_signal_outcome, summarize_outcomes
from engine.indicators.sr_detector import nearest_confirmed_swing
from engine.indicators.ta_core import add_core_indicators, candles_to_df
from engine.providers.base import Candle
from engine.storage.supabase_repo import SupabaseRepo
from engine.strategies.risk_manager import TradePlan, build_trade_plan


def summarize_baseline_outcomes(outcomes: list[TradeOutcome]) -> dict[str, float | int]:
    """Extends `summarize_outcomes` with TP1-first rate and % TIMEOUT per PLAN_V1.1.md M5."""
    base = summarize_outcomes(outcomes)
    filled = [o for o in outcomes if o.outcome != "NO_FILL"]
    n_filled = len(filled)
    tp1_first = sum(1 for o in filled if o.tp1_hit or o.outcome in {"TP1_BE", "TP2_BE", "TP3"})
    timeouts = sum(1 for o in filled if o.outcome == "TIMEOUT")
    base["tp1_first_rate"] = round((tp1_first / n_filled) * 100.0, 2) if n_filled else 0.0
    base["timeout_pct"] = round((timeouts / n_filled) * 100.0, 2) if n_filled else 0.0
    return base


def run_random_baseline_on_candles(
    *,
    market: str,
    symbol: str,
    strategy_type: str,
    candles: list[Candle],
    params: dict[str, Any],
    n_samples: int = 200,
    seed: int = 42,
    tick_size: float | None = None,
    apply_fees: bool = True,
) -> tuple[list[tuple[int, str, TradePlan, TradeOutcome]], dict[str, float | int]]:
    """
    M5: Random entry baseline using the exact same `build_trade_plan` & `simulate_signal_outcome`
    as the evaluated pipeline (fees, TIMEOUT, R_plan active), WITHOUT gates or scoring.
    IDX is strictly LONG-only; Crypto randomly chooses LONG or SHORT.
    """
    if len(candles) < 60:
        return [], summarize_baseline_outcomes([])

    strat_cfg = params["strategies"][strategy_type]
    gen_cfg = params["general"]
    ind_cfg = params["indicators"]
    tf_cfg = strat_cfg["crypto_tf"] if market == "crypto" else strat_cfg["idx_tf"]
    exec_tf = str(tf_cfg["exec"])
    ttl_bars, hold_bars, _ = _bars_for_strategy(strategy_type, market, exec_tf, strat_cfg)
    win_n = int(ind_cfg["pivot_window_n"])
    missed_ratio = float(gen_cfg["missed_progress_ratio"])

    df = add_core_indicators(candles_to_df(candles))
    rng = random.Random(seed)
    eligible_indices = list(range(45, len(candles) - max(3, ttl_bars)))
    if not eligible_indices:
        return [], summarize_baseline_outcomes([])

    # Deterministic seeded shuffle; draw until n_samples valid plans or pool exhausted
    rng.shuffle(eligible_indices)
    results: list[tuple[int, str, TradePlan, TradeOutcome]] = []

    for i in eligible_indices:
        if len(results) >= n_samples:
            break
        row = df.iloc[i]
        close_price = float(row["close"])
        atr_val = float(row["atr_14"])
        if pd.isna(atr_val) or atr_val <= 0 or close_price <= 0:
            continue

        direction = "LONG" if market == "idx" else rng.choice(["LONG", "SHORT"])
        window_df = df.iloc[max(0, i - 120) : i + 1]
        swing_level = nearest_confirmed_swing(window_df, direction, window_n=win_n)
        if swing_level is None:
            swing_level = close_price - 1.5 * atr_val if direction == "LONG" else close_price + 1.5 * atr_val

        plan = build_trade_plan(
            market=market,
            direction=direction,
            close_price=close_price,
            atr_value=atr_val,
            swing_level=swing_level,
            strategy_cfg=strat_cfg,
            general_cfg=gen_cfg,
            major_zones=[],
            tick_size=tick_size,
        )
        if plan is None:
            continue

        outcome = simulate_signal_outcome(
            market=market,
            direction=direction,
            entry_min=plan.entry_min,
            entry_max=plan.entry_max,
            stop_loss=plan.stop_loss,
            tp1=plan.tp1,
            tp2=plan.tp2,
            tp3=plan.tp3,
            future_candles=candles[i + 1 :],
            ttl_bars=ttl_bars,
            max_hold_bars=hold_bars,
            missed_ratio=missed_ratio,
            fees_cfg=params.get("fees"),
            apply_fees=apply_fees,
        )
        results.append((i, direction, plan, outcome))

    summary = summarize_baseline_outcomes([o for _, _, _, o in results])
    return results, summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-Signal Random Entry Baseline (PLAN_V1.1.md M5)")
    parser.add_argument("--market", choices=["crypto", "idx"], required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--strategy", choices=["scalping", "intraday", "breakout", "swing"], required=True)
    parser.add_argument("--samples", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--csv", dest="csv_path", default="")
    parser.add_argument("--upsert-db", action="store_true")
    args = parser.parse_args()

    load_env()
    params = load_strategy_params()
    tf_cfg = params["strategies"][args.strategy]["crypto_tf" if args.market == "crypto" else "idx_tf"]
    exec_tf = str(tf_cfg["exec"])
    candles = asyncio.run(_load_candles(args.market, args.symbol, exec_tf, args.limit))

    results, summary = run_random_baseline_on_candles(
        market=args.market,
        symbol=args.symbol,
        strategy_type=args.strategy,
        candles=candles,
        params=params,
        n_samples=args.samples,
        seed=args.seed,
    )

    print(
        f"=== Random Baseline: {args.market.upper()} {args.symbol} | {args.strategy} ({exec_tf}) | seed={args.seed} ==="
    )
    for k, v in summary.items():
        print(f"  {k}: {v}")

    if args.csv_path:
        out = Path(args.csv_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "bar_idx",
                    "direction",
                    "entry_min",
                    "entry_max",
                    "stop_loss",
                    "tp1",
                    "tp2",
                    "tp3",
                    "r_plan",
                    "outcome",
                    "tp1_hit",
                    "highest_r_reached",
                    "lowest_r_reached",
                    "gross_r",
                    "fees_r",
                    "realized_r",
                ]
            )
            for idx, direction, plan, o in results:
                writer.writerow(
                    [
                        idx,
                        direction,
                        plan.entry_min,
                        plan.entry_max,
                        plan.stop_loss,
                        plan.tp1,
                        plan.tp2,
                        plan.tp3,
                        o.r_plan,
                        o.outcome,
                        o.tp1_hit,
                        o.highest_r_reached,
                        o.lowest_r_reached,
                        o.gross_r,
                        o.fees_r,
                        o.realized_r,
                    ]
                )
        print(f"Exported {len(results)} baseline trades to {out}")

    if args.upsert_db:
        repo = SupabaseRepo()
        repo.upsert_research_baseline(
            market=args.market,
            strategy_type=args.strategy,
            strategy_version=str(params["strategy_version"]),
            n=int(summary["filled_signals"]),
            tp1_first_rate=float(summary["tp1_first_rate"]),
            expectancy_r=float(summary["expectancy_r"]),
            profit_factor=float(summary["profit_factor"]),
        )
        print("Upserted baseline summary to public.research_baselines")


if __name__ == "__main__":
    main()
