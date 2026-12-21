from __future__ import annotations

import argparse
import asyncio
import copy
import csv
import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from engine.config_loader import get_data_dir, load_env, load_strategy_params
from engine.evaluation.simulator import TradeOutcome, simulate_signal_outcome, summarize_outcomes
from engine.evaluation.validity import effective_missed_ratio, entry_style_of
from engine.indicators.ta_core import add_core_indicators, candles_to_df
from engine.providers.base import Candle
from engine.providers.binance_futures_provider import BinanceFuturesProvider
from engine.providers.yfinance_idx import YFinanceIdxProvider
from engine.storage.local_ohlcv_cache import LocalDataCache
from engine.strategies.multi_strategy import SignalDraft, evaluate_strategy

logger = logging.getLogger(__name__)

TF_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440, "1w": 10080}


def tf_duration_ms(timeframe: str) -> int:
    return TF_MINUTES.get(timeframe, 60) * 60 * 1000


def closed_upto(df: pd.DataFrame, timeframe: str, t_close_ms: int) -> pd.DataFrame:
    """
    M6 anti-lookahead helper: returns only candles in `df` whose close timestamp
    (`ts_ms + tf_duration_ms(timeframe)`) is <= `t_close_ms`.
    """
    if df is None or df.empty or "ts_ms" not in df.columns:
        return pd.DataFrame(columns=["ts_ms", "open", "high", "low", "close", "volume"])
    dur = tf_duration_ms(timeframe)
    return df[df["ts_ms"] + dur <= t_close_ms]


def _parse_flag_value(raw: str) -> Any:
    low = raw.strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        if "." in raw:
            return float(raw)
        return int(raw)
    except ValueError:
        return raw


def apply_flag_overrides(params: dict[str, Any], flag_overrides: list[str] | None) -> dict[str, Any]:
    """Deep-copies `params` and applies dotted `key.subkey=value` overrides (used by M6 & U2)."""
    out = copy.deepcopy(params)
    for item in flag_overrides or []:
        if "=" not in item:
            continue
        path_str, raw_val = item.split("=", 1)
        keys = [k.strip() for k in path_str.split(".") if k.strip()]
        if not keys:
            continue
        cur: Any = out
        for k in keys[:-1]:
            if k not in cur or not isinstance(cur[k], dict):
                cur[k] = {}
            cur = cur[k]
        cur[keys[-1]] = _parse_flag_value(raw_val)
    return out


# IDX regular sessions (Mon–Thu): 09:00–11:30 and 13:30/14:00–~15:50 -> 1h bars per trading day
IDX_SESSION_MINUTES: tuple[int, int] = (150, 110)


def idx_bars_per_trading_day(exec_tf: str) -> int:
    tf_min = TF_MINUTES.get(exec_tf, 60)
    if tf_min >= 1440:
        return 1
    return sum(-(-m // tf_min) for m in IDX_SESSION_MINUTES)


def _bars_for_strategy(
    strategy_type: str, market: str, exec_tf: str, strat_cfg: dict[str, Any]
) -> tuple[int, int | None, int]:
    """
    Returns (ttl_bars, hold_bars, cooldown_bars) in exec-TF bars.
    hold_bars is None when `disable_timeout: true` (no TIMEOUT; same rule as live `max_hold_until=None`).
    """
    tf_min = TF_MINUTES.get(exec_tf, 60)
    hold_bars: int | None
    if market == "crypto":
        ttl_bars = max(1, int(strat_cfg.get("ttl_minutes_crypto", 120)) // tf_min)
        if "max_hold_days_crypto" in strat_cfg:
            hold_bars = max(1, int(strat_cfg["max_hold_days_crypto"]) * 1440 // tf_min)
        else:
            hold_bars = max(1, int(strat_cfg.get("max_hold_hours_crypto", 24)) * 60 // tf_min)
    else:
        if "ttl_trading_days_idx" in strat_cfg:
            ttl_bars = max(1, int(strat_cfg["ttl_trading_days_idx"]) * idx_bars_per_trading_day(exec_tf))
        elif "ttl_trading_hours_idx" in strat_cfg:
            ttl_bars = max(1, int(strat_cfg["ttl_trading_hours_idx"]))
        else:
            ttl_bars = max(1, int(strat_cfg.get("ttl_minutes_idx", 30)) // tf_min)
        if "max_hold_trading_days_idx" in strat_cfg:
            hold_bars = max(1, int(strat_cfg["max_hold_trading_days_idx"]) * idx_bars_per_trading_day(exec_tf))
        else:
            hold_bars = max(1, int(strat_cfg.get("max_hold_hours_idx", 6)))

    cooldown_bars = max(1, int(strat_cfg.get("cooldown_minutes", 120)) // tf_min)
    if strat_cfg.get("disable_timeout"):
        hold_bars = None
    return ttl_bars, hold_bars, cooldown_bars


def summarize_backtest_outcomes(outcomes: list[TradeOutcome], exec_tf: str = "1h") -> dict[str, float | int]:
    """Extends `summarize_outcomes` with TP1-first rate, avg hold bars, and % TIMEOUT (M6)."""
    base = summarize_outcomes(outcomes)
    filled = [o for o in outcomes if o.outcome != "NO_FILL"]
    n_filled = len(filled)
    tp1_first = sum(1 for o in filled if o.tp1_hit or o.outcome in {"TP1_BE", "TP2_BE", "TP3"})
    timeouts = sum(1 for o in filled if o.outcome == "TIMEOUT")
    dur_ms = tf_duration_ms(exec_tf)
    hold_bars_list = [
        max(1.0, (o.exit_ts_ms - o.filled_ts_ms) / dur_ms)
        for o in filled
        if o.exit_ts_ms is not None and o.filled_ts_ms is not None and dur_ms > 0
    ]
    base["n_signals"] = base["total_signals"]
    base["n_filled"] = base["filled_signals"]
    base["tp1_first_rate"] = round((tp1_first / n_filled) * 100.0, 2) if n_filled else 0.0
    base["avg_hold_bars"] = round(sum(hold_bars_list) / len(hold_bars_list), 2) if hold_bars_list else 0.0
    base["timeout_pct"] = round((timeouts / n_filled) * 100.0, 2) if n_filled else 0.0
    return base


def _resolve_evaluator(pipeline: str):
    if pipeline == "v1_1":
        try:
            from engine.strategies.pipeline_v11 import evaluate_strategy_v11  # type: ignore

            return evaluate_strategy_v11
        except ImportError:
            logger.warning("pipeline_v11 not yet available; falling back to v1_0 evaluate_strategy")
    return evaluate_strategy


def run_backtest_on_candles(
    *,
    market: str,
    symbol: str,
    strategy_type: str,
    candles: list[Candle],
    params: dict[str, Any],
    mode: str = "technical",
    tick_size: float | None = None,
    confirm_candles: list[Candle] | None = None,
    bias_candles: list[Candle] | None = None,
    regime_candles: list[Candle] | None = None,
    pipeline: str = "v1_0",
    sentiment_by_ts: dict[int, dict[str, Any]] | None = None,
    start_bar: int = 45,
    regime_tf: str = "4h",
) -> tuple[list[tuple[SignalDraft, TradeOutcome]], dict[str, float | int]]:
    """
    M6: Strictly anti-lookahead bar-by-bar backtest with MTF `closed_upto`, real `tick_size`,
    fees, `max_hold_bars` (M2), and `R_plan` (M3). Parity with live runner on identical slices.
    """
    if len(candles) < max(60, start_bar + 3):
        return [], summarize_backtest_outcomes([])

    strat_cfg = params["strategies"][strategy_type]
    tf_cfg = strat_cfg["crypto_tf"] if market == "crypto" else strat_cfg["idx_tf"]
    exec_tf = str(tf_cfg["exec"])
    confirm_tf = str(tf_cfg.get("confirm") or exec_tf)
    bias_tf_raw = str(tf_cfg.get("bias") or confirm_tf)
    bias_tf = "1d" if bias_tf_raw == "1d_ema50_200" else bias_tf_raw

    ttl_bars, hold_bars, cooldown_bars = _bars_for_strategy(strategy_type, market, exec_tf, strat_cfg)
    min_score = float(params["general"]["min_board_score"])
    exec_dur_ms = tf_duration_ms(exec_tf)
    evaluator = _resolve_evaluator(pipeline)

    full_df = candles_to_df(candles)
    confirm_full_df = candles_to_df(confirm_candles) if confirm_candles else None
    bias_full_df = candles_to_df(bias_candles) if bias_candles else None
    regime_full_df = candles_to_df(regime_candles) if regime_candles else None
    results: list[tuple[SignalDraft, TradeOutcome]] = []
    next_allowed_bar: dict[str, int] = {}
    htf_cache: dict[str, Any] = {}  # v1.1 Setup/Bias reuse within this symbol (identical output)

    for i in range(start_bar, len(candles) - 2):
        t_close_ms = candles[i].ts_ms + exec_dur_ms
        window_df = full_df.iloc[max(0, i - 299) : i + 1]
        c_df = closed_upto(confirm_full_df, confirm_tf, t_close_ms).tail(300) if confirm_full_df is not None else None
        b_df = closed_upto(bias_full_df, bias_tf, t_close_ms).tail(300) if bias_full_df is not None else None
        if c_df is not None and c_df.empty:
            c_df = None
        if b_df is not None and b_df.empty:
            b_df = None

        # M6 context rule: IDX has no historical point-in-time fundamentals; Crypto uses historical sentiment if supplied
        sent_data = sentiment_by_ts.get(candles[i].ts_ms) if (market == "crypto" and sentiment_by_ts) else None

        extra_kwargs: dict[str, Any] = {}
        if pipeline == "v1_1":
            from engine.indicators.regime import evaluate_regime_series

            if regime_full_df is not None and regime_tf:
                reg_slice = closed_upto(regime_full_df, regime_tf, t_close_ms).tail(100)
                reg_status = evaluate_regime_series(reg_slice, params).status if not reg_slice.empty else "NEUTRAL"
                if market == "crypto":
                    extra_kwargs["btc_regime"] = reg_status
                else:
                    extra_kwargs["ihsg_regime"] = reg_status
            if sent_data and sent_data.get("funding_rate") is not None:
                extra_kwargs["latest_funding"] = float(sent_data["funding_rate"])
            extra_kwargs["htf_cache"] = htf_cache

        drafts = evaluator(
            market=market,
            symbol=symbol,
            strategy_type=strategy_type,
            exec_df=window_df,
            confirm_df=c_df,
            bias_df=b_df,
            params=params,
            tick_size=tick_size,
            sentiment_data=sent_data,
            fundamental_data=None,
            **extra_kwargs,
        )
        after_tp1_mode = str(params.get("management", {}).get("after_tp1", "breakeven"))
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
                missed_ratio=effective_missed_ratio(entry_style_of(draft.rule_breakdown), params),
                fees_cfg=params.get("fees"),
                apply_fees=True,
                after_tp1=after_tp1_mode,
            )
            results.append((draft, outcome))
            next_allowed_bar[draft.direction] = i + cooldown_bars

    summary = summarize_backtest_outcomes([o for _, o in results], exec_tf=exec_tf)
    return results, summary


def run_multi_symbol_backtest(
    *,
    market: str,
    symbols_data: dict[str, dict[str, Any]],
    strategy_type: str,
    params: dict[str, Any],
    mode: str = "technical",
    pipeline: str = "v1_0",
    regime_candles: list[Candle] | None = None,
    regime_tf: str = "4h",
    start_bar: int = 45,
) -> tuple[list[tuple[str, SignalDraft, TradeOutcome]], dict[str, float | int]]:
    """
    M6: Chronological multi-symbol backtest across all symbols simultaneously
    (ordered by bar close timestamp `t_close_ms`), ready for C5 correlation cap & I7 sector cap.
    """
    strat_cfg = params["strategies"][strategy_type]
    tf_cfg = strat_cfg["crypto_tf"] if market == "crypto" else strat_cfg["idx_tf"]
    exec_tf = str(tf_cfg["exec"])
    confirm_tf = str(tf_cfg.get("confirm") or exec_tf)
    bias_tf_raw = str(tf_cfg.get("bias") or confirm_tf)
    bias_tf = "1d" if bias_tf_raw == "1d_ema50_200" else bias_tf_raw

    ttl_bars, hold_bars, cooldown_bars = _bars_for_strategy(strategy_type, market, exec_tf, strat_cfg)
    min_score = float(params["general"]["min_board_score"])
    exec_dur_ms = tf_duration_ms(exec_tf)
    confirm_dur_ms = tf_duration_ms(confirm_tf)
    bias_dur_ms = tf_duration_ms(bias_tf)
    regime_dur_ms = tf_duration_ms(regime_tf) if regime_tf else 0

    regime_full_df = add_core_indicators(candles_to_df(regime_candles)) if regime_candles else None
    regime_close_ts = (
        (regime_full_df["ts_ms"].to_numpy() + regime_dur_ms) if regime_full_df is not None else None
    )
    regime_cache: dict[int, str] = {}
    evaluator = _resolve_evaluator(pipeline)
    is_v11 = pipeline == "v1_1"
    after_tp1_mode = str(params.get("management", {}).get("after_tp1", "breakeven"))
    corr_cfg = params.get("correlation", {})
    corr_enabled = bool(corr_cfg.get("enabled", True)) and market == "crypto"
    corr_max = int(corr_cfg.get("max_signals_per_hour_per_direction", 3))

    if is_v11:
        from engine.indicators.regime import evaluate_regime_series

    prepared: dict[str, dict[str, Any]] = {}
    timeline: list[tuple[int, str, int]] = []
    for sym, cfg in symbols_data.items():
        candles: list[Candle] = cfg.get("exec_candles") or cfg.get("candles") or []
        if len(candles) < max(60, start_bar + 3):
            continue
        exec_df_full = candles_to_df(candles)
        if is_v11:
            exec_df_full = add_core_indicators(exec_df_full)
        c_full = (
            add_core_indicators(candles_to_df(cfg["confirm_candles"]))
            if (is_v11 and cfg.get("confirm_candles"))
            else (candles_to_df(cfg["confirm_candles"]) if cfg.get("confirm_candles") else None)
        )
        b_full = (
            add_core_indicators(candles_to_df(cfg["bias_candles"]))
            if (is_v11 and cfg.get("bias_candles"))
            else (candles_to_df(cfg["bias_candles"]) if cfg.get("bias_candles") else None)
        )
        prepared[sym] = {
            "candles": candles,
            "full_df": exec_df_full,
            "confirm_df": c_full,
            "confirm_close_ts": (c_full["ts_ms"].to_numpy() + confirm_dur_ms) if c_full is not None else None,
            "bias_df": b_full,
            "bias_close_ts": (b_full["ts_ms"].to_numpy() + bias_dur_ms) if b_full is not None else None,
            "tick_size": cfg.get("tick_size"),
            "sentiment_by_ts": cfg.get("sentiment_by_ts"),
            "htf_cache": {},  # per-symbol v1.1 Setup/Bias reuse (identical output)
        }
        for i in range(start_bar, len(candles) - 2):
            timeline.append((candles[i].ts_ms + exec_dur_ms, sym, i))

    timeline.sort(key=lambda x: (x[0], x[1]))
    results: list[tuple[str, SignalDraft, TradeOutcome]] = []
    next_allowed: dict[tuple[str, str], int] = {}

    for t_close_ms, sym, i in timeline:
        p = prepared[sym]
        candles = p["candles"]
        window_df = p["full_df"].iloc[max(0, i - 299) : i + 1]

        c_df = None
        if p["confirm_df"] is not None:
            c_end = int(np.searchsorted(p["confirm_close_ts"], t_close_ms, side="right"))
            if c_end > 0:
                c_df = p["confirm_df"].iloc[max(0, c_end - 300) : c_end]

        b_df = None
        if p["bias_df"] is not None:
            b_end = int(np.searchsorted(p["bias_close_ts"], t_close_ms, side="right"))
            if b_end > 0:
                b_df = p["bias_df"].iloc[max(0, b_end - 300) : b_end]

        sent_data = (
            p["sentiment_by_ts"].get(candles[i].ts_ms)
            if (market == "crypto" and p["sentiment_by_ts"])
            else None
        )
        extra_kwargs: dict[str, Any] = {}
        if is_v11:
            if regime_full_df is not None and regime_close_ts is not None:
                r_end = int(np.searchsorted(regime_close_ts, t_close_ms, side="right"))
                if r_end in regime_cache:
                    reg_status = regime_cache[r_end]
                elif r_end > 0:
                    reg_slice = regime_full_df.iloc[max(0, r_end - 100) : r_end]
                    reg_status = evaluate_regime_series(reg_slice, params).status
                    regime_cache[r_end] = reg_status
                else:
                    reg_status = "NEUTRAL"
                if market == "crypto":
                    extra_kwargs["btc_regime"] = reg_status
                else:
                    extra_kwargs["ihsg_regime"] = reg_status
            if sent_data and sent_data.get("funding_rate") is not None:
                extra_kwargs["latest_funding"] = float(sent_data["funding_rate"])
            extra_kwargs["htf_cache"] = p["htf_cache"]

        drafts = evaluator(
            market=market,
            symbol=sym,
            strategy_type=strategy_type,
            exec_df=window_df,
            confirm_df=c_df,
            bias_df=b_df,
            params=params,
            tick_size=p["tick_size"],
            sentiment_data=sent_data,
            fundamental_data=None,
            **extra_kwargs,
        )
        for draft in drafts:
            score = (
                draft.tech_score
                if mode == "technical"
                else (draft.context_score if mode == "context" else draft.confidence_score)
            )
            if score < min_score:
                continue
            if i < next_allowed.get((sym, draft.direction), 0):
                continue
            if corr_enabled:
                recent_1h = sum(
                    1
                    for _, prev_d, _ in results
                    if prev_d.direction == draft.direction
                    and 0 <= (t_close_ms - prev_d.candle_ts_ms) <= 3_600_000
                )
                if recent_1h >= corr_max:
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
                missed_ratio=effective_missed_ratio(entry_style_of(draft.rule_breakdown), params),
                fees_cfg=params.get("fees"),
                apply_fees=True,
                after_tp1=after_tp1_mode,
            )
            results.append((sym, draft, outcome))
            next_allowed[(sym, draft.direction)] = i + cooldown_bars

    summary = summarize_backtest_outcomes([o for _, _, o in results], exec_tf=exec_tf)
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


def _write_backtest_csv(path: Path, results: list[tuple[str, SignalDraft, TradeOutcome]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "symbol",
                "candle_ts_ms",
                "direction",
                "confidence_score",
                "tech_score",
                "context_score",
                "entry_min",
                "entry_max",
                "sl",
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
                "sub_scores_json",
            ]
        )
        for sym, d, o in results:
            writer.writerow(
                [
                    sym,
                    d.candle_ts_ms,
                    d.direction,
                    d.confidence_score,
                    d.tech_score,
                    d.context_score,
                    d.plan.entry_min,
                    d.plan.entry_max,
                    d.plan.stop_loss,
                    d.plan.tp1,
                    d.plan.tp2,
                    d.plan.tp3,
                    o.r_plan,
                    o.outcome,
                    o.tp1_hit,
                    o.highest_r_reached,
                    o.lowest_r_reached,
                    o.gross_r,
                    o.fees_r,
                    o.realized_r,
                    json.dumps(d.rule_breakdown.get("sub_scores", {}), separators=(",", ":")),
                ]
            )


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser(description="Auto-Signal CLI Local Backtester (PLAN_V1.1.md M6)")
    parser.add_argument("--market", choices=["crypto", "idx"], required=True)
    parser.add_argument("--symbol", required=True, help="Single or comma-separated symbols, e.g. BTCUSDT,ETHUSDT or BBCA.JK")
    parser.add_argument("--strategy", choices=["scalping", "intraday", "breakout", "swing"], required=True)
    parser.add_argument("--mode", choices=["technical", "context", "combined"], default="technical")
    parser.add_argument("--pipeline", choices=["v1_0", "v1_1"], default="v1_0")
    parser.add_argument("--flags", nargs="*", default=[], help="Override YAML flags as key.subkey=value")
    parser.add_argument("--bars", type=int, default=500, help="Number of historical candles to test")
    parser.add_argument("--csv", type=Path, default=None, help="Optional CSV output path")
    args = parser.parse_args()

    params = apply_flag_overrides(load_strategy_params(), args.flags)
    tf_cfg = params["strategies"][args.strategy]["crypto_tf" if args.market == "crypto" else "idx_tf"]
    exec_tf = str(tf_cfg["exec"])
    confirm_tf = str(tf_cfg.get("confirm") or exec_tf)
    bias_tf_raw = str(tf_cfg.get("bias") or confirm_tf)
    bias_tf = "1d" if bias_tf_raw == "1d_ema50_200" else bias_tf_raw

    symbols = [s.strip() for s in args.symbol.split(",") if s.strip()]

    async def _load_all() -> tuple[dict[str, dict[str, Any]], list[Candle]]:
        data: dict[str, dict[str, Any]] = {}
        for sym in symbols:
            exec_c = await _load_candles(args.market, sym, exec_tf, args.bars)
            conf_c = await _load_candles(args.market, sym, confirm_tf, 300) if confirm_tf != exec_tf else exec_c
            bias_c = await _load_candles(args.market, sym, bias_tf, 300) if bias_tf != confirm_tf else conf_c
            data[sym] = {
                "exec_candles": exec_c,
                "confirm_candles": conf_c,
                "bias_candles": bias_c,
            }
        regime_sym = "BTCUSDT" if args.market == "crypto" else "^JKSE"
        regime_tf = "1d" if (args.market == "idx" or args.strategy == "swing") else "4h"
        regime_c = await _load_candles(args.market, regime_sym, regime_tf, 300)
        return data, regime_c

    symbols_data, regime_c = asyncio.run(_load_all())
    results, summary = run_multi_symbol_backtest(
        market=args.market,
        symbols_data=symbols_data,
        strategy_type=args.strategy,
        params=params,
        mode=args.mode,
        pipeline=args.pipeline,
        regime_candles=regime_c,
    )

    # Compare side-by-side with M5 random baseline on the first symbol
    from engine.research.random_baseline import run_random_baseline_on_candles

    first_sym = symbols[0]
    _, baseline_sum = run_random_baseline_on_candles(
        market=args.market,
        symbol=first_sym,
        strategy_type=args.strategy,
        candles=symbols_data[first_sym]["exec_candles"],
        params=params,
        n_samples=200,
        seed=42,
    )

    print(
        f"\n=== Backtest Report ({args.pipeline}): {args.market.upper()} {','.join(symbols)} | {args.strategy} ({exec_tf}) | mode={args.mode} ==="
    )
    print(f"  {'Metric':<18} | {'Strategy':>12} | {'Random Baseline':>15}")
    print(f"  {'-' * 18}-+-{'-' * 12}-+-{'-' * 15}")
    for key in (
        "total_signals",
        "filled_signals",
        "tp1_first_rate",
        "expectancy_r",
        "profit_factor",
        "max_drawdown_r",
        "avg_hold_bars",
        "timeout_pct",
    ):
        print(f"  {key:<18} | {str(summary.get(key, '—')):>12} | {str(baseline_sum.get(key, '—')):>15}")

    if args.csv:
        _write_backtest_csv(args.csv, results)
        print(f"Saved trade log to {args.csv}")


if __name__ == "__main__":
    main()
