from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AssetCandidate:
    market: str  # "crypto" | "idx"
    instrument_type: str  # "perp" | "stock"
    symbol: str
    base_code: str
    display_name: str
    avg_daily_value: float
    last_price: float
    price_change_24h_pct: float
    tick_size: float | None = None
    sector: str | None = None
    is_liquid: bool = True
    is_fca: bool = False
    is_syariah: bool = False


@dataclass(frozen=True, slots=True)  # slots: ~3x less memory for 1m research data
class Candle:
    ts_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float

    def to_kline_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.ts_ms,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
        }


class MarketDataProvider(ABC):
    """Adapter interface so free feeds can be swapped for licensed feeds later."""

    @abstractmethod
    async def fetch_universe(self) -> list[AssetCandidate]:
        raise NotImplementedError

    @abstractmethod
    async def fetch_ohlcv(self, symbol: str, timeframe: str, limit: int = 300) -> list[Candle]:
        raise NotImplementedError
