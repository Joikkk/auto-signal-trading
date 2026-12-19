from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

from supabase import Client, create_client

from engine.providers.base import AssetCandidate, Candle

logger = logging.getLogger(__name__)


class SupabaseRepo:
    """Service-role Supabase repository used exclusively by Local Runner."""

    def __init__(self) -> None:
        url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        self.client: Client | None = create_client(url, key) if (url and key) else None
        if not self.client:
            logger.warning("SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY missing; running in local-only mode")

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def upsert_heartbeat(self, service_name: str, status: str, meta: dict[str, Any]) -> None:
        if not self.client:
            return
        self.client.table("system_health").upsert(
            {
                "service_name": service_name,
                "status": status,
                "meta": meta,
                "last_heartbeat_at": datetime.now(timezone.utc).isoformat(),
            }
        ).execute()

    def upsert_assets(self, candidates: list[AssetCandidate]) -> int:
        if not self.client or not candidates:
            return 0
        now_iso = datetime.now(timezone.utc).isoformat()
        rows = [
            {
                "market": c.market,
                "instrument_type": c.instrument_type,
                "symbol": c.symbol,
                "base_code": c.base_code,
                "display_name": c.display_name,
                "sector": c.sector,
                "tick_size": c.tick_size,
                "is_active": True,
                "is_liquid": c.is_liquid,
                "is_syariah": c.is_syariah,
                "is_fca": c.is_fca,
                "avg_daily_value": c.avg_daily_value,
                "last_price": c.last_price,
                "price_change_24h_pct": c.price_change_24h_pct,
                "last_price_at": now_iso,
                "updated_at": now_iso,
            }
            for c in candidates
        ]
        self.client.table("assets").upsert(
            rows, on_conflict="market,instrument_type,symbol"
        ).execute()
        return len(rows)

    def fetch_idx_holidays(self) -> set[str]:
        if not self.client:
            return set()
        resp = (
            self.client.table("market_calendar")
            .select("date")
            .eq("market", "idx")
            .eq("is_trading_day", False)
            .execute()
        )
        return {str(row["date"]) for row in (resp.data or [])}

    def fetch_reference_list(self, list_type: str) -> set[str]:
        if not self.client:
            return set()
        resp = (
            self.client.table("idx_reference_lists")
            .select("base_code")
            .eq("list_type", list_type)
            .execute()
        )
        return {str(row["base_code"]).upper() for row in (resp.data or [])}

    def upload_ohlcv_snapshot(
        self, market: str, symbol: str, timeframe: str, candles: list[Candle]
    ) -> None:
        """Uploads compact OHLCV JSON snapshot to private Supabase Storage bucket `ohlcv`."""
        if not self.client or not candles:
            return
        storage_path = f"{market}/{symbol}/{timeframe}.json"
        payload = json.dumps([c.to_kline_dict() for c in candles]).encode("utf-8")
        self.client.storage.from_("ohlcv").upload(
            path=storage_path,
            file=payload,
            file_options={"content-type": "application/json", "upsert": "true"},
        )
