from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import os
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from engine.config_loader import get_data_dir, load_env, load_strategy_params
from engine.evaluation.candle_feed import (
    IDX_CLOSE_WIB,
    evaluate_perf_on_candles,
    fetch_closed_candles,
    fetch_idx_closed_candles_batch,
    select_candles_for_signal,
)
from engine.evaluation.trade_monitor import evaluate_active_trade
from engine.evaluation.validity import compute_signal_deadlines, evaluate_signal_validity
from engine.indicators.ta_core import candles_to_df
from engine.providers.binance_futures_provider import BinanceFuturesProvider
from engine.providers.sentiment_provider import CryptoSentimentProvider
from engine.providers.yfinance_idx import YFinanceIdxProvider, get_idx_session_status
from engine.runners.maintenance import run_daily_maintenance, run_weekly_pg_dump
from engine.storage.local_ohlcv_cache import LocalDataCache
from engine.storage.supabase_repo import SupabaseRepo
from engine.strategies.multi_strategy import apply_context, evaluate_strategy
from engine.strategies.scorer import score_crypto_sentiment, score_idx_fundamental

from engine.notifications.dispatcher import (
    dispatch_active_trade_telegram,
    dispatch_new_signal_notifications,
    dispatch_signal_outcome_notifications,
    run_idx_next_day_email_digest,
)

logging.basicConfig(
    level=os.getenv("ENGINE_LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("engine.runner")
WIB = ZoneInfo("Asia/Jakarta")


async def _publish_drafts(
    *,
    repo: SupabaseRepo,
    asset_id: str,
    drafts: list[Any],
    params: dict[str, Any],
    holiday_dates: set[str] | None = None,
    is_next_day_plan: bool = False,
) -> int:
    published = 0
    now = datetime.now(timezone.utc)
    for draft in drafts:
        strat_cfg = params["strategies"][draft.strategy_type]
        cd_min = int(strat_cfg.get("cooldown_minutes", 120))
        if repo.has_active_or_cooldown_signal(
            asset_id,
            draft.strategy_type,
            draft.direction,
            cd_min,
            candle_ts_ms=draft.candle_ts_ms,
        ):
            continue
        candle_dt = datetime.fromtimestamp(draft.candle_ts_ms / 1000.0, tz=timezone.utc)
        delay_sec = max(0, int((now - candle_dt).total_seconds()))
        expires_at, max_hold = compute_signal_deadlines(
            market=draft.market,
            strategy_type=draft.strategy_type,
            created_at=now,
            strategy_cfg=strat_cfg,
            holiday_dates=holiday_dates,
        )
        sig_id = repo.insert_signal_with_perf(
            asset_id=asset_id,
            draft=draft,
            data_delay_seconds=delay_sec,
            expires_at=expires_at,
            max_hold_until=max_hold,
            is_next_day_plan=is_next_day_plan,
        )
        if sig_id:
            published += 1
            await dispatch_new_signal_notifications(
                repo=repo,
                asset_id=asset_id,
                signal_id=sig_id,
                draft=draft,
                cooldown_minutes=cd_min,
            )
            logger.info(
                "Published signal %s [%s %s %s %s] skor=%.1f",
                sig_id[:8],
                draft.market.upper(),
                draft.symbol,
                draft.strategy_type,
                draft.direction,
                draft.confidence_score,
            )
    return published


def classify_crypto_tier(avg_daily_value: float | None, min_quote_volume_usd: float) -> str:
    """B8: coins with 24h quote volume below threshold are scanned as tier='watchlist'."""
    if avg_daily_value is not None and float(avg_daily_value) >= float(min_quote_volume_usd):
        return "signal"
    return "watchlist"


def is_idx_eligible_for_eval(asset: Any, idx_cfg: dict[str, Any]) -> bool:
    """B8: IDX assets that are FCA, below min_price_idr, or below min_avg_daily_value_20d_idr are skipped."""
    if bool(idx_cfg.get("exclude_fca", True)) and bool(getattr(asset, "is_fca", False)):
        return False
    min_price = float(idx_cfg.get("min_price_idr", 51))
    min_val = float(idx_cfg.get("min_avg_daily_value_20d_idr", 1_000_000_000))
    last_price = getattr(asset, "last_price", None)
    avg_val = getattr(asset, "avg_daily_value", None)
    if last_price is None or float(last_price) < min_price:
        return False
    if avg_val is None or float(avg_val) < min_val:
        return False
    return True


async def run_crypto_cycle(
    params: dict[str, Any],
    cache: LocalDataCache,
    repo: SupabaseRepo,
) -> int:
    cfg = params["stage1_filters"]["crypto"]
    min_quote_vol = float(cfg["min_quote_volume_24h_usd"])
    provider = BinanceFuturesProvider(
        min_quote_volume_usd=min_quote_vol,
        exclude_bases=set(cfg["exclude_bases"]),
        max_candidates=None,
        include_illiquid=True,
    )
    candidates = await provider.fetch_universe()
    repo.upsert_assets(candidates)
    assets_map = repo.fetch_assets_map("crypto")

    sentiment = CryptoSentimentProvider()
    fng = await sentiment.fetch_fear_greed()
    sem = asyncio.Semaphore(8)

    async def _scan_one(asset: Any) -> int:
        row = assets_map.get(asset.symbol)
        if not row:
            return 0
        asset_id = str(row["id"])
        tier = classify_crypto_tier(asset.avg_daily_value, min_quote_vol)
        async with sem:
            try:
                c_1h = await provider.fetch_ohlcv(asset.symbol, "1h", limit=160)
                c_4h = await provider.fetch_ohlcv(asset.symbol, "4h", limit=120)
                c_15m = await provider.fetch_ohlcv(asset.symbol, "15m", limit=160)
            except Exception:
                return 0

        df_1h = candles_to_df(c_1h[:-1])
        df_4h = candles_to_df(c_4h[:-1])
        df_15m = candles_to_df(c_15m[:-1])
        published = 0
        raw_drafts: list[Any] = []
        for strat, edf, cdf, bdf in [
            ("intraday", df_15m, df_1h, df_4h),
            ("breakout", df_1h, df_4h, df_4h),
            ("swing", df_4h, df_4h, df_4h),
        ]:
            raw_drafts.extend(
                evaluate_strategy(
                    market="crypto",
                    symbol=asset.symbol,
                    strategy_type=strat,
                    exec_df=edf,
                    confirm_df=cdf,
                    bias_df=bdf,
                    params=params,
                    tick_size=asset.tick_size,
                    sentiment_data=None,
                )
            )
        if raw_drafts:
            snap_dict: dict[str, Any] = {
                "fear_greed_index": fng,
                "price_change_24h_pct": asset.price_change_24h_pct,
            }
            try:
                sym_sent = await sentiment.fetch_symbol_sentiment(asset.symbol)
                snap_dict.update(
                    {
                        "funding_rate": sym_sent.funding_rate,
                        "open_interest_usd": sym_sent.open_interest_usd,
                        "oi_change_24h_pct": sym_sent.oi_change_24h_pct,
                        "long_short_ratio": sym_sent.long_short_ratio,
                        "taker_buy_sell_ratio": sym_sent.taker_buy_sell_ratio,
                    }
                )
            except Exception:
                pass
            enriched = []
            for d in raw_drafts:
                ed = apply_context(d, snap_dict, params)
                if tier == "watchlist":
                    rb = dict(ed.rule_breakdown)
                    rb["liquidity_label"] = "Likuiditas Rendah"
                    ed = dataclasses.replace(ed, tier="watchlist", rule_breakdown=rb)
                enriched.append(ed)
            published += await _publish_drafts(repo=repo, asset_id=asset_id, drafts=enriched, params=params)
        return published

    counts = await asyncio.gather(*(_scan_one(a) for a in candidates))
    new_signals = sum(counts)
    logger.info(
        "Crypto FULL scan analyzed %d pairs, published %d signals (F&G=%s)",
        len(candidates),
        new_signals,
        fng,
    )
    return new_signals


async def run_idx_cycle(
    params: dict[str, Any],
    cache: LocalDataCache,
    repo: SupabaseRepo,
) -> int:
    cfg = params["stage1_filters"]["idx"]
    holidays = repo.fetch_idx_holidays()
    fca_codes = repo.fetch_reference_list("FCA")
    syariah_codes = repo.fetch_reference_list("ISSI")
    provider = YFinanceIdxProvider(
        chunk_size=int(cfg["batch_chunk_size"]),
        chunk_delay_sec=float(cfg["batch_delay_sec"]),
        min_avg_daily_value_idr=float(cfg["min_avg_daily_value_20d_idr"]),
        min_price_idr=float(cfg["min_price_idr"]),
        fca_codes=fca_codes,
        syariah_codes=syariah_codes,
        include_illiquid=True,
    )
    candidates, candles_map = await provider.fetch_universe_with_1d_candles()
    repo.upsert_assets(candidates)
    assets_map = repo.fetch_assets_map("idx")

    now_wib = datetime.now(WIB)
    session = get_idx_session_status(now_wib, holidays)
    is_eod_window = session == "Closed" and now_wib.hour >= 17
    new_signals = 0
    uploaded_snapshots = 0

    for idx_rank, asset in enumerate(candidates):
        row = assets_map.get(asset.symbol)
        if not row:
            continue
        asset_id = str(row["id"])
        candles_1d = candles_map.get(asset.symbol, [])
        if len(candles_1d) < 40:
            continue
        cache.upsert_candles("idx", asset.symbol, "1d", candles_1d)
        if not is_idx_eligible_for_eval(asset, cfg):
            continue

        sector = row.get("sector")
        df_1d = candles_to_df(candles_1d)
        raw_drafts: list[Any] = []
        for strat in ("breakout", "swing"):
            raw_drafts.extend(
                evaluate_strategy(
                    market="idx",
                    symbol=asset.symbol,
                    strategy_type=strat,
                    exec_df=df_1d,
                    confirm_df=df_1d,
                    bias_df=df_1d,
                    params=params,
                    fundamental_data=None,
                    sector=sector,
                )
            )

        asset_published = 0
        if raw_drafts:
            override = repo.fetch_idx_fundamental_override(asset_id)
            merged_fund: dict[str, Any] = {}
            if override:
                for k in ("per", "pbv", "roe_pct", "der", "npm_pct", "eps_growth_yoy_pct", "revenue_growth_yoy_pct", "dividend_yield_pct"):
                    if override.get(k) is not None:
                        merged_fund[k] = override[k]
            enriched = [apply_context(d, merged_fund, params, sector=sector) for d in raw_drafts]
            asset_published += await _publish_drafts(
                repo=repo,
                asset_id=asset_id,
                drafts=enriched,
                params=params,
                holiday_dates=holidays,
                is_next_day_plan=is_eod_window,
            )

        new_signals += asset_published
        # Upload OHLCV snapshot for Top 60 liquid stocks AND any stock that triggered a signal
        if idx_rank < 60 or asset_published > 0:
            repo.upload_ohlcv_snapshot("idx", asset.symbol, "1d", candles_1d)
            uploaded_snapshots += 1

    logger.info(
        "IDX FULL scan analyzed %d stocks, uploaded %d chart snapshots, published %d signals (session=%s)",
        len(candidates),
        uploaded_snapshots,
        new_signals,
        session,
    )
    return new_signals


async def run_candle_eval_cycle(
    params: dict[str, Any],
    repo: SupabaseRepo,
    *,
    market: str,
) -> None:
    """
    M1: Evaluates signal validity, shadow forward-test (`signal_performance`), and active trades
    using strictly CLOSED OHLC candles (Crypto 5m, IDX 1d after 16:15 WIB).
    """
    if not repo.enabled:
        return
    now = datetime.now(timezone.utc)
    missed_ratio = float(params["general"]["missed_progress_ratio"])
    near_sl_ratio = float(params["general"]["near_sl_warning_ratio"])
    tf = "5m" if market == "crypto" else "1d"

    live_signals = [s for s in repo.fetch_live_signals() if str(s.get("market")) == market]
    open_perfs = [
        p
        for p in repo.fetch_open_signal_performances()
        if str((p.get("signals") or {}).get("market")) == market
    ]
    running_trades = [t for t in repo.fetch_running_active_trades() if str(t.get("market")) == market]

    # Collect unique symbols + earliest needed timestamp per symbol
    earliest_ms_by_sym: dict[str, int] = {}

    def _track_sym(sym: str | None, iso_ts: str | None) -> None:
        if not sym or not iso_ts:
            return
        try:
            dt = datetime.fromisoformat(str(iso_ts).replace("Z", "+00:00"))
            ts_ms = int(dt.timestamp() * 1000) - (86_400_000 if market == "idx" else 300_000)
        except ValueError:
            return
        prev = earliest_ms_by_sym.get(sym)
        if prev is None or ts_ms < prev:
            earliest_ms_by_sym[sym] = ts_ms

    for sig in live_signals:
        _track_sym((sig.get("assets") or {}).get("symbol"), sig.get("created_at"))
    for perf in open_perfs:
        sig = perf.get("signals") or {}
        _track_sym((sig.get("assets") or {}).get("symbol"), perf.get("last_eval_candle_ts") or sig.get("created_at"))
    for trade in running_trades:
        _track_sym((trade.get("assets") or {}).get("symbol"), trade.get("opened_at"))

    if not earliest_ms_by_sym:
        return

    candles_by_sym: dict[str, list[Any]] = {}
    if market == "crypto":
        provider = BinanceFuturesProvider()
        sem = asyncio.Semaphore(8)

        async def _load_one(sym: str, since_ms: int) -> None:
            async with sem:
                try:
                    candles_by_sym[sym] = await fetch_closed_candles(
                        "crypto", sym, tf, since_ms, provider=provider, now_utc=now
                    )
                except Exception as exc:
                    logger.warning("Crypto candle_feed fetch failed for %s: %r", sym, exc)

        await asyncio.gather(*(_load_one(s, ms) for s, ms in earliest_ms_by_sym.items()))
    else:
        min_since = min(earliest_ms_by_sym.values())
        candles_by_sym = await fetch_idx_closed_candles_batch(
            list(earliest_ms_by_sym.keys()), min_since, now_utc=now
        )

    # 1. Signal Entry Validity using min low / max high of closed candles since signal created
    for sig in live_signals:
        asset = sig.get("assets") or {}
        sym = str(asset.get("symbol") or "")
        eligible = select_candles_for_signal(
            candles_by_sym.get(sym, []),
            market=market,
            timeframe=tf,
            created_at_iso=str(sig["created_at"]),
            candle_time_iso=sig.get("candle_time"),
        )
        if not eligible:
            continue
        min_low = min(c.low for c in eligible)
        max_high = max(c.high for c in eligible)
        latest_close = eligible[-1].close
        expires_at = datetime.fromisoformat(str(sig["expires_at"]).replace("Z", "+00:00"))
        res = evaluate_signal_validity(
            direction=str(sig["direction"]),
            entry_min=float(sig["entry_min"]),
            entry_max=float(sig["entry_max"]),
            stop_loss=float(sig["stop_loss"]),
            tp1=float(sig["tp1"]),
            current_price=latest_close,
            candle_high=max_high,
            candle_low=min_low,
            now=now,
            expires_at=expires_at,
            missed_ratio=missed_ratio,
            near_sl_ratio=near_sl_ratio,
        )
        if res.status != sig["validity_status"]:
            repo.update_signal_validity(str(sig["id"]), res.status, res.live_rr, res.price_deviation_pct)

    # 2. Shadow Forward-Test Tracker (real closed OHLC bars + last_eval_candle_ts)
    for perf in open_perfs:
        sig = perf.get("signals")
        if not sig:
            continue
        asset = sig.get("assets") or {}
        sym = str(asset.get("symbol") or "")
        update, events = evaluate_perf_on_candles(
            sig,
            perf,
            candles_by_sym.get(sym, []),
            timeframe=tf,
            fees_cfg=params.get("fees"),
            missed_ratio=missed_ratio,
        )
        if update:
            repo.update_signal_performance(str(perf["signal_id"]), update)
            for evt, evt_px, realized_r in events:
                await dispatch_signal_outcome_notifications(
                    repo=repo,
                    signal=sig,
                    event=evt,
                    price=evt_px,
                    realized_r=realized_r,
                )

    # 3. User-Locked Active Trade Monitor using min low / max high of closed candles since opened_at
    for trade in running_trades:
        asset = trade.get("assets") or {}
        sym = str(asset.get("symbol") or "")
        opened_at = str(trade.get("opened_at") or now.isoformat())
        eligible = select_candles_for_signal(
            candles_by_sym.get(sym, []),
            market=market,
            timeframe=tf,
            created_at_iso=opened_at,
        )
        if not eligible:
            continue
        min_low = min(c.low for c in eligible)
        max_high = max(c.high for c in eligible)
        latest_close = eligible[-1].close
        upd = evaluate_active_trade(trade, candle_high=max_high, candle_low=min_low, candle_close=latest_close)
        payload: dict[str, Any] = {}
        now_iso = now.isoformat()
        if upd.new_status and upd.new_status != trade["status"]:
            payload["status"] = upd.new_status
            if upd.hit_event == "HIT_TP1":
                payload["tp1_hit_at"] = now_iso
            elif upd.hit_event == "HIT_TP2":
                payload["tp2_hit_at"] = now_iso
            elif upd.hit_event == "HIT_TP3":
                payload["tp3_hit_at"] = now_iso
                payload["close_price"] = upd.close_price
                payload["realized_pnl_pct"] = upd.realized_pnl_pct
                payload["closed_at"] = now_iso
            elif upd.hit_event == "HIT_SL":
                payload["sl_hit_at"] = now_iso
                payload["close_price"] = upd.close_price
                payload["realized_pnl_pct"] = upd.realized_pnl_pct
                payload["closed_at"] = now_iso

            repo.insert_inbox_notification(
                user_id=str(trade["user_id"]),
                category="ACTIVE_TRADE",
                market=str(trade["market"]),
                active_trade_id=str(trade["id"]),
                title=f"{upd.hit_event}: {asset.get('base_code', asset.get('symbol', ''))}",
                body=f"Posisi {trade['direction']} mencapai {upd.hit_event} pada harga {latest_close}.",
            )
            await dispatch_active_trade_telegram(
                repo=repo,
                user_id=str(trade["user_id"]),
                trade_id=str(trade["id"]),
                asset_id=str(trade["asset_id"]),
                symbol=str(asset.get("symbol", "")),
                direction=str(trade["direction"]),
                event=str(upd.hit_event),
                price=latest_close,
                note=upd.reversal_note,
            )
        if upd.has_reversal_warning and not trade.get("has_reversal_warning"):
            payload["has_reversal_warning"] = True
            payload["reversal_note"] = upd.reversal_note
        if payload:
            repo.update_active_trade(str(trade["id"]), payload)


async def run_monitor_cycle(params: dict[str, Any], repo: SupabaseRepo) -> None:
    """
    Lightweight 30s live-display check (M1: forward-test, validity INVALIDATED/MISSED,
    and active trades are evaluated on closed candles in `run_candle_eval_cycle`).
    """
    if not repo.enabled:
        return
    now = datetime.now(timezone.utc)
    for sig in repo.fetch_live_signals():
        expires_at = datetime.fromisoformat(str(sig["expires_at"]).replace("Z", "+00:00"))
        if now > expires_at and sig["validity_status"] in {"IDEAL", "LATE"}:
            repo.update_signal_validity(
                str(sig["id"]),
                "EXPIRED",
                float(sig.get("live_rr") or sig.get("initial_rr") or 0.0),
                float(sig.get("price_deviation_pct") or 0.0),
            )


async def heartbeat_loop(repo: SupabaseRepo, version: str, interval_sec: int) -> None:
    while True:
        try:
            holidays = repo.fetch_idx_holidays()
            repo.upsert_heartbeat(
                service_name="local_runner",
                status="ok",
                meta={
                    "strategy_version": version,
                    "idx_session": get_idx_session_status(holiday_dates=holidays),
                },
            )
        except Exception as exc:
            logger.error("Heartbeat update failed: %r", exc)
        await asyncio.sleep(interval_sec)


async def run_engine(
    once: bool = False,
    send_digest_now: bool = False,
    test_telegram: bool = False,
) -> None:
    load_env()
    params = load_strategy_params()
    version = str(params["strategy_version"])
    cache = LocalDataCache(get_data_dir() / "local_cache.sqlite3")
    repo = SupabaseRepo()

    if test_telegram:
        from engine.notifications.telegram_bot import send_telegram_message

        token_set = bool(os.getenv("TELEGRAM_BOT_TOKEN", "").strip())
        logger.info("TELEGRAM_BOT_TOKEN set: %s", token_set)
        prefs = repo.fetch_all_user_preferences()
        if not prefs:
            logger.warning("Tidak ada baris di user_preferences.")
            return
        for pref in prefs:
            chat_id = str(pref.get("telegram_chat_id") or "").strip()
            enabled = bool(pref.get("telegram_enabled"))
            logger.info(
                "User %s: telegram_enabled=%s, chat_id=%s, quiet=%s-%s, min_score=%s",
                str(pref["user_id"])[:8],
                enabled,
                chat_id or "(kosong)",
                pref.get("quiet_hours_start"),
                pref.get("quiet_hours_end"),
                pref.get("telegram_min_score"),
            )
            if not chat_id:
                logger.warning("Skip: telegram_chat_id kosong di Web /settings.")
                continue
            ok = await send_telegram_message(
                chat_id,
                "✅ Tes Notifikasi Auto-Signal Trading berhasil!\nBot & Chat ID kamu sudah terhubung.",
            )
            logger.info("Hasil kirim tes Telegram ke %s: %s", chat_id, "BERHASIL" if ok else "GAGAL")
        return

    if send_digest_now:
        holidays = repo.fetch_idx_holidays()
        sent = run_idx_next_day_email_digest(repo, holiday_dates=holidays, force=True)
        logger.info("Manual IDX Next-Day Buy Plan email digest sent to %d user(s)", sent)
        return

    if once:
        await run_crypto_cycle(params, cache, repo)
        await run_idx_cycle(params, cache, repo)
        await run_candle_eval_cycle(params, repo, market="crypto")
        await run_candle_eval_cycle(params, repo, market="idx")
        await run_monitor_cycle(params, repo)
        repo.upsert_heartbeat("local_runner", "ok", {"strategy_version": version, "mode": "once"})
        return

    hb_sec = int(os.getenv("HEARTBEAT_INTERVAL_SEC", "60"))
    crypto_sec = int(os.getenv("CRYPTO_SCAN_INTERVAL_SEC", "300"))
    idx_sec = int(os.getenv("IDX_INTRADAY_INTERVAL_SEC", "900"))
    monitor_sec = int(os.getenv("MONITOR_INTERVAL_SEC", "30"))

    async def crypto_loop() -> None:
        while True:
            try:
                await run_crypto_cycle(params, cache, repo)
            except Exception as exc:
                logger.error("Crypto cycle failed: %r", exc)
            await asyncio.sleep(crypto_sec)

    async def idx_loop() -> None:
        while True:
            try:
                await run_idx_cycle(params, cache, repo)
            except Exception as exc:
                logger.error("IDX cycle failed: %r", exc)
            await asyncio.sleep(idx_sec)

    async def crypto_candle_eval_loop() -> None:
        while True:
            try:
                await run_candle_eval_cycle(params, repo, market="crypto")
            except Exception as exc:
                logger.error("Crypto candle eval cycle failed: %r", exc)
            # Align ~10s after each 5-minute UTC close (PLAN_V1.1.md M1)
            now_sec = datetime.now(timezone.utc).timestamp()
            sleep_sec = (300 - (int(now_sec) % 300)) + 10
            await asyncio.sleep(sleep_sec)

    async def idx_candle_eval_loop() -> None:
        last_eval_date: str | None = None
        while True:
            try:
                now_wib = datetime.now(WIB)
                today_str = now_wib.strftime("%Y-%m-%d")
                holidays = repo.fetch_idx_holidays()
                is_trading_day = now_wib.weekday() < 5 and today_str not in holidays
                if is_trading_day and now_wib.time() >= IDX_CLOSE_WIB and last_eval_date != today_str:
                    await run_candle_eval_cycle(params, repo, market="idx")
                    last_eval_date = today_str
            except Exception as exc:
                logger.error("IDX candle eval cycle failed: %r", exc)
            await asyncio.sleep(300)

    async def monitor_loop() -> None:
        while True:
            try:
                await run_monitor_cycle(params, repo)
            except Exception as exc:
                logger.error("Monitor cycle failed: %r", exc)
            await asyncio.sleep(monitor_sec)

    async def digest_loop() -> None:
        while True:
            try:
                holidays = repo.fetch_idx_holidays()
                run_idx_next_day_email_digest(repo, holiday_dates=holidays, force=False)
            except Exception as exc:
                logger.error("IDX email digest failed: %r", exc)
            await asyncio.sleep(300)

    async def maintenance_loop() -> None:
        while True:
            try:
                run_daily_maintenance(repo)
                if datetime.now(WIB).weekday() == 6:  # Sunday weekly backup
                    run_weekly_pg_dump()
            except Exception as exc:
                logger.error("Maintenance failed: %r", exc)
            await asyncio.sleep(86400)

    await asyncio.gather(
        heartbeat_loop(repo, version, hb_sec),
        crypto_loop(),
        idx_loop(),
        crypto_candle_eval_loop(),
        idx_candle_eval_loop(),
        monitor_loop(),
        digest_loop(),
        maintenance_loop(),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-Signal Local Runner (Sprint 5)")
    parser.add_argument("--once", action="store_true", help="Run one full scan + monitor cycle and exit")
    parser.add_argument("--send-digest-now", action="store_true", help="Send IDX Next-Day Buy Plan email immediately")
    parser.add_argument("--test-telegram", action="store_true", help="Send a test Telegram message and print settings diagnostics")
    args = parser.parse_args()
    asyncio.run(
        run_engine(
            once=args.once,
            send_digest_now=args.send_digest_now,
            test_telegram=args.test_telegram,
        )
    )


if __name__ == "__main__":
    main()
