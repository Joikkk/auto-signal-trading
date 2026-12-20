from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CryptoSentimentSnapshot:
    symbol: str
    fear_greed_index: int | None
    funding_rate: float | None
    open_interest_usd: float | None
    oi_change_24h_pct: float | None
    long_short_ratio: float | None
    taker_buy_sell_ratio: float | None


class CryptoSentimentProvider:
    """Fetches quantitative free crypto sentiment (Alternative.me + Binance USD-M + Bybit v5 fallback, C1)."""

    def __init__(self) -> None:
        self.fapi_base = os.getenv("BINANCE_FAPI_BASE_URL", "https://fapi.binance.com").rstrip("/")
        self.bybit_base = os.getenv("BYBIT_API_BASE_URL", "https://api.bybit.com").rstrip("/")
        self._binance_open_until: float = 0.0
        self._bybit_open_until: float = 0.0
        self._funding_7d_cache: dict[str, tuple[float, list[float]]] = {}

    def _binance_available(self) -> bool:
        return time.monotonic() >= self._binance_open_until

    def _bybit_available(self) -> bool:
        return time.monotonic() >= self._bybit_open_until

    def _trip_binance(self, seconds: float = 1800.0) -> None:
        self._binance_open_until = time.monotonic() + seconds

    def _trip_bybit(self, seconds: float = 1800.0) -> None:
        self._bybit_open_until = time.monotonic() + seconds

    async def fetch_fear_greed(self) -> int | None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get("https://api.alternative.me/fng/?limit=1")
                resp.raise_for_status()
                data = resp.json().get("data", [])
                if data:
                    return int(data[0]["value"])
        except Exception as exc:
            logger.warning("Failed to fetch Fear & Greed Index: %s", exc)
        return None

    async def fetch_all_premium_index(self) -> dict[str, float]:
        """C1: Single batch call for latest funding rate across all perpetuals (Binance -> Bybit v5 fallback)."""
        timeout = httpx.Timeout(8.0, connect=3.5)
        async with httpx.AsyncClient(timeout=timeout) as client:
            if self._binance_available():
                try:
                    r = await client.get(f"{self.fapi_base}/fapi/v1/premiumIndex")
                    if r.status_code == 200 and isinstance(r.json(), list):
                        out: dict[str, float] = {}
                        for row in r.json():
                            sym = str(row.get("symbol") or "")
                            if sym and row.get("lastFundingRate") is not None:
                                out[sym] = float(row["lastFundingRate"])
                        if out:
                            return out
                except (httpx.ConnectTimeout, httpx.ConnectError):
                    self._trip_binance()
                except Exception as exc:
                    logger.debug("Binance batch premiumIndex error: %s", exc)

            if self._bybit_available():
                try:
                    r = await client.get(
                        f"{self.bybit_base}/v5/market/tickers",
                        params={"category": "linear"},
                    )
                    if r.status_code == 200:
                        rows = (r.json().get("result") or {}).get("list") or []
                        out = {}
                        for row in rows:
                            sym = str(row.get("symbol") or "")
                            fr = row.get("fundingRate")
                            if sym and fr not in (None, ""):
                                out[sym] = float(fr)
                        if out:
                            return out
                except (httpx.ConnectTimeout, httpx.ConnectError):
                    self._trip_bybit()
                except Exception as exc:
                    logger.debug("Bybit batch tickers error: %s", exc)
        return {}

    async def fetch_funding_history_7d(self, symbol: str) -> list[float]:
        """C1: Fetches 21 most recent 8h funding rates (7 days), cached for 1 hour."""
        now_m = time.monotonic()
        cached = self._funding_7d_cache.get(symbol)
        if cached and now_m - cached[0] < 3600.0:
            return cached[1]

        timeout = httpx.Timeout(6.0, connect=3.0)
        rates: list[float] = []
        async with httpx.AsyncClient(timeout=timeout) as client:
            if self._binance_available():
                try:
                    r = await client.get(
                        f"{self.fapi_base}/fapi/v1/fundingRate",
                        params={"symbol": symbol, "limit": 21},
                    )
                    if r.status_code == 200 and isinstance(r.json(), list):
                        rates = [float(x["fundingRate"]) for x in r.json() if x.get("fundingRate") is not None]
                except (httpx.ConnectTimeout, httpx.ConnectError):
                    self._trip_binance()
                except Exception:
                    pass

            if not rates and self._bybit_available():
                try:
                    r = await client.get(
                        f"{self.bybit_base}/v5/market/funding/history",
                        params={"category": "linear", "symbol": symbol, "limit": 21},
                    )
                    if r.status_code == 200:
                        rows = (r.json().get("result") or {}).get("list") or []
                        # Bybit returns newest first -> reverse to chronological order
                        rates = [float(x["fundingRate"]) for x in reversed(rows) if x.get("fundingRate") not in (None, "")]
                except (httpx.ConnectTimeout, httpx.ConnectError):
                    self._trip_bybit()
                except Exception:
                    pass

        self._funding_7d_cache[symbol] = (now_m, rates)
        return rates

    async def fetch_symbol_sentiment(
        self,
        symbol: str,
        fear_greed_index: int | None = None,
        prefetched_funding: float | None = None,
    ) -> CryptoSentimentSnapshot:
        funding_rate: float | None = prefetched_funding
        oi_usd: float | None = None
        oi_change_24h_pct: float | None = None
        long_short_ratio: float | None = None
        taker_ratio: float | None = None

        timeout = httpx.Timeout(6.0, connect=3.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            if self._binance_available():
                try:
                    if funding_rate is None:
                        r = await client.get(
                            f"{self.fapi_base}/fapi/v1/premiumIndex", params={"symbol": symbol}
                        )
                        if r.status_code == 200:
                            funding_rate = float(r.json().get("lastFundingRate", 0))

                    r = await client.get(
                        f"{self.fapi_base}/futures/data/openInterestHist",
                        params={"symbol": symbol, "period": "1h", "limit": 25},
                    )
                    if r.status_code == 200 and r.json():
                        rows = r.json()
                        oi_usd = float(rows[-1].get("sumOpenInterestValue", 0))
                        if len(rows) >= 2:
                            first_oi = float(rows[0].get("sumOpenInterestValue", 0))
                            if first_oi > 0:
                                oi_change_24h_pct = ((oi_usd - first_oi) / first_oi) * 100.0

                    r = await client.get(
                        f"{self.fapi_base}/futures/data/globalLongShortAccountRatio",
                        params={"symbol": symbol, "period": "1h", "limit": 1},
                    )
                    if r.status_code == 200 and r.json():
                        long_short_ratio = float(r.json()[-1].get("longShortRatio", 0))

                    r = await client.get(
                        f"{self.fapi_base}/futures/data/takerlongshortRatio",
                        params={"symbol": symbol, "period": "1h", "limit": 1},
                    )
                    if r.status_code == 200 and r.json():
                        taker_ratio = float(r.json()[-1].get("buySellRatio", 0))
                except (httpx.ConnectTimeout, httpx.ConnectError):
                    self._trip_binance()
                except Exception:
                    pass

            # C1: Bybit v5 fallback when Binance FAPI circuit is open or missing OI/L-S
            if (oi_usd is None or long_short_ratio is None) and self._bybit_available():
                try:
                    if oi_usd is None:
                        r = await client.get(
                            f"{self.bybit_base}/v5/market/open-interest",
                            params={"category": "linear", "symbol": symbol, "intervalTime": "1h", "limit": 25},
                        )
                        if r.status_code == 200:
                            rows = (r.json().get("result") or {}).get("list") or []
                            if rows:
                                latest_oi = float(rows[0].get("openInterest", 0))
                                oi_usd = latest_oi
                                if len(rows) >= 2:
                                    oldest_oi = float(rows[-1].get("openInterest", 0))
                                    if oldest_oi > 0:
                                        oi_change_24h_pct = ((latest_oi - oldest_oi) / oldest_oi) * 100.0

                    if long_short_ratio is None:
                        r = await client.get(
                            f"{self.bybit_base}/v5/market/account-ratio",
                            params={"category": "linear", "symbol": symbol, "period": "1h", "limit": 1},
                        )
                        if r.status_code == 200:
                            rows = (r.json().get("result") or {}).get("list") or []
                            if rows:
                                buy_r = float(rows[0].get("buyRatio", 0.5))
                                sell_r = max(float(rows[0].get("sellRatio", 0.5)), 1e-9)
                                long_short_ratio = round(buy_r / sell_r, 4)
                except (httpx.ConnectTimeout, httpx.ConnectError):
                    self._trip_bybit()
                except Exception:
                    pass

        return CryptoSentimentSnapshot(
            symbol=symbol,
            fear_greed_index=fear_greed_index,
            funding_rate=funding_rate,
            open_interest_usd=oi_usd,
            oi_change_24h_pct=oi_change_24h_pct,
            long_short_ratio=long_short_ratio,
            taker_buy_sell_ratio=taker_ratio,
        )
