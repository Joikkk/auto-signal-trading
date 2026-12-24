from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from engine.config_loader import load_strategy_params
from engine.providers.base import Candle
from engine.providers.binance_futures_provider import filter_crypto_stage1
from engine.providers.yfinance_idx import filter_idx_stage1, get_idx_session_status
from engine.storage.local_ohlcv_cache import LocalDataCache

WIB = ZoneInfo("Asia/Jakarta")


def test_strategy_params_v1_loaded() -> None:
    params = load_strategy_params()
    assert params["strategy_version"].startswith("v2.0.0")
    assert params["general"]["min_board_score"] == 65
    assert params["general"]["min_rr_tp1"] == 1.5
    assert params["strategies"]["breakout"]["min_volume_ratio"] == 1.8


def test_crypto_stage1_filters_stablecoins_and_low_volume() -> None:
    exchange_symbols = [
        {
            "symbol": "BTCUSDT",
            "baseAsset": "BTC",
            "quoteAsset": "USDT",
            "contractType": "PERPETUAL",
            "status": "TRADING",
            "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.10"}],
        },
        {
            "symbol": "USDCUSDT",
            "baseAsset": "USDC",
            "quoteAsset": "USDT",
            "contractType": "PERPETUAL",
            "status": "TRADING",
            "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.0001"}],
        },
        {
            "symbol": "TINYUSDT",
            "baseAsset": "TINY",
            "quoteAsset": "USDT",
            "contractType": "PERPETUAL",
            "status": "TRADING",
            "filters": [],
        },
    ]
    tickers = [
        {"symbol": "BTCUSDT", "quoteVolume": "950000000", "lastPrice": "92000", "priceChangePercent": "2.4"},
        {"symbol": "USDCUSDT", "quoteVolume": "80000000", "lastPrice": "1.0", "priceChangePercent": "0.0"},
        {"symbol": "TINYUSDT", "quoteVolume": "500000", "lastPrice": "0.5", "priceChangePercent": "1.0"},
    ]
    res = filter_crypto_stage1(exchange_symbols, tickers, min_quote_volume_usd=5_000_000)
    assert [c.symbol for c in res] == ["BTCUSDT"]
    assert res[0].tick_size == 0.10


def test_idx_stage1_excludes_fca_and_penny_stocks() -> None:
    rows = [
        {"base_code": "BBCA", "last_price": 9500, "avg_daily_value": 500_000_000_000, "price_change_24h_pct": 1.2},
        {"base_code": "FCAX", "last_price": 300, "avg_daily_value": 10_000_000_000, "price_change_24h_pct": 0.0},
        {"base_code": "GOCAP", "last_price": 50, "avg_daily_value": 5_000_000_000, "price_change_24h_pct": 0.0},
    ]
    res = filter_idx_stage1(rows, fca_codes={"FCAX"}, syariah_codes={"BBCA"})
    assert [c.base_code for c in res] == ["BBCA"]
    assert res[0].symbol == "BBCA.JK"
    assert res[0].is_syariah is True


def test_idx_session_schedule_mon_fri_and_holiday() -> None:
    # Monday 10:00 WIB -> Open
    assert get_idx_session_status(datetime(2026, 12, 21, 10, 0, tzinfo=WIB)) == "Open"
    # Monday 12:30 WIB -> Break
    assert get_idx_session_status(datetime(2026, 12, 21, 12, 30, tzinfo=WIB)) == "Break"
    # Friday 11:45 WIB -> Break (Jumat break starts 11:30)
    assert get_idx_session_status(datetime(2026, 12, 18, 11, 45, tzinfo=WIB)) == "Break"
    # Holiday override -> Libur
    assert (
        get_idx_session_status(
            datetime(2026, 12, 25, 10, 0, tzinfo=WIB),
            holiday_dates={"2026-12-25"},
        )
        == "Libur"
    )


def test_local_sqlite_cache_round_trip(tmp_path: Path) -> None:
    cache = LocalDataCache(tmp_path / "test.sqlite3")
    candles = [
        Candle(ts_ms=1700000000000, open=100, high=105, low=99, close=104, volume=1200),
        Candle(ts_ms=1700003600000, open=104, high=108, low=103, close=107, volume=1500),
    ]
    assert cache.upsert_candles("crypto", "BTCUSDT", "1h", candles) == 2
    loaded = cache.get_candles("crypto", "BTCUSDT", "1h", limit=10)
    assert loaded == candles
    cache.record_sentiment_snapshot("BTCUSDT", {"fear_greed_index": 55})
    cache.record_fundamental_snapshot("BBCA.JK", {"per": 18.5})
