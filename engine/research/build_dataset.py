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
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import yfinance as yf

from engine.backtest.cli import _bars_for_strategy, tf_duration_ms
from engine.config_loader import get_research_dir, load_env, load_strategy_params
from engine.evaluation.simulator import simulate_signal_outcome
from engine.evaluation.validity import effective_missed_ratio, entry_style_of
from engine.indicators.regime import (
    classify_bar_regime,
    update_regime_with_hysteresis,
)
from engine.indicators.resample import resample_weekly
from engine.indicators.ta_core import add_core_indicators, candles_to_df
from engine.providers.base import Candle
from engine.providers.binance_futures_provider import BinanceFuturesProvider
from engine.research.ablation_v11 import generate_synthetic_candles
from engine.strategies.pipeline_v11 import evaluate_strategy_v11

logger = logging.getLogger(__name__)
DEFAULT_DATASET_DIR = get_research_dir()
DEFAULT_CACHE_DIR = DEFAULT_DATASET_DIR / "cache"

DATASET_COLUMNS = [
    "market",
    "symbol",
    "strategy_type",
    "strategy_version",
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
    "filled",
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
    max_bars: int | None = None,
) -> list[Candle]:
    """
    E1: Fetches multi-year closed Binance klines via startTime pagination (vision mirror fallback).

    `max_bars=None` (default) fetches the FULL requested window. The old hard cap of 40,000 bars
    cut 15m history to ~13.7 months even when `--years 2` was requested.
    """
    dur_ms = tf_duration_ms(timeframe)
    if max_bars is None:
        max_bars = int(years * 365 * 86_400_000 / dur_ms) + 2_000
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


def ohlcv_cache_path(
    market: str,
    symbol: str,
    timeframe: str,
    years: float,
    *,
    cache_dir: Path | None = None,
) -> Path:
    safe_sym = symbol.replace("/", "_").replace("^", "IDX_")
    years_tag = f"{years:g}y"
    base = cache_dir or DEFAULT_CACHE_DIR
    return base / f"{market}_{safe_sym}_{timeframe}_{years_tag}.csv"


def load_candles_cache(path: Path) -> list[Candle] | None:
    """Loads cached OHLCV candles from CSV if present and non-empty."""
    if not path.exists() or path.stat().st_size == 0:
        return None
    out: list[Candle] = []
    try:
        with path.open("r", newline="", encoding="utf-8") as fh:
            reader = csv.reader(fh)
            next(reader, None)  # header
            for row in reader:
                if len(row) < 6:
                    continue
                out.append(
                    Candle(
                        ts_ms=int(row[0]),
                        open=float(row[1]),
                        high=float(row[2]),
                        low=float(row[3]),
                        close=float(row[4]),
                        volume=float(row[5]),
                    )
                )
    except Exception as exc:
        logger.warning("Failed reading OHLCV cache %s: %s", path, exc)
        return None
    return out or None


def save_candles_cache(path: Path, candles: list[Candle]) -> Path:
    """Atomically writes OHLCV candles to a local CSV cache file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".csv.tmp")
    with tmp_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["ts_ms", "open", "high", "low", "close", "volume"])
        for c in candles:
            writer.writerow([c.ts_ms, c.open, c.high, c.low, c.close, c.volume])
    tmp_path.replace(path)
    return path


def cache_meta_path(path: Path) -> Path:
    return path.with_suffix(".meta.json")


def cache_covers_window(
    candles: list[Candle],
    *,
    start_ms: int,
    end_ms: int,
    dur_ms: int,
) -> bool:
    """True when cached candles span the requested [start, end] window (with tolerance)."""
    if not candles:
        return False
    window = max(1, end_ms - start_ms)
    tol = max(7 * 86_400_000, int(window * 0.02), 3 * dur_ms)
    return candles[0].ts_ms <= start_ms + tol and candles[-1].ts_ms >= end_ms - tol


def cache_is_trusted(path: Path, *, years: float, max_age_days: float) -> bool:
    """
    A cache written by the uncapped fetcher carries a sidecar meta file. It is trusted (even when a
    young coin/stock has shorter history than requested) as long as it is fresh enough.
    """
    mp = cache_meta_path(path)
    if not mp.exists():
        return False
    try:
        import json

        meta = json.loads(mp.read_text(encoding="utf-8"))
        if float(meta.get("years", 0)) + 1e-9 < years:
            return False
        fetched = datetime.fromisoformat(str(meta["fetched_at"]))
        return (datetime.now(timezone.utc) - fetched).total_seconds() <= max_age_days * 86_400
    except Exception:
        return False


def write_cache_meta(path: Path, *, years: float, n_bars: int) -> None:
    import json

    cache_meta_path(path).write_text(
        json.dumps(
            {"years": years, "n_bars": n_bars, "fetched_at": datetime.now(timezone.utc).isoformat(), "capped": False}
        ),
        encoding="utf-8",
    )


def _fetch_or_load_candles_log(
    path: Path,
    *,
    use_cache: bool,
) -> list[Candle] | None:
    if not use_cache:
        return None
    return load_candles_cache(path)


def _regime_raw_series(reg_all: pd.DataFrame, params: dict[str, Any]) -> list[str]:
    """Raw per-bar regime class computed ONCE on the full regime series (indicators precomputed)."""
    r_cfg = params.get("regime", {})
    kw = dict(
        adx_min=float(r_cfg.get("adx_min", 25.0)),
        move_atr=float(r_cfg.get("move_atr", 1.0)),
        move_bars=int(r_cfg.get("move_bars", 6)),
    )
    return [classify_bar_regime(reg_all, idx=j, **kw) for j in range(len(reg_all))]


def _regime_status_from_raw(raw: list[str], w0: int, w1: int, params: dict[str, Any]) -> str:
    """
    Same result as `evaluate_regime_series(reg_all.iloc[w0:w1], params).status`: a bar's raw class
    only reads rows [pos - move_bars, pos], which lie inside the window for every bar the
    hysteresis loop visits, so the full-series raw class at w0+pos is identical.
    """
    n = w1 - w0
    if n < 20:
        return "NEUTRAL"
    r_cfg = params.get("regime", {})
    move_bars = int(r_cfg.get("move_bars", 6))
    exit_bars = int(r_cfg.get("exit_bars", 2))
    status, streak = "NEUTRAL", 0
    for pos in range(max(move_bars, n - 60), n):
        status, streak = update_regime_with_hysteresis(status, streak, raw[w0 + pos], exit_bars=exit_bars)
    return status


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
    progress_every: int = 0,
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

    # .copy() consolidates the indicator columns into one memory block, so the per-bar
    # .iloc/.tail windows below are cheap (no repeated pandas block consolidation). Values unchanged.
    edf_all = add_core_indicators(candles_to_df(exec_candles)).copy()
    cdf_all = add_core_indicators(candles_to_df(confirm_candles)).copy() if confirm_candles else None
    bdf_all = add_core_indicators(candles_to_df(bias_candles)).copy() if bias_candles else None
    reg_all = add_core_indicators(candles_to_df(regime_candles)).copy() if regime_candles else None
    htf_cache: dict[str, Any] = {}  # per-symbol; see evaluate_strategy_v11(htf_cache=...)

    c_close = (cdf_all["ts_ms"].to_numpy() + conf_dur) if cdf_all is not None else None
    b_close = (bdf_all["ts_ms"].to_numpy() + bias_dur) if bdf_all is not None else None
    r_close = (reg_all["ts_ms"].to_numpy() + reg_dur) if reg_all is not None else None
    reg_cache: dict[int, str] = {}
    reg_raw = _regime_raw_series(reg_all, params) if reg_all is not None else []

    after_tp1_mode = str(params.get("management", {}).get("after_tp1", "breakeven"))
    emitted_sets: set[str] = set()
    next_allowed: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    total_bars = len(exec_candles) - 2
    t_sym_start = time.monotonic()

    for i in range(start_bar, total_bars):
        if progress_every > 0 and (i - start_bar) > 0 and (i - start_bar) % progress_every == 0:
            done = i - start_bar
            span = max(1, total_bars - start_bar)
            elapsed = time.monotonic() - t_sym_start
            pct = (done / span) * 100.0
            eta = (elapsed / done) * (span - done)
            print(
                f"    [{symbol}] {done}/{span} bars ({pct:4.1f}%) candidates={len(rows)} "
                f"elapsed={elapsed:.1f}s eta~{eta:.0f}s",
                flush=True,
            )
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
                reg_status = _regime_status_from_raw(reg_raw, max(0, re_idx - 100), re_idx, params)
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
            htf_cache=htf_cache,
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
                missed_ratio=effective_missed_ratio(entry_style_of(d.rule_breakdown), params),
                fees_cfg=params.get("fees"),
                apply_fees=True,
                after_tp1=after_tp1_mode,
            )
            filled = 0 if outcome.outcome == "NO_FILL" else 1
            # NO_FILL rows are KEPT (filled=0) so research can measure fill rate per entry_style.
            # Calibration/IC/expectancy must filter `filled == 1` (calibrate_v12 does).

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
                    "strategy_version": d.strategy_version,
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
                    "filled": filled,
                    "label_tp1_first": tp1_first if filled else 0,
                    "realized_r": outcome.realized_r,
                    "mfe_r": outcome.highest_r_reached,
                    "mae_r": outcome.lowest_r_reached,
                    "bars_held": bars_held,
                }
            )
            if filled:
                next_allowed[d.direction] = i + cooldown_bars

    return rows


def write_dataset_csv(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=DATASET_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path


IDX_LIQUID_FALLBACK = [
    "BBCA", "BBRI", "BMRI", "BBNI", "TLKM", "ASII", "AMMN", "BREN", "GOTO", "ADRO",
    "ANTM", "MDKA", "UNTR", "ICBP", "INDF", "CPIN", "PGAS", "PTBA", "ITMG", "MEDC",
    "INCO", "BRIS", "KLBF", "UNVR", "AMRT", "TPIA", "BRPT", "SMGR", "EXCL", "ISAT",
    "TOWR", "INKP", "AKRA", "MBMA", "NCKL", "ARTO", "BUKA", "CTRA", "BSDE", "PWON",
    "JSMR", "MAPI", "ACES", "ERAA", "HRUM", "INTP", "TKIM", "MIKA", "ESSA", "SIDO",
]


async def _load_idx_liquid_symbols(top_n: int, params: dict[str, Any], cache_dir: Path) -> list[str]:
    """
    IDX research universe ranked by 20-day average traded value (Rp), not alphabetically.

    The old seed loader took the first N lines of idx_tickers.txt (A-tickers only), which produced
    a 2-row IDX swing dataset. This applies the same stage-1 liquidity filter as the live runner
    (price >= min, value >= min, FCA excluded when Supabase is reachable) and caches the ranking
    for 7 days. NOTE: ranking uses CURRENT liquidity -> survivorship/look-ahead bias in research.
    """
    import json

    rank_path = cache_dir / "idx_liquidity_rank.json"
    if rank_path.exists():
        try:
            data = json.loads(rank_path.read_text(encoding="utf-8"))
            age = datetime.now(timezone.utc) - datetime.fromisoformat(data["computed_at"])
            if age.total_seconds() <= 7 * 86_400 and len(data.get("codes", [])) >= min(top_n, 10):
                return [f"{c}.JK" for c in data["codes"][:top_n]]
        except Exception:
            pass

    cfg = params["stage1_filters"]["idx"]
    fca: set[str] = set()
    try:
        from engine.storage.supabase_repo import SupabaseRepo

        repo = SupabaseRepo()
        if repo.enabled:
            fca = set(repo.fetch_reference_list("FCA") or set())
    except Exception as exc:
        logger.warning("FCA list unavailable (%r); FCA stocks are not excluded", exc)

    codes: list[str] = []
    try:
        from engine.providers.yfinance_idx import YFinanceIdxProvider

        prov = YFinanceIdxProvider(
            chunk_size=int(cfg.get("batch_chunk_size", 45)),
            chunk_delay_sec=float(cfg.get("batch_delay_sec", 2.5)),
            min_avg_daily_value_idr=float(cfg["min_avg_daily_value_20d_idr"]),
            min_price_idr=float(cfg["min_price_idr"]),
            fca_codes=fca,
            include_illiquid=False,
        )
        print("[E1] Ranking likuiditas IDX (download 1D semua saham, ~1-3 menit)...", flush=True)
        cands, _ = await prov.fetch_universe_with_1d_candles()
        codes = [c.base_code for c in cands if c.is_liquid]
    except Exception as exc:
        logger.warning("IDX liquidity ranking failed (%r); using static liquid fallback list", exc)

    if len(codes) < min(top_n, 10):
        print("[E1] PERINGATAN: ranking likuiditas gagal -> pakai daftar statis saham likuid.", flush=True)
        codes = [c for c in IDX_LIQUID_FALLBACK if c not in fca]
    else:
        rank_path.parent.mkdir(parents=True, exist_ok=True)
        rank_path.write_text(
            json.dumps({"computed_at": datetime.now(timezone.utc).isoformat(), "codes": codes}), encoding="utf-8"
        )
    return [f"{c}.JK" for c in codes[:top_n]]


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


def payload_fingerprint(payload: dict[str, Any]) -> str:
    """Identifies everything that determines one symbol's rows (code version via strategy_version+params)."""
    import hashlib
    import json

    def _span(c: list[Candle] | None) -> list[Any]:
        if not c:
            return [0, 0, 0, 0.0]
        return [len(c), c[0].ts_ms, c[-1].ts_ms, c[-1].close]

    exec_c = payload["exec_candles"]
    last_day = (
        datetime.fromtimestamp(exec_c[-1].ts_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if exec_c else ""
    )
    fng = sorted((k, v) for k, v in (payload.get("fng_by_day") or {}).items() if k <= last_day)
    blob = json.dumps(
        {
            "fmt": 2,
            "market": payload["market"],
            "symbol": payload["symbol"],
            "strategy": payload["strategy_type"],
            "params": payload["params"],
            "exec": _span(exec_c),
            "conf": _span(payload.get("confirm_candles")),
            "bias": _span(payload.get("bias_candles")),
            "regime": _span(payload.get("regime_candles")),
            "regime_tf": payload.get("regime_tf"),
            "fng": fng,
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def _part_paths(parts_dir: Path, symbol: str) -> tuple[Path, Path]:
    safe = symbol.replace("/", "_").replace("^", "IDX_")
    return parts_dir / f"{safe}.csv", parts_dir / f"{safe}.json"


def load_symbol_part(parts_dir: Path, payload: dict[str, Any], fingerprint: str) -> list[dict[str, Any]] | None:
    """Returns saved rows for a symbol when its fingerprint matches (resume after interruption)."""
    import json

    csv_p, meta_p = _part_paths(parts_dir, str(payload["symbol"]))
    if not (csv_p.exists() and meta_p.exists()):
        return None
    try:
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        if meta.get("fingerprint") != fingerprint:
            return None
        with csv_p.open("r", newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        return rows if len(rows) == int(meta.get("n_rows", -1)) else None
    except Exception:
        return None


def save_symbol_part(parts_dir: Path, symbol: str, rows: list[dict[str, Any]], fingerprint: str) -> None:
    import json

    parts_dir.mkdir(parents=True, exist_ok=True)
    csv_p, meta_p = _part_paths(parts_dir, symbol)
    tmp = csv_p.with_suffix(".csv.tmp")
    write_dataset_csv(tmp, rows)
    tmp.replace(csv_p)
    meta_p.write_text(
        json.dumps({"fingerprint": fingerprint, "n_rows": len(rows), "saved_at": datetime.now(timezone.utc).isoformat()}),
        encoding="utf-8",
    )


def _eval_symbol_worker(payload: dict[str, Any]) -> tuple[str, int, float, list[dict[str, Any]]]:
    """Top-level picklable worker for ProcessPoolExecutor (1 symbol per task)."""
    t0 = time.monotonic()
    sym = str(payload["symbol"])
    exec_c: list[Candle] = payload["exec_candles"]
    sym_rows = build_dataset_rows_for_symbol(
        market=payload["market"],
        symbol=sym,
        strategy_type=payload["strategy_type"],
        exec_candles=exec_c,
        confirm_candles=payload["confirm_candles"],
        bias_candles=payload["bias_candles"],
        params=payload["params"],
        regime_candles=payload["regime_candles"],
        regime_tf=payload["regime_tf"],
        fng_by_day=payload["fng_by_day"],
        progress_every=int(payload.get("progress_every", 0)),
    )
    return sym, len(exec_c), time.monotonic() - t0, sym_rows


async def _fetch_or_download_candles(
    *,
    market: str,
    symbol: str,
    timeframe: str,
    years: float,
    cache_dir: Path,
    use_cache: bool,
    cache_max_age_days: float = 30.0,
) -> tuple[list[Candle], str]:
    cpath = ohlcv_cache_path(market, symbol, timeframe, years, cache_dir=cache_dir)
    cached = _fetch_or_load_candles_log(cpath, use_cache=use_cache)
    if cached is not None:
        if cache_is_trusted(cpath, years=years, max_age_days=cache_max_age_days):
            return cached, "CACHE"
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        start_ms = now_ms - int(years * 365 * 86_400_000)
        dur_ms = tf_duration_ms(timeframe)
        end_ms = now_ms - (5 * 86_400_000 if market == "idx" else 2 * dur_ms)
        if cache_covers_window(cached, start_ms=start_ms, end_ms=end_ms, dur_ms=dur_ms):
            return cached, "CACHE"
        # Old caches (40k-bar cap era) stop ~10 months early -> refetch the full window.
        logger.info("Cache %s does not cover the %sy window; refetching", cpath.name, years)
    if market == "crypto":
        candles = await fetch_binance_klines_paginated(symbol, timeframe, years=years)
    else:
        candles = await fetch_idx_5y_candles(symbol, years=int(max(1, round(years))))
    if use_cache and candles:
        save_candles_cache(cpath, candles)
        write_cache_meta(cpath, years=years, n_bars=len(candles))
    return candles, "DL"


def _resolve_workers(requested: int) -> int:
    if requested > 0:
        return requested
    return max(1, min(4, (os.cpu_count() or 2) - 1))


async def _main_async(args: argparse.Namespace) -> None:
    load_env()
    params = load_strategy_params()
    market = args.market
    strategy = args.strategy
    out_path = Path(args.out) if args.out else (DEFAULT_DATASET_DIR / f"dataset_{market}_{strategy}.csv")
    cache_dir = Path(args.cache_dir) if args.cache_dir else DEFAULT_CACHE_DIR
    use_cache = not bool(args.no_cache)
    workers = _resolve_workers(int(args.workers))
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
            symbols = await _load_idx_liquid_symbols(args.top_n, params, cache_dir)
            print(
                "[E1] PERINGATAN SURVIVORSHIP BIAS: universe IDX diambil dari saham yang likuid HARI INI; "
                "saham yang delisting/turun likuiditas di masa lalu tidak ikut -> hasil backtest cenderung optimis.",
                flush=True,
            )

        print(
            f"[E1] Membangun dataset {market.upper()} {strategy} untuk {len(symbols)} simbol "
            f"({args.years}y) | workers={workers} | cache={'ON' if use_cache else 'OFF'}",
            flush=True,
        )

        fng_map = await fetch_historical_fng_map() if market == "crypto" else {}
        if market == "crypto":
            regime_candles, reg_src = await _fetch_or_download_candles(
                market="crypto",
                symbol="BTCUSDT",
                timeframe=regime_tf,
                years=args.years,
                cache_dir=cache_dir,
                use_cache=use_cache,
            )
            print(f"[E1] Regime BTCUSDT {regime_tf}: {len(regime_candles)} bars [{reg_src}]", flush=True)
        else:
            regime_candles, reg_src = await _fetch_or_download_candles(
                market="idx",
                symbol="^JKSE",
                timeframe="1d",
                years=args.years,
                cache_dir=cache_dir,
                use_cache=use_cache,
            )
            print(f"[E1] Regime ^JKSE 1d: {len(regime_candles)} bars [{reg_src}]", flush=True)

        # Stage 1: Fetch & cache OHLCV sequentially per symbol (safe against rate limits)
        payloads: list[dict[str, Any]] = []
        t_fetch = time.monotonic()
        for idx, sym in enumerate(symbols, start=1):
            ts_sym = time.monotonic()
            if market == "crypto":
                exec_c, e_src = await _fetch_or_download_candles(
                    market="crypto", symbol=sym, timeframe=str(tf_cfg["exec"]),
                    years=args.years, cache_dir=cache_dir, use_cache=use_cache,
                )
                conf_c, c_src = await _fetch_or_download_candles(
                    market="crypto", symbol=sym, timeframe=str(tf_cfg["confirm"]),
                    years=args.years, cache_dir=cache_dir, use_cache=use_cache,
                )
                bias_c, b_src = await _fetch_or_download_candles(
                    market="crypto", symbol=sym, timeframe=str(tf_cfg["bias"]),
                    years=args.years, cache_dir=cache_dir, use_cache=use_cache,
                )
                src_tag = f"{e_src}/{c_src}/{b_src}"
            else:
                exec_c, e_src = await _fetch_or_download_candles(
                    market="idx", symbol=sym, timeframe="1d",
                    years=args.years, cache_dir=cache_dir, use_cache=use_cache,
                )
                df_w = resample_weekly(candles_to_df(exec_c)) if exec_c else None
                conf_c = (
                    [Candle(int(r["ts_ms"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), float(r["volume"])) for _, r in df_w.iterrows()]
                    if df_w is not None and len(df_w) >= 25
                    else exec_c
                )
                bias_c = exec_c
                src_tag = e_src

            print(
                f"  [fetch {idx}/{len(symbols)}] {sym:<12} exec={len(exec_c):>5} "
                f"conf={len(conf_c):>5} bias={len(bias_c):>5} [{src_tag}] ({time.monotonic() - ts_sym:.1f}s)",
                flush=True,
            )
            payloads.append(
                {
                    "market": market,
                    "symbol": sym,
                    "strategy_type": strategy,
                    "exec_candles": exec_c,
                    "confirm_candles": conf_c,
                    "bias_candles": bias_c,
                    "params": params,
                    "regime_candles": regime_candles,
                    "regime_tf": regime_tf,
                    "fng_by_day": fng_map,
                    "progress_every": 5000 if workers == 1 else 0,
                }
            )

        print(f"[E1] Stage 1 fetch selesai dalam {time.monotonic() - t_fetch:.1f}s. Mulai evaluasi...", flush=True)

        # Stage 2: Multi-core CPU evaluation per symbol, saving each finished symbol so an
        # interrupted run resumes from where it stopped (unless --no-resume).
        parts_dir = out_path.with_name(out_path.stem + "_parts")
        fingerprints = {str(p["symbol"]): payload_fingerprint(p) for p in payloads}
        todo: list[dict[str, Any]] = []
        resumed = 0
        for p in payloads:
            saved = None if args.no_resume else load_symbol_part(parts_dir, p, fingerprints[str(p["symbol"])])
            if saved is None:
                todo.append(p)
            else:
                all_rows.extend(saved)
                resumed += 1
        if resumed:
            print(f"[E1] Lanjut dari simpanan: {resumed} simbol sudah selesai sebelumnya, sisa {len(todo)}.", flush=True)

        t_eval = time.monotonic()
        done_count = 0
        total_syms = len(todo)

        def _on_done(sym: str, n_bars: int, sym_sec: float, sym_rows: list[dict[str, Any]]) -> None:
            nonlocal done_count
            save_symbol_part(parts_dir, sym, sym_rows, fingerprints[sym])
            done_count += 1
            all_rows.extend(sym_rows)
            elapsed_eval = time.monotonic() - t_eval
            eta = (elapsed_eval / done_count) * (total_syms - done_count)
            print(
                f"  [eval {done_count}/{total_syms}] {sym:<12} bars={n_bars:>5} "
                f"candidates={len(sym_rows):>4} (total={len(all_rows)}, {sym_sec:.1f}s, eta~{eta:.0f}s)",
                flush=True,
            )

        if workers <= 1 or total_syms <= 1:
            for p in todo:
                _on_done(*_eval_symbol_worker(p))
        elif total_syms:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(_eval_symbol_worker, p) for p in todo]
                for fut in as_completed(futures):
                    _on_done(*fut.result())

    all_rows.sort(key=lambda r: (int(r["candle_ts_ms"]), str(r["symbol"])))
    write_dataset_csv(out_path, all_rows)
    print(f"[E1] Selesai: {len(all_rows)} baris tersimpan di {out_path} ({time.monotonic() - t0:.1f}s)", flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description="Tahap C E1 — Historical Research Dataset Builder")
    p.add_argument("--market", choices=["crypto", "idx"], default="crypto")
    p.add_argument("--strategy", choices=["intraday", "breakout", "swing"], default="breakout")
    p.add_argument("--symbols", default="", help="Optional comma-separated symbols (overrides --top-n)")
    p.add_argument("--top-n", type=int, default=20, help="Number of liquid symbols to include")
    p.add_argument("--years", type=float, default=2.0, help="History window in years (crypto 2-3y, idx 5y)")
    p.add_argument("--workers", type=int, default=0, help="Worker processes (0 = auto, capped at 4)")
    p.add_argument("--cache-dir", default="", help="Optional OHLCV local cache directory")
    p.add_argument("--no-cache", action="store_true", help="Disable local OHLCV cache")
    p.add_argument("--out", default="", help="Optional output CSV path")
    p.add_argument("--synthetic", action="store_true", help="Offline synthetic smoke mode")
    p.add_argument("--no-resume", action="store_true", help="Ignore per-symbol saved results and evaluate everything again")
    args = p.parse_args()
    asyncio.run(_main_async(args))


if __name__ == "__main__":
    main()
