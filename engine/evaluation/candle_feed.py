from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

from engine.evaluation.smc_forward import is_smc_3profile_signal, step_smc_forward_test
from engine.evaluation.trend_forward import step_trend_forward_test
from engine.evaluation.forward_test import step_forward_test
from engine.notifications.dispatcher import extract_signal_outcome_event
from engine.providers.base import Candle
from engine.providers.binance_futures_provider import BinanceFuturesProvider

logger = logging.getLogger(__name__)
WIB = ZoneInfo("Asia/Jakarta")

TF_MS: dict[str, int] = {
    "5m": 5 * 60 * 1000,
    "15m": 15 * 60 * 1000,
    "1h": 60 * 60 * 1000,
    "4h": 4 * 60 * 60 * 1000,
    "1d": 24 * 60 * 60 * 1000,
    "1w": 7 * 24 * 60 * 60 * 1000,
}

IDX_CLOSE_WIB = time(16, 15)


def _parse_iso_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def candle_close_dt(candle: Candle, market: str, timeframe: str) -> datetime:
    """Returns the UTC close timestamp of a closed candle."""
    if market == "idx" and timeframe == "1d":
        d_wib = datetime.fromtimestamp(candle.ts_ms / 1000.0, tz=WIB).date()
        return datetime.combine(d_wib, IDX_CLOSE_WIB, tzinfo=WIB).astimezone(timezone.utc)
    tf_ms = TF_MS.get(timeframe, TF_MS["5m"])
    return datetime.fromtimestamp((candle.ts_ms + tf_ms) / 1000.0, tz=timezone.utc)


def filter_closed_candles(
    candles: list[Candle],
    *,
    market: str,
    timeframe: str,
    since_ts_ms: int,
    now_utc: datetime | None = None,
) -> list[Candle]:
    """
    Filters `candles` to strictly CLOSED bars at or after `since_ts_ms`, sorted ascending
    and deduplicated by open timestamp `ts_ms`.
    - [KRIPTO]: closed when `ts_ms + tf_ms <= now_utc_ms`.
    - [IDX] 1d: today's bar is considered closed only at/after 16:15 WIB.
    """
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_ms = int(now.timestamp() * 1000)
    now_wib = now.astimezone(WIB)
    tf_ms = TF_MS.get(timeframe, TF_MS["5m"])

    by_ts: dict[int, Candle] = {}
    for c in candles:
        if c.ts_ms < since_ts_ms:
            continue
        if market == "idx" and timeframe == "1d":
            c_date = datetime.fromtimestamp(c.ts_ms / 1000.0, tz=WIB).date()
            if c_date > now_wib.date():
                continue
            if c_date == now_wib.date() and now_wib.time() < IDX_CLOSE_WIB:
                continue
        else:
            if c.ts_ms + tf_ms > now_ms:
                continue
        by_ts[c.ts_ms] = c

    return [by_ts[ts] for ts in sorted(by_ts.keys())]


async def fetch_closed_candles(
    market: str,
    symbol: str,
    timeframe: str,
    since_ts_ms: int,
    *,
    provider: BinanceFuturesProvider | None = None,
    now_utc: datetime | None = None,
) -> list[Candle]:
    """
    Fetches CLOSED candles for one symbol sorted ascending from `since_ts_ms`.
    - [KRIPTO]: BinanceFuturesProvider.fetch_ohlcv (e.g. 5m).
    - [IDX]: yfinance 1d download.
    """
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if market == "crypto":
        prov = provider or BinanceFuturesProvider()
        tf_ms = TF_MS.get(timeframe, TF_MS["5m"])
        now_ms = int(now.timestamp() * 1000)
        bars_needed = max(20, int((max(0, now_ms - since_ts_ms)) // tf_ms) + 5)
        limit = min(1000, bars_needed)
        raw = await prov.fetch_ohlcv(symbol, timeframe, limit=limit)
        return filter_closed_candles(
            raw, market=market, timeframe=timeframe, since_ts_ms=since_ts_ms, now_utc=now
        )

    batch = await fetch_idx_closed_candles_batch([symbol], since_ts_ms, now_utc=now)
    return batch.get(symbol, [])


async def fetch_idx_closed_candles_batch(
    symbols: list[str],
    since_ts_ms: int,
    *,
    now_utc: datetime | None = None,
) -> dict[str, list[Candle]]:
    """
    Batch-downloads closed 1D candles via `yf.download` ONLY for IDX symbols
    that have PENDING/OPEN rows. Today's bar is included only after 16:15 WIB.
    """
    unique = sorted({s for s in symbols if s})
    if not unique:
        return {}

    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    days_back = max(5, int((now.timestamp() * 1000 - since_ts_ms) // TF_MS["1d"]) + 7)
    period = "1mo" if days_back <= 28 else ("3mo" if days_back <= 85 else "1y")

    try:
        df = await asyncio.to_thread(
            yf.download,
            tickers=unique if len(unique) > 1 else unique[0],
            period=period,
            interval="1d",
            group_by="ticker",
            progress=False,
            threads=False,
        )
    except Exception as exc:
        logger.warning("IDX candle_feed batch yf.download failed: %r", exc)
        return {}

    if df is None or df.empty:
        return {}

    out: dict[str, list[Candle]] = {}
    for sym in unique:
        sub = df[sym] if len(unique) > 1 and sym in df else (df if len(unique) == 1 else None)
        if sub is None or sub.empty:
            continue
        sub = sub.dropna(subset=["Open", "High", "Low", "Close"])
        raw = [
            Candle(
                ts_ms=int(pd.Timestamp(ts).timestamp() * 1000),
                open=float(r["Open"]),
                high=float(r["High"]),
                low=float(r["Low"]),
                close=float(r["Close"]),
                volume=float(r.get("Volume", 0) or 0),
            )
            for ts, r in sub.iterrows()
        ]
        out[sym] = filter_closed_candles(
            raw, market="idx", timeframe="1d", since_ts_ms=since_ts_ms, now_utc=now
        )
    return out


def select_candles_for_signal(
    candles: list[Candle],
    *,
    market: str,
    timeframe: str,
    created_at_iso: str,
    candle_time_iso: str | None = None,
    last_eval_candle_ts_iso: str | None = None,
) -> list[Candle]:
    """
    Selects closed candles eligible for evaluating a signal per PLAN_V1.1.md M1:
    - If `last_eval_candle_ts` is set: only candles whose close timestamp > `last_eval_candle_ts`.
    - Otherwise:
      - [KRIPTO]: first 5m candle opened at or after `signals.created_at`.
      - [IDX]: first daily candle strictly after the WIB date of `signals.candle_time` (or `created_at`).
    """
    last_eval_dt = _parse_iso_utc(last_eval_candle_ts_iso) if last_eval_candle_ts_iso else None
    created_dt = _parse_iso_utc(created_at_iso)
    created_ms = int(created_dt.timestamp() * 1000)
    sig_candle_dt = _parse_iso_utc(candle_time_iso) if candle_time_iso else created_dt
    sig_candle_date_wib = sig_candle_dt.astimezone(WIB).date()

    eligible: list[Candle] = []
    for c in sorted(candles, key=lambda x: x.ts_ms):
        c_close = candle_close_dt(c, market, timeframe)
        if last_eval_dt is not None:
            if c_close <= last_eval_dt:
                continue
        else:
            if market == "idx" and timeframe == "1d":
                c_date_wib = datetime.fromtimestamp(c.ts_ms / 1000.0, tz=WIB).date()
                if c_date_wib <= sig_candle_date_wib:
                    continue
            else:
                if c.ts_ms < created_ms:
                    continue
        eligible.append(c)
    return eligible


def evaluate_perf_on_candles(
    signal: dict[str, Any],
    perf: dict[str, Any],
    candles: list[Candle],
    *,
    timeframe: str,
    fees_cfg: dict[str, Any] | None = None,
    missed_ratio: float = 0.45,
) -> tuple[dict[str, Any] | None, list[tuple[str, float, float | None]]]:
    """
    Steps `step_forward_test` sequentially across newly closed candles for one
    `signal_performance` row. Returns `(update_payload_or_None, triggered_events)`.
    Each event tuple is `(event_name, candle_close_price, realized_r_or_None)`.
    Idempotent: re-running with no new closed candles returns `(None, [])`.
    """
    market = str(signal["market"])
    eligible = select_candles_for_signal(
        candles,
        market=market,
        timeframe=timeframe,
        created_at_iso=str(signal["created_at"]),
        candle_time_iso=signal.get("candle_time"),
        last_eval_candle_ts_iso=perf.get("last_eval_candle_ts"),
    )
    if not eligible:
        return None, []

    working_perf = dict(perf)
    merged: dict[str, Any] = {}
    events: list[tuple[str, float, float | None]] = []

    for c in eligible:
        close_dt = candle_close_dt(c, market, timeframe)
        if str(signal.get("strategy_type") or "").startswith("trend_"):
            upd = step_trend_forward_test(
                signal,
                working_perf,
                candle_open=c.open,
                candle_high=c.high,
                candle_low=c.low,
                candle_close=c.close,
                candle_close_ms=int(close_dt.timestamp() * 1000),
                now=close_dt,
                fees_cfg=fees_cfg,
            )
        elif is_smc_3profile_signal(signal):
            upd = step_smc_forward_test(
                signal,
                working_perf,
                candle_open=c.open,
                candle_high=c.high,
                candle_low=c.low,
                candle_close=c.close,
                now=close_dt,
            )
        else:
            upd = step_forward_test(
                signal,
                working_perf,
                candle_open=c.open,
                candle_high=c.high,
                candle_low=c.low,
                candle_close=c.close,
                now=close_dt,
                fees_cfg=fees_cfg,
                missed_ratio=missed_ratio,
            )
        merged["last_eval_candle_ts"] = close_dt.isoformat()
        working_perf["last_eval_candle_ts"] = close_dt.isoformat()

        if upd:
            merged.update(upd)
            working_perf.update(upd)
            evt = extract_signal_outcome_event(upd)
            if evt:
                events.append((evt, c.close, upd.get("realized_r")))

        if str(working_perf.get("outcome")) not in {"PENDING", "OPEN"}:
            break

    return merged, events
