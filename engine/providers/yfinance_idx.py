from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

from engine.providers.base import AssetCandidate, Candle, MarketDataProvider

logger = logging.getLogger(__name__)
WIB = ZoneInfo("Asia/Jakarta")
IDX_TICKERS_PATH = Path(__file__).resolve().parents[1] / "config" / "idx_tickers.txt"

DEFAULT_IDX_SEED_CODES = [
    "BBCA", "BBRI", "BMRI", "BBNI", "TLKM", "ASII", "UNVR", "ICBP", "INDF", "KLBF",
    "CPIN", "AMRT", "ANTM", "INCO", "ADRO", "PTBA", "ITMG", "PGAS", "MEDC", "AKRA",
    "BRPT", "TPIA", "MDKA", "MBMA", "NCKL", "AMMN", "GOTO", "BUKA", "EXCL", "ISAT",
    "TOWR", "TBIG", "SMGR", "INTP", "INKP", "TKIM", "UNTR", "JSMR", "BSDE", "CTRA",
    "PWON", "SMRA", "MIKA", "HEAL", "SILO", "ACES", "MAPI", "ERAA", "BRIS", "ARTO",
]


def load_all_idx_codes() -> list[str]:
    if IDX_TICKERS_PATH.exists():
        codes = [
            line.strip().upper()
            for line in IDX_TICKERS_PATH.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if codes:
            return codes
    return DEFAULT_IDX_SEED_CODES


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
    max_candidates: int | None = 250,
    include_illiquid: bool = False,
) -> list[AssetCandidate]:
    """Deterministic IDX universe filter; flags `is_liquid` accurately and optionally keeps all stocks."""
    fca = fca_codes or set()
    syariah = syariah_codes or set()
    candidates: list[AssetCandidate] = []

    for row in rows:
        base_code = str(row["base_code"]).upper()
        is_fca = base_code in fca or bool(row.get("is_fca", False))
        last_price = float(row.get("last_price", 0) or 0)
        avg_val = float(row.get("avg_daily_value", 0) or 0)
        pct = float(row.get("price_change_24h_pct", 0) or 0)
        if last_price <= 0:
            continue

        is_liquid = (not is_fca) and (last_price >= min_price_idr) and (avg_val >= min_avg_daily_value_idr)
        if not include_illiquid and not is_liquid:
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
                is_liquid=is_liquid,
                is_fca=is_fca,
                is_syariah=base_code in syariah,
            )
        )

    candidates.sort(key=lambda c: c.avg_daily_value, reverse=True)
    return candidates[:max_candidates] if max_candidates else candidates


class YFinanceIdxProvider(MarketDataProvider):
    """Chunked Yahoo Finance (*.JK) provider scanning ALL IDX stocks in batch passes."""

    def __init__(
        self,
        seed_codes: list[str] | None = None,
        chunk_size: int = 50,
        chunk_delay_sec: float = 2.0,
        min_avg_daily_value_idr: float = 1_000_000_000.0,
        min_price_idr: float = 51.0,
        fca_codes: set[str] | None = None,
        syariah_codes: set[str] | None = None,
        include_illiquid: bool = True,
    ) -> None:
        self.seed_codes = seed_codes or load_all_idx_codes()
        self.chunk_size = chunk_size
        self.chunk_delay_sec = chunk_delay_sec
        self.min_avg_daily_value_idr = min_avg_daily_value_idr
        self.min_price_idr = min_price_idr
        self.fca_codes = fca_codes or set()
        self.syariah_codes = syariah_codes or set()
        self.include_illiquid = include_illiquid

    async def fetch_universe_with_1d_candles(
        self,
    ) -> tuple[list[AssetCandidate], dict[str, list[Candle]]]:
        """
        Downloads 1 year of daily OHLCV for ALL IDX stocks in ~20 chunked requests.
        Returns both the full AssetCandidate list (with accurate `is_liquid`) AND 1D candles map
        so the engine can analyze every stock without making 900+ separate Yahoo requests.
        """
        rows: list[dict[str, Any]] = []
        candles_by_symbol: dict[str, list[Candle]] = {}

        for idx in range(0, len(self.seed_codes), self.chunk_size):
            chunk = self.seed_codes[idx : idx + self.chunk_size]
            tickers = [f"{code}.JK" for code in chunk]
            include_ihsg = idx == 0
            if include_ihsg:
                tickers = ["^JKSE"] + tickers
            try:
                df = await asyncio.to_thread(
                    yf.download,
                    tickers=tickers,
                    period="2y",
                    interval="1d",
                    group_by="ticker",
                    progress=False,
                    threads=False,
                )
                if include_ihsg and "^JKSE" in df:
                    ihsg_sub = df["^JKSE"].dropna(subset=["Open", "High", "Low", "Close"])
                    if not ihsg_sub.empty:
                        candles_by_symbol["^JKSE"] = [
                            Candle(
                                ts_ms=int(pd.Timestamp(ts).timestamp() * 1000),
                                open=float(r["Open"]),
                                high=float(r["High"]),
                                low=float(r["Low"]),
                                close=float(r["Close"]),
                                volume=float(r.get("Volume", 0) or 0),
                            )
                            for ts, r in ihsg_sub.tail(500).iterrows()
                        ]
                for code in chunk:
                    sym = f"{code}.JK"
                    sub = df[sym] if len(tickers) > 1 and sym in df else df
                    if sub is None or sub.empty:
                        continue
                    sub = sub.dropna(subset=["Open", "High", "Low", "Close", "Volume"])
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
                    candles_by_symbol[sym] = [
                        Candle(
                            ts_ms=int(pd.Timestamp(ts).timestamp() * 1000),
                            open=float(r["Open"]),
                            high=float(r["High"]),
                            low=float(r["Low"]),
                            close=float(r["Close"]),
                            volume=float(r.get("Volume", 0) or 0),
                        )
                        for ts, r in sub.tail(500).iterrows()
                    ]
            except Exception as exc:
                logger.warning("yfinance IDX chunk %d failed: %r", idx, exc)
            if idx + self.chunk_size < len(self.seed_codes):
                await asyncio.sleep(self.chunk_delay_sec)

        candidates = filter_idx_stage1(
            rows,
            min_avg_daily_value_idr=self.min_avg_daily_value_idr,
            min_price_idr=self.min_price_idr,
            fca_codes=self.fca_codes,
            syariah_codes=self.syariah_codes,
            max_candidates=None if self.include_illiquid else 250,
            include_illiquid=self.include_illiquid,
        )
        return candidates, candles_by_symbol

    async def fetch_universe(self) -> list[AssetCandidate]:
        candidates, _ = await self.fetch_universe_with_1d_candles()
        return candidates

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
        return [
            Candle(
                ts_ms=int(pd.Timestamp(ts).timestamp() * 1000),
                open=float(row["Open"]),
                high=float(row["High"]),
                low=float(row["Low"]),
                close=float(row["Close"]),
                volume=float(row.get("Volume", 0) or 0),
            )
            for ts, row in df.iterrows()
        ]

    async def fetch_fundamental_snapshot(self, symbol: str) -> dict[str, Any]:
        """Auto-fetches IDX fundamental metrics from Yahoo Finance with I5 sanitization."""
        def _load() -> dict[str, Any]:
            info = yf.Ticker(symbol).info or {}
            raw_pbv = info.get("priceToBook")
            pbv = 0.0 if (raw_pbv is not None and float(raw_pbv) <= 0) else (float(raw_pbv) if raw_pbv is not None else None)

            raw_der = info.get("debtToEquity")
            if raw_der is not None:
                der_val = float(raw_der) / 100.0
                der: float | None = 0.0 if der_val < 0 else der_val
            else:
                der = None

            raw_dy = info.get("dividendYield")
            if raw_dy is not None:
                dy_f = float(raw_dy)
                # yfinance >=0.2.50 returns dividendYield already in percent (e.g. 4.5 for 4.5%)
                dy_pct: float | None = dy_f if dy_f > 1.0 else dy_f * 100.0
            else:
                dy_pct = None

            return {
                "symbol": symbol,
                "sector": info.get("sector"),
                "per": info.get("trailingPE"),
                "pbv": pbv,
                "roe_pct": (float(info["returnOnEquity"]) * 100.0) if info.get("returnOnEquity") is not None else None,
                "der": der,
                "npm_pct": (float(info["profitMargins"]) * 100.0) if info.get("profitMargins") is not None else None,
                "eps_growth_yoy_pct": (float(info["earningsGrowth"]) * 100.0) if info.get("earningsGrowth") is not None else None,
                "revenue_growth_yoy_pct": (float(info["revenueGrowth"]) * 100.0) if info.get("revenueGrowth") is not None else None,
                "dividend_yield_pct": dy_pct,
                "market_cap_idr": info.get("marketCap"),
            }

        try:
            return await asyncio.to_thread(_load)
        except Exception as exc:
            logger.warning("yfinance fundamental fetch failed for %s: %r", symbol, exc)
            return {"symbol": symbol}
