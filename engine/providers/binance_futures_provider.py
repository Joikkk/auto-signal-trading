from __future__ import annotations

import logging
import os
import time
from typing import Any

import httpx

from engine.providers.base import AssetCandidate, Candle, MarketDataProvider

logger = logging.getLogger(__name__)

# Process-wide circuit breaker: skip timed-out hosts for 30 min (avoids 10s stall per coin on ISP blocks)
_BLOCKED_UNTIL: dict[str, float] = {}
_CIRCUIT_COOLDOWN_SEC = 1800.0


def _is_circuit_open(host_key: str) -> bool:
    return time.monotonic() < _BLOCKED_UNTIL.get(host_key, 0.0)


def _trip_circuit(host_key: str) -> None:
    _BLOCKED_UNTIL[host_key] = time.monotonic() + _CIRCUIT_COOLDOWN_SEC


def filter_crypto_stage1(
    exchange_symbols: list[dict[str, Any]],
    tickers_24h: list[dict[str, Any]],
    min_quote_volume_usd: float = 5_000_000.0,
    exclude_bases: set[str] | None = None,
    max_candidates: int | None = 150,
    include_illiquid: bool = False,
) -> list[AssetCandidate]:
    """Deterministic universe filter for Binance USD-M Perpetual contracts."""
    excluded = exclude_bases or {"USDC", "FDUSD", "TUSD", "BUSD", "USDP", "DAI", "USDE", "USD1", "USDD", "PYUSD", "RLUSD", "EUR"}
    ticker_map = {t["symbol"]: t for t in tickers_24h if "symbol" in t}
    candidates: list[AssetCandidate] = []

    for sym_info in exchange_symbols:
        if sym_info.get("contractType") != "PERPETUAL":
            continue
        if sym_info.get("quoteAsset") != "USDT":
            continue
        if sym_info.get("status") != "TRADING":
            continue

        base = str(sym_info.get("baseAsset", "")).upper()
        if not base or base in excluded:
            continue

        symbol = str(sym_info["symbol"])
        ticker = ticker_map.get(symbol)
        if not ticker:
            continue

        quote_vol = float(ticker.get("quoteVolume", 0) or 0)
        last_price = float(ticker.get("lastPrice", 0) or 0)
        pct_24h = float(ticker.get("priceChangePercent", 0) or 0)
        is_liquid = quote_vol >= min_quote_volume_usd
        if last_price <= 0 or (not include_illiquid and not is_liquid):
            continue

        tick_size = None
        for f in sym_info.get("filters", []):
            if f.get("filterType") == "PRICE_FILTER" and f.get("tickSize"):
                tick_size = float(f["tickSize"])
                break

        candidates.append(
            AssetCandidate(
                market="crypto",
                instrument_type="perp",
                symbol=symbol,
                base_code=base,
                display_name=f"{base}/USDT Perp",
                avg_daily_value=quote_vol,
                last_price=last_price,
                price_change_24h_pct=pct_24h,
                tick_size=tick_size,
                is_liquid=is_liquid,
            )
        )

    candidates.sort(key=lambda c: c.avg_daily_value, reverse=True)
    return candidates[:max_candidates] if max_candidates else candidates


class BinanceFuturesProvider(MarketDataProvider):
    """Binance USD-M Futures public API with Bybit Linear and Binance Vision fallback."""

    def __init__(
        self,
        min_quote_volume_usd: float = 5_000_000.0,
        exclude_bases: set[str] | None = None,
        max_candidates: int | None = None,
        include_illiquid: bool = True,
    ) -> None:
        self.fapi_base = os.getenv("BINANCE_FAPI_BASE_URL", "https://fapi.binance.com").rstrip("/")
        self.bybit_base = os.getenv("BYBIT_BASE_URL", "https://api.bybit.com").rstrip("/")
        self.vision_base = os.getenv("BINANCE_SPOT_MIRROR_URL", "https://data-api.binance.vision").rstrip("/")
        self.min_quote_volume_usd = min_quote_volume_usd
        self.exclude_bases = exclude_bases
        self.max_candidates = max_candidates
        self.include_illiquid = include_illiquid

    async def fetch_universe(self) -> list[AssetCandidate]:
        timeout = httpx.Timeout(12.0, connect=4.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            if not _is_circuit_open("binance_fapi"):
                try:
                    info_resp = await client.get(f"{self.fapi_base}/fapi/v1/exchangeInfo")
                    info_resp.raise_for_status()
                    tick_resp = await client.get(f"{self.fapi_base}/fapi/v1/ticker/24hr")
                    tick_resp.raise_for_status()
                    return filter_crypto_stage1(
                        info_resp.json().get("symbols", []),
                        tick_resp.json(),
                        min_quote_volume_usd=self.min_quote_volume_usd,
                        exclude_bases=self.exclude_bases,
                        max_candidates=self.max_candidates,
                        include_illiquid=self.include_illiquid,
                    )
                except Exception as exc:
                    _trip_circuit("binance_fapi")
                    logger.warning("Binance fapi blocked/unavailable (%r); pausing 30m, trying Bybit", exc)
            if not _is_circuit_open("bybit_linear"):
                try:
                    return await self._fetch_universe_bybit(client)
                except Exception as exc:
                    _trip_circuit("bybit_linear")
                    logger.warning(
                        "Bybit Linear blocked/unavailable (%r); pausing 30m, using Binance Vision (%s)",
                        exc,
                        self.vision_base,
                    )
            return await self._fetch_universe_vision_spot(client)

    async def _fetch_universe_vision_spot(self, client: httpx.AsyncClient) -> list[AssetCandidate]:
        excluded = self.exclude_bases or {"USDC", "FDUSD", "TUSD", "BUSD", "USDP", "DAI", "USDE", "USD1", "USDD", "PYUSD", "RLUSD", "EUR"}
        info_resp = await client.get(f"{self.vision_base}/api/v3/exchangeInfo")
        info_resp.raise_for_status()
        tick_resp = await client.get(f"{self.vision_base}/api/v3/ticker/24hr")
        tick_resp.raise_for_status()
        tick_map = {t["symbol"]: t for t in tick_resp.json() if "symbol" in t}
        out: list[AssetCandidate] = []
        for sym_info in info_resp.json().get("symbols", []):
            if sym_info.get("status") != "TRADING" or sym_info.get("quoteAsset") != "USDT":
                continue
            base = str(sym_info.get("baseAsset", "")).upper()
            if not base or base in excluded:
                continue
            symbol = str(sym_info["symbol"])
            ticker = tick_map.get(symbol)
            if not ticker:
                continue
            quote_vol = float(ticker.get("quoteVolume", 0) or 0)
            last_price = float(ticker.get("lastPrice", 0) or 0)
            pct_24h = float(ticker.get("priceChangePercent", 0) or 0)
            is_liquid = quote_vol >= self.min_quote_volume_usd
            if last_price <= 0 or (not self.include_illiquid and not is_liquid):
                continue
            tick_size = None
            for f in sym_info.get("filters", []):
                if f.get("filterType") == "PRICE_FILTER" and f.get("tickSize"):
                    tick_size = float(f["tickSize"])
                    break
            # shortcut: uses instrument_type="perp" until DB check constraint adds "spot"
            out.append(
                AssetCandidate(
                    market="crypto",
                    instrument_type="perp",
                    symbol=symbol,
                    base_code=base,
                    display_name=f"{base}/USDT",
                    avg_daily_value=quote_vol,
                    last_price=last_price,
                    price_change_24h_pct=pct_24h,
                    tick_size=tick_size,
                    is_liquid=is_liquid,
                )
            )
        out.sort(key=lambda c: c.avg_daily_value, reverse=True)
        return out[: self.max_candidates] if self.max_candidates else out

    async def _fetch_universe_bybit(self, client: httpx.AsyncClient) -> list[AssetCandidate]:
        excluded = self.exclude_bases or {"USDC", "FDUSD", "TUSD", "BUSD", "USDP", "DAI", "USDE", "USD1", "USDD", "PYUSD", "RLUSD", "EUR"}
        inst_resp = await client.get(
            f"{self.bybit_base}/v5/market/instruments-info",
            params={"category": "linear", "limit": 1000},
        )
        inst_resp.raise_for_status()
        tick_resp = await client.get(
            f"{self.bybit_base}/v5/market/tickers",
            params={"category": "linear"},
        )
        tick_resp.raise_for_status()

        tick_map = {
            row["symbol"]: row
            for row in tick_resp.json().get("result", {}).get("list", [])
        }
        out: list[AssetCandidate] = []
        for item in inst_resp.json().get("result", {}).get("list", []):
            if item.get("status") != "Trading" or item.get("quoteCoin") != "USDT":
                continue
            base = str(item.get("baseCoin", "")).upper()
            if not base or base in excluded:
                continue
            symbol = str(item["symbol"])
            t = tick_map.get(symbol)
            if not t:
                continue
            vol = float(t.get("turnover24h", 0) or 0)
            price = float(t.get("lastPrice", 0) or 0)
            pct = float(t.get("price24hPcnt", 0) or 0) * 100.0
            is_liquid = vol >= self.min_quote_volume_usd
            if price <= 0 or (not self.include_illiquid and not is_liquid):
                continue
            tick_size = float(item.get("priceFilter", {}).get("tickSize", 0) or 0) or None
            out.append(
                AssetCandidate(
                    market="crypto",
                    instrument_type="perp",
                    symbol=symbol,
                    base_code=base,
                    display_name=f"{base}/USDT Perp",
                    avg_daily_value=vol,
                    last_price=price,
                    price_change_24h_pct=pct,
                    tick_size=tick_size,
                    is_liquid=is_liquid,
                )
            )
        out.sort(key=lambda c: c.avg_daily_value, reverse=True)
        return out[: self.max_candidates] if self.max_candidates else out

    async def fetch_ohlcv(self, symbol: str, timeframe: str, limit: int = 300) -> list[Candle]:
        timeout = httpx.Timeout(12.0, connect=4.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            if not _is_circuit_open("binance_fapi"):
                try:
                    resp = await client.get(
                        f"{self.fapi_base}/fapi/v1/klines",
                        params={"symbol": symbol, "interval": timeframe, "limit": limit},
                    )
                    resp.raise_for_status()
                    return [
                        Candle(
                            ts_ms=int(row[0]),
                            open=float(row[1]),
                            high=float(row[2]),
                            low=float(row[3]),
                            close=float(row[4]),
                            volume=float(row[5]),
                        )
                        for row in resp.json()
                    ]
                except Exception as exc:
                    _trip_circuit("binance_fapi")
                    logger.warning("Binance klines unavailable (%r); pausing 30m", exc)
            if not _is_circuit_open("bybit_linear"):
                try:
                    tf_map = {"5m": "5", "15m": "15", "1h": "60", "2h": "120", "4h": "240", "1d": "D", "1w": "W"}
                    resp = await client.get(
                        f"{self.bybit_base}/v5/market/kline",
                        params={
                            "category": "linear",
                            "symbol": symbol,
                            "interval": tf_map.get(timeframe, "60"),
                            "limit": min(limit, 1000),
                        },
                    )
                    resp.raise_for_status()
                    rows = resp.json().get("result", {}).get("list", [])
                    candles = [
                        Candle(
                            ts_ms=int(r[0]),
                            open=float(r[1]),
                            high=float(r[2]),
                            low=float(r[3]),
                            close=float(r[4]),
                            volume=float(r[5]),
                        )
                        for r in rows
                    ]
                    candles.sort(key=lambda c: c.ts_ms)
                    return candles
                except Exception as exc:
                    _trip_circuit("bybit_linear")
                    logger.warning("Bybit klines unavailable (%r); pausing 30m", exc)

            resp = await client.get(
                f"{self.vision_base}/api/v3/klines",
                params={"symbol": symbol, "interval": timeframe, "limit": limit},
            )
            resp.raise_for_status()
            return [
                Candle(
                    ts_ms=int(row[0]),
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5]),
                )
                for row in resp.json()
            ]
