from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

from engine.providers.base import AssetCandidate, Candle, MarketDataProvider

logger = logging.getLogger(__name__)
WIB = ZoneInfo("Asia/Jakarta")

# Seed liquid IDX tickers (LQ45 / IDX80 core) used when full BEI ticker list CSV is not yet uploaded.
# shortcut: static seed list of ~50 major IDX stocks; upgrade by importing full BEI ticker CSV via Admin UI.
DEFAULT_IDX_SEED_CODES = [
    "BBCA", "BBRI", "BMRI", "BBNI", "TLKM", "ASII", "UNVR", "ICBP", "INDF", "KLBF",
    "CPIN", "AMRT", "ANTM", "INCO", "ADRO", "PTBA", "ITMG", "PGAS", "MEDC", "AKRA",
    "BRPT", "TPIA", "MDKA", "MBMA", "NCKL", "AMMN", "GOTO", "BUKA", "EXCL", "ISAT",
    "TOWR", "TBIG", "SMGR", "INTP", "INKP", "TKIM", "UNTR", "JSMR", "BSDE", "CTRA",
    "PWON", "SMRA", "MIKA", "HEAL", "SILO", "ACES", "MAPI", "ERAA", "BRIS", "ARTO",
]


def get_idx_session_status(
    now: datetime | None = None,
    holiday_dates: set[str] | None = None,
) -> str:
    """Returns BEI regular session status in WIB per PRD v1.1 Section 4.3."""
    dt = (now or datetime.now(WIB)).astimezone(WIB)
    if dt.weekday() >= 5:
        return "Closed"
    if holiday_dates and dt.strftime("%Y-%m-%d") in holiday_dates:
        return "Libur"

    mins = dt.hour * 60 + dt.minute
    is_fri = dt.weekday() == 4
    if 8 * 60 + 45 <= mins < 9 * 60:
        return "Pre-Open"
    if is_fri:
        if 9 * 60 <= mins < 11 * 60 + 30:
            return "Open"
        if 11 * 60 + 30 <= mins < 14 * 60:
            return "Break"
        if 14 * 60 <= mins < 15 * 60 + 50:
            return "Open"
    else:
        if 9 * 60 <= mins < 12 * 60:
            return "Open"
        if 12 * 60 <= mins < 13 * 60 + 30:
            return "Break"
        if 13 * 60 + 30 <= mins < 15 * 60 + 50:
            return "Open"
    if 15 * 60 + 50 <= mins <= 16 * 60:
        return "Pre-Close"
    return "Closed"


def filter_idx_stage1(
    rows: list[dict[str, Any]],
    min_avg_daily_value_idr: float = 1_000_000_000.0,
    min_price_idr: float = 51.0,
    fca_codes: set[str] | None = None,
    syariah_codes: set[str] | None = None,
    max_candidates: int = 250,
) -> list[AssetCandidate]:
    """Deterministic Stage-1 liquidity filter for IDX stocks (PRD v1.1 Lampiran A.1)."""
    fca = fca_codes or set()
    syariah = syariah_codes or set()
    candidates: list[AssetCandidate] = []

    for row in rows:
        base_code = str(row["base_code"]).upper()
        is_fca = base_code in fca or bool(row.get("is_fca", False))
        last_price = float(row.get("last_price", 0) or 0)
        avg_val = float(row.get("avg_daily_value", 0) or 0)
        pct = float(row.get("price_change_24h_pct", 0) or 0)

        if is_fca or last_price < min_price_idr or avg_val < min_avg_daily_value_idr:
            continue

        candidates.append(
            AssetCandidate(
                market="idx",
                instrument_type="stock",
                symbol=f"{base_code}.JK",
                base_code=base_code,
                display_name=str(row.get("display_name") or base_code),
                sector=row.get("sector"),
                avg_daily_value=avg_val,
                last_price=last_price,
                price_change_24h_pct=pct,
                tick_size=None,
                is_liquid=True,
                is_fca=False,
                is_syariah=base_code in syariah,
            )
        )

    candidates.sort(key=lambda c: c.avg_daily_value, reverse=True)
    return candidates[:max_candidates]


class YFinanceIdxProvider(MarketDataProvider):
    """Chunked Yahoo Finance (*.JK) provider with throttling to avoid 429 rate limits."""

    def __init__(
        self,
        seed_codes: list[str] | None = None,
        chunk_size: int = 45,
        chunk_delay_sec: float = 2.5,
        min_avg_daily_value_idr: float = 1_000_000_000.0,
        min_price_idr: float = 51.0,
        fca_codes: set[str] | None = None,
        syariah_codes: set[str] | None = None,
    ) -> None:
        self.seed_codes = seed_codes or DEFAULT_IDX_SEED_CODES
        self.chunk_size = chunk_size
        self.chunk_delay_sec = chunk_delay_sec
        self.min_avg_daily_value_idr = min_avg_daily_value_idr
        self.min_price_idr = min_price_idr
        self.fca_codes = fca_codes or set()
        self.syariah_codes = syariah_codes or set()

    async def fetch_universe(self) -> list[AssetCandidate]:
        rows: list[dict[str, Any]] = []
        for idx in range(0, len(self.seed_codes), self.chunk_size):
            chunk = self.seed_codes[idx : idx + self.chunk_size]
            tickers = [f"{code}.JK" for code in chunk]
            try:
                df = await asyncio.to_thread(
                    yf.download,
                    tickers=tickers,
                    period="1mo",
                    interval="1d",
                    group_by="ticker",
                    progress=False,
                    threads=False,
                )
                for code in chunk:
                    sym = f"{code}.JK"
                    sub = df[sym] if len(chunk) > 1 and sym in df else df
                    if sub is None or sub.empty:
                        continue
                    sub = sub.dropna(subset=["Close", "Volume"])
                    if len(sub) < 2:
                        continue
                    last_close = float(sub["Close"].iloc[-1])
                    prev_close = float(sub["Close"].iloc[-2])
                    pct = ((last_close - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
                    avg_val_20d = float((sub["Close"] * sub["Volume"]).tail(20).mean())
                    rows.append(
                        {
                            "base_code": code,
                            "display_name": code,
                            "last_price": last_close,
                            "price_change_24h_pct": pct,
                            "avg_daily_value": avg_val_20d,
                        }
                    )
            except Exception as exc:
                logger.warning("yfinance IDX chunk %d failed: %s", idx, exc)
            if idx + self.chunk_size < len(self.seed_codes):
                await asyncio.sleep(self.chunk_delay_sec)

        return filter_idx_stage1(
            rows,
            min_avg_daily_value_idr=self.min_avg_daily_value_idr,
            min_price_idr=self.min_price_idr,
            fca_codes=self.fca_codes,
            syariah_codes=self.syariah_codes,
        )

    async def fetch_ohlcv(self, symbol: str, timeframe: str, limit: int = 300) -> list[Candle]:
        tf_cfg = {
            "5m": ("5m", "5d"),
            "15m": ("15m", "30d"),
            "1h": ("60m", "180d"),
            "1d": ("1d", "2y"),
            "1w": ("1wk", "5y"),
        }
        interval, period = tf_cfg.get(timeframe, ("1d", "2y"))
        df: pd.DataFrame = await asyncio.to_thread(
            yf.download,
            tickers=symbol,
            period=period,
            interval=interval,
            progress=False,
            threads=False,
        )
        if df is None or df.empty:
            return []
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.dropna(subset=["Open", "High", "Low", "Close"]).tail(limit)
        candles: list[Candle] = []
        for ts, row in df.iterrows():
            candles.append(
                Candle(
                    ts_ms=int(pd.Timestamp(ts).timestamp() * 1000),
                    open=float(row["Open"]),
                    high=float(row["High"]),
                    low=float(row["Low"]),
                    close=float(row["Close"]),
                    volume=float(row.get("Volume", 0) or 0),
                )
            )
        return candles

    async def fetch_fundamental_snapshot(self, symbol: str) -> dict[str, Any]:
        """Auto-fetches IDX fundamental metrics from Yahoo Finance (nullable fields preserved)."""
        def _load() -> dict[str, Any]:
            info = yf.Ticker(symbol).info or {}
            return {
                "symbol": symbol,
                "sector": info.get("sector"),
                "per": info.get("trailingPE"),
                "pbv": info.get("priceToBook"),
                "roe_pct": (info["returnOnEquity"] * 100.0) if info.get("returnOnEquity") is not None else None,
                "der": (info["debtToEquity"] / 100.0) if info.get("debtToEquity") is not None else None,
                "npm_pct": (info["profitMargins"] * 100.0) if info.get("profitMargins") is not None else None,
                "eps_growth_yoy_pct": (info["earningsGrowth"] * 100.0) if info.get("earningsGrowth") is not None else None,
                "revenue_growth_yoy_pct": (info["revenueGrowth"] * 100.0) if info.get("revenueGrowth") is not None else None,
                "dividend_yield_pct": (info["dividendYield"] * 100.0) if info.get("dividendYield") is not None else None,
                "market_cap_idr": info.get("marketCap"),
            }

        try:
            return await asyncio.to_thread(_load)
        except Exception as exc:
            logger.warning("yfinance fundamental fetch failed for %s: %s", symbol, exc)
            return {"symbol": symbol}
