from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import os
from typing import Any

from engine.config_loader import get_data_dir, load_env, load_strategy_params
from engine.providers.binance_futures_provider import BinanceFuturesProvider
from engine.providers.sentiment_provider import CryptoSentimentProvider
from engine.providers.yfinance_idx import YFinanceIdxProvider, get_idx_session_status
from engine.storage.local_ohlcv_cache import LocalDataCache
from engine.storage.supabase_repo import SupabaseRepo

logging.basicConfig(
    level=os.getenv("ENGINE_LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("engine.runner")


async def run_crypto_stage1_cycle(
    params: dict[str, Any],
    cache: LocalDataCache,
    repo: SupabaseRepo,
) -> int:
    cfg = params["stage1_filters"]["crypto"]
    provider = BinanceFuturesProvider(
        min_quote_volume_usd=float(cfg["min_quote_volume_24h_usd"]),
        exclude_bases=set(cfg["exclude_bases"]),
        max_candidates=int(cfg["max_candidates"]),
    )
    candidates = await provider.fetch_universe()
    repo.upsert_assets(candidates)

    sentiment = CryptoSentimentProvider()
    fng = await sentiment.fetch_fear_greed()
    for asset in candidates[:15]:
        snap = await sentiment.fetch_symbol_sentiment(asset.symbol, fear_greed_index=fng)
        cache.record_sentiment_snapshot(asset.symbol, dataclasses.asdict(snap))

    logger.info("Crypto Stage-1 synced %d liquid perp pairs (F&G=%s)", len(candidates), fng)
    return len(candidates)


async def run_idx_stage1_cycle(
    params: dict[str, Any],
    cache: LocalDataCache,
    repo: SupabaseRepo,
) -> int:
    cfg = params["stage1_filters"]["idx"]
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

    # Accumulate 1D candles + fundamental snapshots locally starting Day 1
    for asset in candidates[:10]:
        candles = await provider.fetch_ohlcv(asset.symbol, "1d", limit=300)
        cache.upsert_candles("idx", asset.symbol, "1d", candles)
        repo.upload_ohlcv_snapshot("idx", asset.symbol, "1d", candles)
        fund = await provider.fetch_fundamental_snapshot(asset.symbol)
        cache.record_fundamental_snapshot(asset.symbol, fund)

    logger.info("IDX Stage-1 synced %d liquid stocks", len(candidates))
    return len(candidates)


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
            logger.error("Heartbeat update failed: %s", exc)
        await asyncio.sleep(interval_sec)


async def run_engine(once: bool = False) -> None:
    load_env()
    params = load_strategy_params()
    version = str(params["strategy_version"])
    cache = LocalDataCache(get_data_dir() / "local_cache.sqlite3")
    repo = SupabaseRepo()

    if once:
        await run_crypto_stage1_cycle(params, cache, repo)
        await run_idx_stage1_cycle(params, cache, repo)
        repo.upsert_heartbeat("local_runner", "ok", {"strategy_version": version, "mode": "once"})
        return

    hb_sec = int(os.getenv("HEARTBEAT_INTERVAL_SEC", "60"))
    crypto_sec = int(os.getenv("CRYPTO_STAGE1_INTERVAL_SEC", "3600"))
    idx_sec = int(os.getenv("IDX_INTRADAY_INTERVAL_SEC", "900"))

    async def crypto_loop() -> None:
        while True:
            try:
                await run_crypto_stage1_cycle(params, cache, repo)
            except Exception as exc:
                logger.error("Crypto Stage-1 cycle failed: %r", exc)
            await asyncio.sleep(crypto_sec)

    async def idx_loop() -> None:
        while True:
            try:
                await run_idx_stage1_cycle(params, cache, repo)
            except Exception as exc:
                logger.error("IDX Stage-1 cycle failed: %r", exc)
            await asyncio.sleep(idx_sec)

    await asyncio.gather(
        heartbeat_loop(repo, version, hb_sec),
        crypto_loop(),
        idx_loop(),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-Signal Local Runner (Sprint 1)")
    parser.add_argument("--once", action="store_true", help="Run one sync cycle and exit")
    args = parser.parse_args()
    asyncio.run(run_engine(once=args.once))


if __name__ == "__main__":
    main()
