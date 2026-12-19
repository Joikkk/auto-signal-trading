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
from engine.evaluation.forward_test import step_forward_test
from engine.evaluation.trade_monitor import evaluate_active_trade
from engine.evaluation.validity import compute_signal_deadlines, evaluate_signal_validity
from engine.indicators.ta_core import candles_to_df
from engine.providers.binance_futures_provider import BinanceFuturesProvider
from engine.providers.sentiment_provider import CryptoSentimentProvider
from engine.providers.yfinance_idx import YFinanceIdxProvider, get_idx_session_status
from engine.runners.maintenance import run_daily_maintenance, run_weekly_pg_dump
from engine.storage.local_ohlcv_cache import LocalDataCache
from engine.storage.supabase_repo import SupabaseRepo
from engine.strategies.multi_strategy import evaluate_strategy
from engine.strategies.scorer import score_crypto_sentiment, score_idx_fundamental

logging.basicConfig(
    level=os.getenv("ENGINE_LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("engine.runner")
WIB = ZoneInfo("Asia/Jakarta")


def _publish_drafts(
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
        if repo.has_active_or_cooldown_signal(asset_id, draft.strategy_type, draft.direction, cd_min):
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


async def run_crypto_cycle(
    params: dict[str, Any],
    cache: LocalDataCache,
    repo: SupabaseRepo,
    scan_limit: int = 30,
) -> int:
    cfg = params["stage1_filters"]["crypto"]
    provider = BinanceFuturesProvider(
        min_quote_volume_usd=float(cfg["min_quote_volume_24h_usd"]),
        exclude_bases=set(cfg["exclude_bases"]),
        max_candidates=int(cfg["max_candidates"]),
    )
    candidates = await provider.fetch_universe()
    repo.upsert_assets(candidates)
    assets_map = repo.fetch_assets_map("crypto")

    sentiment = CryptoSentimentProvider()
    fng = await sentiment.fetch_fear_greed()
    new_signals = 0

    for asset in candidates[:scan_limit]:
        row = assets_map.get(asset.symbol)
        if not row:
            continue
        asset_id = str(row["id"])
        snap = await sentiment.fetch_symbol_sentiment(asset.symbol, fear_greed_index=fng)
        snap_dict = dataclasses.asdict(snap)
        snap_dict["price_change_24h_pct"] = asset.price_change_24h_pct
        cache.record_sentiment_snapshot(asset.symbol, snap_dict)
        s_score, _ = score_crypto_sentiment(
            "LONG",
            funding_rate=snap.funding_rate,
            price_change_24h_pct=asset.price_change_24h_pct,
            oi_change_24h_pct=snap.oi_change_24h_pct,
            long_short_ratio=snap.long_short_ratio,
            fear_greed_index=snap.fear_greed_index,
        )
        repo.upsert_crypto_sentiment(asset_id, snap_dict, s_score)

        # Fetch closed candles (drop forming last bar [:-1]) for key TFs
        df_1h = candles_to_df((await provider.fetch_ohlcv(asset.symbol, "1h", limit=160))[:-1])
        df_4h = candles_to_df((await provider.fetch_ohlcv(asset.symbol, "4h", limit=120))[:-1])
        df_15m = candles_to_df((await provider.fetch_ohlcv(asset.symbol, "15m", limit=160))[:-1])

        for strat, edf, cdf, bdf in [
            ("intraday", df_15m, df_1h, df_4h),
            ("breakout", df_1h, df_4h, df_4h),
            ("swing", df_4h, df_4h, df_4h),
        ]:
            drafts = evaluate_strategy(
                market="crypto",
                symbol=asset.symbol,
                strategy_type=strat,
                exec_df=edf,
                confirm_df=cdf,
                bias_df=bdf,
                params=params,
                tick_size=asset.tick_size,
                sentiment_data=snap_dict,
            )
            new_signals += _publish_drafts(repo=repo, asset_id=asset_id, drafts=drafts, params=params)

    logger.info("Crypto cycle synced %d pairs, published %d signals (F&G=%s)", len(candidates), new_signals, fng)
    return new_signals


async def run_idx_cycle(
    params: dict[str, Any],
    cache: LocalDataCache,
    repo: SupabaseRepo,
    scan_limit: int = 25,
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
    )
    candidates = await provider.fetch_universe()
    repo.upsert_assets(candidates)
    assets_map = repo.fetch_assets_map("idx")

    now_wib = datetime.now(WIB)
    session = get_idx_session_status(now_wib, holidays)
    is_eod_window = session == "Closed" and now_wib.hour >= 17
    new_signals = 0

    for asset in candidates[:scan_limit]:
        row = assets_map.get(asset.symbol)
        if not row:
            continue
        asset_id = str(row["id"])
        candles_1d = await provider.fetch_ohlcv(asset.symbol, "1d", limit=300)
        if not candles_1d:
            continue
        cache.upsert_candles("idx", asset.symbol, "1d", candles_1d)
        repo.upload_ohlcv_snapshot("idx", asset.symbol, "1d", candles_1d)

        # Merge manual admin override > auto-fetch fundamental
        auto_fund = await provider.fetch_fundamental_snapshot(asset.symbol)
        cache.record_fundamental_snapshot(asset.symbol, auto_fund)
        override = repo.fetch_idx_fundamental_override(asset_id)
        merged_fund = dict(auto_fund)
        source = "auto_yfinance"
        fiscal_period = None
        if override:
            for k in ("per", "pbv", "roe_pct", "der", "npm_pct", "eps_growth_yoy_pct", "revenue_growth_yoy_pct", "dividend_yield_pct"):
                if override.get(k) is not None:
                    merged_fund[k] = override[k]
            source = str(override.get("source", "manual_ui"))
            fiscal_period = override.get("fiscal_period")

        sector = merged_fund.get("sector") or row.get("sector")
        f_score, comp, _ = score_idx_fundamental(merged_fund, sector=sector)
        repo.upsert_idx_fundamental(asset_id, merged_fund, f_score, comp, data_source=source, fiscal_period=fiscal_period)

        df_1d = candles_to_df(candles_1d)
        for strat in ("breakout", "swing"):
            drafts = evaluate_strategy(
                market="idx",
                symbol=asset.symbol,
                strategy_type=strat,
                exec_df=df_1d,
                confirm_df=df_1d,
                bias_df=df_1d,
                params=params,
                fundamental_data=merged_fund,
                sector=sector,
            )
            new_signals += _publish_drafts(
                repo=repo,
                asset_id=asset_id,
                drafts=drafts,
                params=params,
                holiday_dates=holidays,
                is_next_day_plan=is_eod_window,
            )

    logger.info("IDX cycle synced %d stocks, published %d signals (session=%s)", len(candidates), new_signals, session)
    return new_signals


async def run_monitor_cycle(params: dict[str, Any], repo: SupabaseRepo) -> None:
    """Updates signal validity transitions, forward-test shadow tracker, and active trades."""
    if not repo.enabled:
        return
    now = datetime.now(timezone.utc)
    missed_ratio = float(params["general"]["missed_progress_ratio"])
    near_sl_ratio = float(params["general"]["near_sl_warning_ratio"])

    # 1. Signal Entry Validity transitions (write DB ONLY on status change)
    for sig in repo.fetch_live_signals():
        asset = sig.get("assets") or {}
        last_px = asset.get("last_price")
        if last_px is None:
            continue
        px = float(last_px)
        expires_at = datetime.fromisoformat(str(sig["expires_at"]).replace("Z", "+00:00"))
        res = evaluate_signal_validity(
            direction=str(sig["direction"]),
            entry_min=float(sig["entry_min"]),
            entry_max=float(sig["entry_max"]),
            stop_loss=float(sig["stop_loss"]),
            tp1=float(sig["tp1"]),
            current_price=px,
            candle_high=px,
            candle_low=px,
            now=now,
            expires_at=expires_at,
            missed_ratio=missed_ratio,
            near_sl_ratio=near_sl_ratio,
        )
        if res.status != sig["validity_status"]:
            repo.update_signal_validity(str(sig["id"]), res.status, res.live_rr, res.price_deviation_pct)

    # 2. Shadow Forward-Test Tracker
    for perf in repo.fetch_open_signal_performances():
        sig = perf.get("signals")
        if not sig:
            continue
        asset = sig.get("assets") or {}
        last_px = asset.get("last_price")
        if last_px is None:
            continue
        px = float(last_px)
        update = step_forward_test(
            sig,
            perf,
            candle_open=px,
            candle_high=px,
            candle_low=px,
            candle_close=px,
            now=now,
            fees_cfg=params.get("fees"),
            missed_ratio=missed_ratio,
        )
        if update:
            repo.update_signal_performance(str(perf["signal_id"]), update)

    # 3. User-Locked Active Trade Monitor
    for trade in repo.fetch_running_active_trades():
        asset = trade.get("assets") or {}
        last_px = asset.get("last_price")
        if last_px is None:
            continue
        px = float(last_px)
        upd = evaluate_active_trade(trade, candle_high=px, candle_low=px, candle_close=px)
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
                body=f"Posisi {trade['direction']} mencapai {upd.hit_event} pada harga {px}.",
            )
        if upd.has_reversal_warning and not trade.get("has_reversal_warning"):
            payload["has_reversal_warning"] = True
            payload["reversal_note"] = upd.reversal_note
        if payload:
            repo.update_active_trade(str(trade["id"]), payload)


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


async def run_engine(once: bool = False) -> None:
    load_env()
    params = load_strategy_params()
    version = str(params["strategy_version"])
    cache = LocalDataCache(get_data_dir() / "local_cache.sqlite3")
    repo = SupabaseRepo()

    if once:
        await run_crypto_cycle(params, cache, repo)
        await run_idx_cycle(params, cache, repo)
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

    async def monitor_loop() -> None:
        while True:
            try:
                await run_monitor_cycle(params, repo)
            except Exception as exc:
                logger.error("Monitor cycle failed: %r", exc)
            await asyncio.sleep(monitor_sec)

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
        monitor_loop(),
        maintenance_loop(),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-Signal Local Runner (Sprint 3)")
    parser.add_argument("--once", action="store_true", help="Run one full scan + monitor cycle and exit")
    args = parser.parse_args()
    asyncio.run(run_engine(once=args.once))


if __name__ == "__main__":
    main()
