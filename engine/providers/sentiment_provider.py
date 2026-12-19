from __future__ import annotations

import logging
import os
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
    """Fetches quantitative free crypto sentiment (Alternative.me + Binance USD-M public data)."""

    def __init__(self) -> None:
        self.fapi_base = os.getenv("BINANCE_FAPI_BASE_URL", "https://fapi.binance.com").rstrip("/")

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

    async def fetch_symbol_sentiment(
        self, symbol: str, fear_greed_index: int | None = None
    ) -> CryptoSentimentSnapshot:
        funding_rate: float | None = None
        oi_usd: float | None = None
        oi_change_24h_pct: float | None = None
        long_short_ratio: float | None = None
        taker_ratio: float | None = None

        timeout = httpx.Timeout(6.0, connect=3.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            try:
                r = await client.get(
                    f"{self.fapi_base}/fapi/v1/premiumIndex", params={"symbol": symbol}
                )
                if r.status_code == 200:
                    funding_rate = float(r.json().get("lastFundingRate", 0))
            except httpx.ConnectTimeout:
                # Avoid stalling 15+ symbols when fapi.binance.com is blocked by ISP.
                return CryptoSentimentSnapshot(
                    symbol=symbol,
                    fear_greed_index=fear_greed_index,
                    funding_rate=None,
                    open_interest_usd=None,
                    oi_change_24h_pct=None,
                    long_short_ratio=None,
                    taker_buy_sell_ratio=None,
                )
            except Exception:
                pass

            try:
                r = await client.get(
                    f"{self.fapi_base}/futures/data/openInterestHist",
                    params={"symbol": symbol, "period": "1h", "limit": 25},
                )
                if r.status_code == 200:
                    rows = r.json()
                    if rows:
                        oi_usd = float(rows[-1].get("sumOpenInterestValue", 0))
                        if len(rows) >= 2:
                            first_oi = float(rows[0].get("sumOpenInterestValue", 0))
                            if first_oi > 0:
                                oi_change_24h_pct = ((oi_usd - first_oi) / first_oi) * 100.0
            except Exception:
                pass

            try:
                r = await client.get(
                    f"{self.fapi_base}/futures/data/globalLongShortAccountRatio",
                    params={"symbol": symbol, "period": "1h", "limit": 1},
                )
                if r.status_code == 200 and r.json():
                    long_short_ratio = float(r.json()[-1].get("longShortRatio", 0))
            except Exception:
                pass

            try:
                r = await client.get(
                    f"{self.fapi_base}/futures/data/takerlongshortRatio",
                    params={"symbol": symbol, "period": "1h", "limit": 1},
                )
                if r.status_code == 200 and r.json():
                    taker_ratio = float(r.json()[-1].get("buySellRatio", 0))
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
