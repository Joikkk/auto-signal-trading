from __future__ import annotations

import argparse
import asyncio
import csv
from pathlib import Path
from typing import Any

from engine.config_loader import get_data_dir, load_env, load_strategy_params
from engine.evaluation.simulator import TradeOutcome, simulate_signal_outcome, summarize_outcomes
from engine.indicators.ta_core import candles_to_df
from engine.providers.base import Candle
from engine.providers.binance_futures_provider import BinanceFuturesProvider
from engine.providers.yfinance_idx import YFinanceIdxProvider
from engine.storage.local_ohlcv_cache import LocalDataCache
from engine.strategies.multi_strategy import SignalDraft, evaluate_strategy


TF_MINUTES = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440, "1w": 10080}


def _bars_for_strategy(strategy_type: str, market: str, exec_tf: str, strat_cfg: dict[str, Any]) -> tuple[int, int, int]:
    tf_min = TF_MINUTES.get(exec_tf, 60)
    if market == "crypto":
        ttl_bars = max(1, int(strat_cfg.get("ttl_minutes_crypto", 120)) // tf_min)
        if "max_hold_days_crypto" in strat_cfg:
            hold_bars = max(1, int(strat_cfg["max_hold_days_crypto"]) * 1440 // tf_min)
        else:
            hold_bars = max(1, int(strat_cfg.get("max_hold_hours_crypto", 24)) * 60 // tf_min)
    else:
        if "ttl_trading_days_idx" in strat_cfg:
            ttl_bars = max(1, int(strat_cfg["ttl_trading_days_idx"]))
        elif "ttl_trading_hours_idx" in strat_cfg:
            ttl_bars = max(1, int(strat_cfg["ttl_trading_hours_idx"]))
        else:
            ttl_bars = max(1, int(strat_cfg.get("ttl_minutes_idx", 30)) // tf_min)
        if "max_hold_trading_days_idx" in strat_cfg:
            hold_bars = max(1, int(strat_cfg["max_hold_trading_days_idx"]))
        else:
            hold_bars = max(1, int(strat_cfg.get("max_hold_hours_idx", 6)))

    cooldown_bars = max(1, int(strat_cfg.get("cooldown_minutes", 120)) // tf_min)
    return ttl_bars, hold_bars, cooldown_bars


def run_backtest_on_candles(
    *,
    market: str,
    symbol: str,
    strategy_type: str,
    candles: list[Candle],
    params: dict[str, Any],
    mode: str = "technical",
    tick_size: float | None = None,
) -> tuple[list[tuple[SignalDraft, TradeOutcome]], dict[str, float | int]]:
    """
    Strictly anti-lookahead bar-by-bar backtest using the exact live strategy & evaluation modules.
    """
    if len(candles) < 60:
        return [], summarize_outcomes([])

    strat_cfg = params["strategies"][strategy_type]
    tf_cfg = strat_cfg["crypto_tf"] if market == "crypto" else strat_cfg["idx_tf"]
    exec_tf = str(tf_cfg["exec"])
    ttl_bars, hold_bars, cooldown_bars = _bars_for_strategy(strategy_type, market, exec_tf, strat_cfg)
    min_score = float(params["general"]["min_board_score"])

    full_df = candles_to_df(candles)
    results: list[tuple[SignalDraft, TradeOutcome]] = []
    next_allowed_bar: dict[str, int] = {}

    for i in range(45, len(candles) - 2):
        window_df = full_df.iloc[max(0, i - 299) : i + 1]
        drafts = evaluate_strategy(
            market=market,
            symbol=symbol,
            strategy_type=strategy_type,
            exec_df=window_df,
            confirm_df=None,
            bias_df=None,
            params=params,
            tick_size=tick_size,
        )
        for draft in drafts:
            score = (
                draft.tech_score
                if mode == "technical"
                else (draft.context_score if mode == "context" else draft.confidence_score)
            )
            if score < min_score:
                continue
            if i < next_allowed_bar.get(draft.direction, 0):
                continue

            outcome = simulate_signal_outcome(
                market=market,
                direction=draft.direction,
                entry_min=draft.plan.entry_min,
                entry_max=draft.plan.entry_max,
                stop_loss=draft.plan.stop_loss,
                tp1=draft.plan.tp1,
                tp2=draft.plan.tp2,
                tp3=draft.plan.tp3,
                future_candles=candles[i + 1 :],
                ttl_bars=ttl_bars,
                max_hold_bars=hold_bars,
                missed_ratio=float(params["general"]["missed_progress_ratio"]),
                fees_cfg=params.get("fees"),
                apply_fees=True,
            )
            results.append((draft, outcome))
            next_allowed_bar[draft.direction] = i + cooldown_bars

    summary = summarize_outcomes([o for _, o in results])
    return results, summary


async def _load_candles(market: str, symbol: str, timeframe: str, limit: int) -> list[Candle]:
    cache = LocalDataCache(get_data_dir() / "local_cache.sqlite3")
    cached = cache.get_candles(market, symbol, timeframe, limit=limit)
    if len(cached) >= min(limit, 80):
        return cached
    if market == "crypto":
        candles = await BinanceFuturesProvider().fetch_ohlcv(symbol, timeframe, limit=limit)
    else:
        candles = await YFinanceIdxProvider().fetch_ohlcv(symbol, timeframe, limit=limit)
    if candles:
        cache.upsert_candles(market, symbol, timeframe, candles)
    return candles


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser(description="Auto-Signal CLI Local Backtester (PRD v1.1 Sec 5.7)")
    parser.add_argument("--market", choices=["crypto", "idx"], required=True)
    parser.add_argument("--symbol", required=True, help="e.g. BTCUSDT or BBCA.JK")
    parser.add_argument("--strategy", choices=["scalping", "intraday", "breakout", "swing"], required=True)
    parser.add_argument("--mode", choices=["technical", "context", "combined"], default="technical")
    parser.add_argument("--bars", type=int, default=500, help="Number of historical candles to test")
    parser.add_argument("--csv", type=Path, default=None, help="Optional CSV output path")
    args = parser.parse_args()

    params = load_strategy_params()
    tf_cfg = params["strategies"][args.strategy]["crypto_tf" if args.market == "crypto" else "idx_tf"]
    exec_tf = str(tf_cfg["exec"])
    candles = asyncio.run(_load_candles(args.market, args.symbol, exec_tf, args.bars))
    results, summary = run_backtest_on_candles(
        market=args.market,
        symbol=args.symbol,
        strategy_type=args.strategy,
        candles=candles,
        params=params,
        mode=args.mode,
    )

    print(f"\n=== Backtest Report: {args.market.upper()} {args.symbol} | {args.strategy} ({exec_tf}) | mode={args.mode} ===")
    for k, v in summary.items():
        print(f"  {k:<18}: {v}")

    if args.csv:
        with args.csv.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                ["candle_ts_ms", "direction", "tech_score", "entry_min", "entry_max", "sl", "tp1", "outcome", "gross_r", "fees_r", "realized_r"]
            )
            for d, o in results:
                writer.writerow(
                    [d.candle_ts_ms, d.direction, d.tech_score, d.plan.entry_min, d.plan.entry_max, d.plan.stop_loss, d.plan.tp1, o.outcome, o.gross_r, o.fees_r, o.realized_r]
                )
        print(f"Saved trade log to {args.csv}")


if __name__ == "__main__":
    main()
