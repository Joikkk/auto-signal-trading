"""
Tahap C — E1: Research Dataset Builder (PLAN_V1.1 §8).

Builds a strictly anti-lookahead labeled CSV dataset (`engine/data/research/dataset_{market}_{strategy}.csv`)
with one row per candidate v1.1 signal (all SC1 sub-scores, raw features, regime, context, and labels:
label_tp1_first, realized_r, mfe_r, mae_r, bars_held, outcome).

Usage (Local Runner):
  python -m engine.research.build_dataset --market crypto --strategy intraday --top-n 25 --years 2
  python -m engine.research.build_dataset --market crypto --strategy breakout --top-n 25 --years 2
  python -m engine.research.build_dataset --market idx --strategy swing --top-n 50 --years 5
  python -m engine.research.build_dataset --synthetic --market crypto --strategy intraday
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import yfinance as yf

from engine.backtest.cli import _bars_for_strategy, tf_duration_ms
from engine.config_loader import load_env, load_strategy_params
from engine.evaluation.simulator import simulate_signal_outcome
from engine.indicators.regime import evaluate_regime_series
from engine.indicators.resample import resample_weekly
from engine.indicators.ta_core import add_core_indicators, candles_to_df
from engine.providers.base import Candle
from engine.providers.binance_futures_provider import BinanceFuturesProvider
from engine.research.ablation_v11 import generate_synthetic_candles
from engine.strategies.pipeline_v11 import evaluate_strategy_v11

logger = logging.getLogger(__name__)
DEFAULT_DATASET_DIR = Path(__file__).resolve().parents[1] / "data" / "research"

DATASET_COLUMNS = [
    "market",
    "symbol",
    "strategy_type",
    "direction",
    "candle_ts_ms",
    "candle_iso",
    "tech_score",
    "confidence_score",
    "sc_trend_mtf",
    "sc_zone_quality",
    "sc_trigger",
    "sc_momentum",
    "sc_room_risk",
    "sc_participation",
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
    "entry_style",
    "regime_status",
    "funding_rate",
    "fear_greed_index",
    "context_available",
    "outcome",
    "label_tp1_first",
    "realized_r",
    "mfe_r",
    "mae_r",
    "bars_held",
]


async def fetch_binance_klines_paginated(
    symbol: str,
    timeframe: str,
    *,
    years: float = 2.0,
    max_bars: int = 40_000,
) -> list[Candle]:
    """E1: Fetches multi-year closed Binance klines via startTime pagination (vision mirror fallback)."""
    dur_ms = tf_duration_ms(timeframe)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_ms = int((datetime.now(timezone.utc) - timedelta(days=int(years * 365))).timestamp() * 1000)
    spot_base = os.getenv("BINANCE_SPOT_BASE_URL", "https://data-api.binance.vision").rstrip("/")
    fapi_base = os.getenv("BINANCE_FAPI_BASE_URL", "https://fapi.binance.com").rstrip("/")

    endpoints = [
        f"{spot_base}/api/v3/klines",
        f"{fapi_base}/fapi/v1/klines",
    ]
    out: list[Candle] = []
    seen: set[int] = set()
    cur_start = start_ms

    timeout = httpx.Timeout(12.0, connect=4.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        active_url = endpoints[0]
        while cur_start < now_ms - dur_ms and len(out) < max_bars:
            rows = None
            for url in (active_url, *[u for u in endpoints if u != active_url]):
                try:
                    r = await client.get(
                        url,
                        params={
                            "symbol": symbol,
                            "interval": timeframe,
                            "startTime": cur_start,
                            "limit": 1000,
                        },
                    )
                    if r.status_code == 200 and isinstance(r.json(), list):
                        rows = r.json()
                        active_url = url
                        break
                except Exception:
                    continue
            if not rows:
                break
            for item in rows:
                ts = int(item[0])
                if ts in seen or ts + dur_ms > now_ms:
                    continue
                seen.add(ts)
                out.append(
                    Candle(
                        ts_ms=ts,
                        open=float(item[1]),
                        high=float(item[2]),
                        low=float(item[3]),
                        close=float(item[4]),
                        volume=float(item[5]),
                    )
                )
            last_ts = int(rows[-1][0])
            if last_ts <= cur_start:
                break
            cur_start = last_ts + dur_ms
            if len(rows) < 1000:
                break
            await asyncio.sleep(0.08)

    out.sort(key=lambda c: c.ts_ms)
    return out


async def fetch_historical_fng_map() -> dict[str, int]:
    """E1: Fetches full historical Fear & Greed Index from alternative.me (`limit=0`) keyed by YYYY-MM-DD."""
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get("https://api.alternative.me/fng/?limit=0")
            r.raise_for_status()
            data = r.json().get("data") or []
            out: dict[str, int] = {}
            for row in data:
                ts = int(row["timestamp"])
                day = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
                out[day] = int(row["value"])
            return out
    except Exception as exc:
        logger.warning("Historical F&G fetch failed: %s", exc)
        return {}


async def fetch_idx_5y_candles(symbol: str, years: int = 5) -> list[Candle]:
    """E1: Downloads 5-year 1D IDX history via yfinance."""
    period = f"{max(1, years)}y"
    df: pd.DataFrame = await asyncio.to_thread(
        yf.download,
        tickers=symbol,
        period=period,
        interval="1d",
        progress=False,
        threads=False,
    )
    if df is None or df.empty:
        return []
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    return [
        Candle(
            ts_ms=int(pd.Timestamp(ts).timestamp() * 1000),
            open=float(r["Open"]),
            high=float(r["High"]),
            low=float(r["Low"]),
            close=float(r["Close"]),
            volume=float(r.get("Volume", 0) or 0),
        )
        for ts, r in df.iterrows()
    ]


def build_dataset_rows_for_symbol(
    *,
    market: str,
    symbol: str,
    strategy_type: str,
    exec_candles: list[Candle],
    confirm_candles: list[Candle] | None,
    bias_candles: list[Candle] | None,
    params: dict[str, Any],
    regime_candles: list[Candle] | None = None,
    regime_tf: str = "4h",
    fng_by_day: dict[str, int] | None = None,
    tick_size: float | None = None,
    start_bar: int = 45,
) -> list[dict[str, Any]]:
    """
    Evaluates v1.1 in `research_mode=True` across all closed bars of a single symbol,
    simulates outcomes (with fees, TIMEOUT, R_plan), and returns labeled dataset rows.
    """
    if len(exec_candles) < max(65, start_bar + 5):
        return []

    strat_cfg = params["strategies"][strategy_type]
    tf_cfg = strat_cfg["crypto_tf"] if market == "crypto" else strat_cfg["idx_tf"]
    exec_tf = str(tf_cfg["exec"])
    confirm_tf = str(tf_cfg.get("confirm") or exec_tf)
    bias_tf_raw = str(tf_cfg.get("bias") or confirm_tf)
    bias_tf = "1d" if bias_tf_raw == "1d_ema50_200" else bias_tf_raw

    ttl_bars, hold_bars, cooldown_bars = _bars_for_strategy(strategy_type, market, exec_tf, strat_cfg)
    exec_dur = tf_duration_ms(exec_tf)
    conf_dur = tf_duration_ms(confirm_tf)
    bias_dur = tf_duration_ms(bias_tf)
    reg_dur = tf_duration_ms(regime_tf) if regime_tf else 0

    edf_all = add_core_indicators(candles_to_df(exec_candles))
    cdf_all = add_core_indicators(candles_to_df(confirm_candles)) if confirm_candles else None
    bdf_all = add_core_indicators(candles_to_df(bias_candles)) if bias_candles else None
    reg_all = add_core_indicators(candles_to_df(regime_candles)) if regime_candles else None

    c_close = (cdf_all["ts_ms"].to_numpy() + conf_dur) if cdf_all is not None else None
    b_close = (bdf_all["ts_ms"].to_numpy() + bias_dur) if bdf_all is not None else None
    r_close = (reg_all["ts_ms"].to_numpy() + reg_dur) if reg_all is not None else None
    reg_cache: dict[int, str] = {}

    after_tp1_mode = str(params.get("management", {}).get("after_tp1", "breakeven"))
    missed_ratio = float(params["general"]["missed_progress_ratio"])
    emitted_sets: set[str] = set()
    next_allowed: dict[str, int] = {}
    rows: list[dict[str, Any]] = []

    for i in range(start_bar, len(exec_candles) - 2):
        t_close = exec_candles[i].ts_ms + exec_dur
        edf = edf_all.iloc[max(0, i - 299) : i + 1]

        cdf = None
        if cdf_all is not None and c_close is not None:
            ce = int(np.searchsorted(c_close, t_close, side="right"))
            if ce > 0:
                cdf = cdf_all.iloc[max(0, ce - 300) : ce]

        bdf = None
        if bdf_all is not None and b_close is not None:
            be = int(np.searchsorted(b_close, t_close, side="right"))
            if be > 0:
                bdf = bdf_all.iloc[max(0, be - 300) : be]

        reg_status = "NEUTRAL"
        if reg_all is not None and r_close is not None:
            re_idx = int(np.searchsorted(r_close, t_close, side="right"))
            if re_idx in reg_cache:
                reg_status = reg_cache[re_idx]
            elif re_idx > 0:
                reg_status = evaluate_regime_series(reg_all.iloc[max(0, re_idx - 100) : re_idx], params).status
                reg_cache[re_idx] = reg_status

        day_str = datetime.fromtimestamp(exec_candles[i].ts_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        fng_val = fng_by_day.get(day_str) if (market == "crypto" and fng_by_day) else None

        drafts = evaluate_strategy_v11(
            market=market,
            symbol=symbol,
            strategy_type=strategy_type,
            exec_df=edf,
            confirm_df=cdf,
            bias_df=bdf,
            params=params,
            tick_size=tick_size,
            sentiment_data=None,
            fundamental_data=None,  # E1: NEVER use current fundamentals on historical IDX rows
            btc_regime=reg_status if market == "crypto" else None,
            ihsg_regime=reg_status if market == "idx" else None,
            emitted_set_ids=emitted_sets,
            research_mode=True,
        )

        for d in drafts:
            if i < next_allowed.get(d.direction, 0):
                continue

            outcome = simulate_signal_outcome(
                market=market,
                direction=d.direction,
                entry_min=d.plan.entry_min,
                entry_max=d.plan.entry_max,
                stop_loss=d.plan.stop_loss,
                tp1=d.plan.tp1,
                tp2=d.plan.tp2,
                tp3=d.plan.tp3,
                future_candles=exec_candles[i + 1 :],
                ttl_bars=ttl_bars,
                max_hold_bars=hold_bars,
                missed_ratio=missed_ratio,
                fees_cfg=params.get("fees"),
                apply_fees=True,
                after_tp1=after_tp1_mode,
            )
            if outcome.outcome == "NO_FILL":
                continue

            bars_held = 1
            if outcome.exit_ts_ms is not None and outcome.filled_ts_ms is not None and exec_dur > 0:
                bars_held = max(1, int(round((outcome.exit_ts_ms - outcome.filled_ts_ms) / exec_dur)))

            rb = d.rule_breakdown or {}
            subs = rb.get("technical_sub_scores", {})
            raw = rb.get("raw_features", {})
            tp1_first = 1 if (outcome.tp1_hit or outcome.outcome in {"TP1_BE", "TP2_BE", "TP3"}) else 0

            rows.append(
                {
                    "market": market,
                    "symbol": symbol,
                    "strategy_type": strategy_type,
                    "direction": d.direction,
                    "candle_ts_ms": d.candle_ts_ms,
                    "candle_iso": datetime.fromtimestamp(d.candle_ts_ms / 1000.0, tz=timezone.utc).isoformat(),
                    "tech_score": d.tech_score,
                    "confidence_score": d.confidence_score,
                    "sc_trend_mtf": subs.get("trend_mtf", 0.0),
                    "sc_zone_quality": subs.get("zone_quality", 0.0),
                    "sc_trigger": subs.get("trigger", 0.0),
                    "sc_momentum": subs.get("momentum", 0.0),
                    "sc_room_risk": subs.get("room_risk", 0.0),
                    "sc_participation": subs.get("participation", 0.0),
                    "confluence_count": raw.get("confluence_count", 0),
                    "has_fresh_ob": raw.get("has_fresh_ob", 0),
                    "zone_width_atr": raw.get("zone_width_atr", 0.0),
                    "sr_touches": raw.get("sr_touches", 0),
                    "body_atr": raw.get("body_atr", 0.0),
                    "close_location": raw.get("close_location", 0.0),
                    "vol_ratio": raw.get("vol_ratio", 0.0),
                    "retrace_depth": raw.get("retrace_depth"),
                    "rsi_exec": raw.get("rsi_exec", 50.0),
                    "adx_setup": raw.get("adx_setup", 0.0),
                    "rr_tp2": raw.get("rr_tp2", 0.0),
                    "headroom_r": raw.get("headroom_r"),
                    "sl_atr_mult": raw.get("sl_atr_mult", 0.0),
                    "fees_r": raw.get("fees_r", 0.0),
                    "bos_vol_ratio": raw.get("bos_vol_ratio", 0.0),
                    "obv_slope_exec": raw.get("obv_slope_exec", 0.0),
                    "healthy_pb_vol": raw.get("healthy_pb_vol", 0),
                    "entry_style": raw.get("entry_style", "market_confirm"),
                    "regime_status": reg_status,
                    "funding_rate": None,
                    "fear_greed_index": fng_val,
                    "context_available": False,
                    "outcome": outcome.outcome,
                    "label_tp1_first": tp1_first,
                    "realized_r": outcome.realized_r,
                    "mfe_r": outcome.highest_r_reached,
                    "mae_r": outcome.lowest_r_reached,
                    "bars_held": bars_held,
                }
            )
            next_allowed[d.direction] = i + cooldown_bars

    return rows


def write_dataset_csv(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=DATASET_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def _load_idx_seed_symbols(top_n: int) -> list[str]:
    seed_file = Path(__file__).resolve().parents[1] / "config" / "idx_tickers.txt"
    if not seed_file.exists():
        return ["BBCA.JK", "BBRI.JK", "BMRI.JK", "TLKM.JK", "ASII.JK"]
    codes = [
        line.strip().upper()
        for line in seed_file.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    return [f"{c}.JK" if not c.endswith(".JK") else c for c in codes[:top_n]]


async def _main_async(args: argparse.Namespace) -> None:
    load_env()
    params = load_strategy_params()
    market = args.market
    strategy = args.strategy
    out_path = Path(args.out) if args.out else (DEFAULT_DATASET_DIR / f"dataset_{market}_{strategy}.csv")
    all_rows: list[dict[str, Any]] = []
    t0 = time.monotonic()

    if args.synthetic:
        step = 86_400_000 if market == "idx" else 3_600_000
        for s_idx in range(3):
            c = generate_synthetic_candles(400, step, seed=42 + s_idx)
            all_rows.extend(
                build_dataset_rows_for_symbol(
                    market=market,
                    symbol=f"SYN{s_idx+1}",
                    strategy_type=strategy,
                    exec_candles=c,
                    confirm_candles=c,
                    bias_candles=c,
                    params=params,
                    tick_size=0.01,
                )
            )
    else:
        strat_cfg = params["strategies"][strategy]
        tf_cfg = strat_cfg["crypto_tf"] if market == "crypto" else strat_cfg["idx_tf"]
        regime_tf = "1d" if market == "idx" or strategy == "swing" else "4h"

        if args.symbols:
            symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
        elif market == "crypto":
            cfg = params["stage1_filters"]["crypto"]
            prov = BinanceFuturesProvider(
                min_quote_volume_usd=float(cfg["min_quote_volume_24h_usd"]),
                exclude_bases=set(cfg["exclude_bases"]),
                max_candidates=args.top_n,
            )
            cands = await prov.fetch_universe()
            symbols = [c.symbol for c in cands[: args.top_n]]
        else:
            symbols = _load_idx_seed_symbols(args.top_n)

        fng_map = await fetch_historical_fng_map() if market == "crypto" else {}
        if market == "crypto":
            regime_candles = await fetch_binance_klines_paginated("BTCUSDT", regime_tf, years=args.years)
        else:
            regime_candles = await fetch_idx_5y_candles("^JKSE", years=int(args.years))

        print(f"[E1] Membangun dataset {market.upper()} {strategy} untuk {len(symbols)} simbol ({args.years}y)...", flush=True)
        for idx, sym in enumerate(symbols, start=1):
            ts_sym = time.monotonic()
            if market == "crypto":
                exec_c = await fetch_binance_klines_paginated(sym, str(tf_cfg["exec"]), years=args.years)
                conf_c = await fetch_binance_klines_paginated(sym, str(tf_cfg["confirm"]), years=args.years)
                bias_c = await fetch_binance_klines_paginated(sym, str(tf_cfg["bias"]), years=args.years)
            else:
                exec_c = await fetch_idx_5y_candles(sym, years=int(args.years))
                df_w = resample_weekly(candles_to_df(exec_c)) if exec_c else None
                conf_c = (
                    [Candle(int(r["ts_ms"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), float(r["volume"])) for _, r in df_w.iterrows()]
                    if df_w is not None and len(df_w) >= 25
                    else exec_c
                )
                bias_c = exec_c

            sym_rows = build_dataset_rows_for_symbol(
                market=market,
                symbol=sym,
                strategy_type=strategy,
                exec_candles=exec_c,
                confirm_candles=conf_c,
                bias_candles=bias_c,
                params=params,
                regime_candles=regime_candles,
                regime_tf=regime_tf,
                fng_by_day=fng_map,
            )
            all_rows.extend(sym_rows)
            print(
                f"  [{idx}/{len(symbols)}] {sym:<12} bars={len(exec_c):>5} candidates={len(sym_rows):>4} "
                f"(total={len(all_rows)}, {time.monotonic() - ts_sym:.1f}s)",
                flush=True,
            )

    all_rows.sort(key=lambda r: (int(r["candle_ts_ms"]), str(r["symbol"])))
    write_dataset_csv(out_path, all_rows)
    print(f"[E1] Selesai: {len(all_rows)} baris tersimpan di {out_path} ({time.monotonic() - t0:.1f}s)")


def main() -> None:
    p = argparse.ArgumentParser(description="Tahap C E1 — Historical Research Dataset Builder")
    p.add_argument("--market", choices=["crypto", "idx"], default="crypto")
    p.add_argument("--strategy", choices=["intraday", "breakout", "swing"], default="breakout")
    p.add_argument("--symbols", default="", help="Optional comma-separated symbols (overrides --top-n)")
    p.add_argument("--top-n", type=int, default=20, help="Number of liquid symbols to include")
    p.add_argument("--years", type=float, default=2.0, help="History window in years (crypto 2-3y, idx 5y)")
    p.add_argument("--out", default="", help="Optional output CSV path")
    p.add_argument("--synthetic", action="store_true", help="Offline synthetic smoke mode")
    args = p.parse_args()
    asyncio.run(_main_async(args))


if __name__ == "__main__":
    main()
