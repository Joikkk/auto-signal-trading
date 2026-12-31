"""
IDX-session-aware TTL policy + two-tier snapshot cache store (local SQLite + optional Supabase).

Cache TTLs automatically adapt to regular BEI/IDX trading hours in Asia/Jakarta (WIB):
  - Active IDX session (Pre-Open / Open / Pre-Close):
      * Near-real-time (`broksum`, `bandar`): short TTL (90s)
      * Batch (`screener`, `fundamentals`, `ownership`): medium/long TTL
  - Outside IDX trading hours (Break / Closed / Weekend):
      * Longer TTL to avoid redundant upstream requests when exchange data is static.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

logger = logging.getLogger("idx_sidecar.store")
WIB = ZoneInfo("Asia/Jakarta")

# TTL table in seconds: (active_session_ttl, off_hours_ttl)
ENDPOINT_TTLS: dict[str, tuple[int, int]] = {
    "broksum": (90, 1800),        # Near-real-time during IDX hours; 30m after close
    "bandar": (120, 1800),        # Near-real-time during IDX hours; 30m after close
    "screener": (900, 3600),      # 15m batch during session; 1h off-hours
    "fundamentals": (21600, 43200),  # 6h session / 12h off-hours
    "ownership": (43200, 86400),  # 12h session / 24h off-hours (KSEI monthly)
    "compare": (180, 1800),       # 3m during session / 30m off-hours
}


def get_idx_session_status(now: datetime | None = None, holidays: set[str] | None = None) -> str:
    """
    Computes regular BEI (IDX) session status in WIB (`Asia/Jakarta`).
    Returns one of: `Pre-Open`, `Open`, `Break`, `Pre-Close`, `Closed`, `Libur`.
    """
    dt = (now or datetime.now(timezone.utc)).astimezone(WIB)
    if dt.weekday() >= 5:
        return "Closed"
    if holidays and dt.strftime("%Y-%m-%d") in holidays:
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


def is_idx_session_active(now: datetime | None = None, holidays: set[str] | None = None) -> bool:
    return get_idx_session_status(now=now, holidays=holidays) in {"Pre-Open", "Open", "Pre-Close"}


def get_ttl_for_endpoint(endpoint: str, now: datetime | None = None, holidays: set[str] | None = None) -> int:
    active_ttl, off_ttl = ENDPOINT_TTLS.get(endpoint, (300, 1800))
    return active_ttl if is_idx_session_active(now=now, holidays=holidays) else off_ttl


@dataclass
class SnapshotEntry:
    cache_key: str
    endpoint: str
    ticker: str | None
    source_provider: str
    as_of: str
    payload: dict[str, Any]
    stored_at: float
    ttl_seconds: int

    def is_fresh(self, now_ts: float | None = None) -> bool:
        now = time.time() if now_ts is None else now_ts
        return (now - self.stored_at) < max(1, self.ttl_seconds)

    def age_seconds(self, now_ts: float | None = None) -> int:
        now = time.time() if now_ts is None else now_ts
        return max(0, int(now - self.stored_at))


class IdxSnapshotStore:
    """
    Thread-safe local SQLite snapshot store with optional async-safe Supabase mirror
    (`public.idx_sidecar_snapshots`) for `/api/idx/*` fallback & periodic batch reads.
    """

    def __init__(self, db_path: str | Path, *, enable_supabase: bool = True) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_sqlite()
        self._supabase = self._init_supabase() if enable_supabase else None

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_sqlite(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS idx_snapshots (
                    cache_key TEXT PRIMARY KEY,
                    endpoint TEXT NOT NULL,
                    ticker TEXT,
                    source_provider TEXT NOT NULL,
                    as_of TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    stored_at REAL NOT NULL,
                    ttl_seconds INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_snapshots_ep_ticker ON idx_snapshots (endpoint, ticker)"
            )
            conn.commit()

    def _init_supabase(self) -> Any | None:
        url = os.getenv("SUPABASE_URL", "").strip()
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        if not url or not key:
            return None
        try:
            from supabase import create_client

            return create_client(url, key)
        except Exception as exc:
            logger.warning("Supabase mirror disabled for idx_sidecar: %s", exc)
            return None

    def get(self, cache_key: str) -> SnapshotEntry | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM idx_snapshots WHERE cache_key = ?", (cache_key,)
            ).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row["payload_json"])
        except Exception:
            return None
        return SnapshotEntry(
            cache_key=row["cache_key"],
            endpoint=row["endpoint"],
            ticker=row["ticker"],
            source_provider=row["source_provider"],
            as_of=row["as_of"],
            payload=payload,
            stored_at=float(row["stored_at"]),
            ttl_seconds=int(row["ttl_seconds"]),
        )

    def put(
        self,
        *,
        cache_key: str,
        endpoint: str,
        ticker: str | None,
        source_provider: str,
        as_of: str,
        payload: dict[str, Any],
        ttl_seconds: int,
        mirror_supabase: bool = True,
    ) -> SnapshotEntry:
        now_ts = time.time()
        entry = SnapshotEntry(
            cache_key=cache_key,
            endpoint=endpoint,
            ticker=ticker,
            source_provider=source_provider,
            as_of=as_of,
            payload=payload,
            stored_at=now_ts,
            ttl_seconds=max(1, int(ttl_seconds)),
        )
        encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO idx_snapshots
                    (cache_key, endpoint, ticker, source_provider, as_of, payload_json, stored_at, ttl_seconds)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    endpoint = excluded.endpoint,
                    ticker = excluded.ticker,
                    source_provider = excluded.source_provider,
                    as_of = excluded.as_of,
                    payload_json = excluded.payload_json,
                    stored_at = excluded.stored_at,
                    ttl_seconds = excluded.ttl_seconds
                """,
                (
                    entry.cache_key,
                    entry.endpoint,
                    entry.ticker,
                    entry.source_provider,
                    entry.as_of,
                    encoded,
                    entry.stored_at,
                    entry.ttl_seconds,
                ),
            )
            conn.commit()

        if mirror_supabase and self._supabase is not None:
            try:
                now_iso = datetime.now(timezone.utc).isoformat()
                self._supabase.table("idx_sidecar_snapshots").upsert(
                    {
                        "cache_key": entry.cache_key,
                        "endpoint": entry.endpoint,
                        "ticker": entry.ticker,
                        "source_provider": entry.source_provider,
                        "as_of": entry.as_of,
                        "payload_json": payload,
                        "ttl_seconds": entry.ttl_seconds,
                        "stale": bool(payload.get("stale", False)),
                        "updated_at": now_iso,
                    },
                    on_conflict="cache_key",
                ).execute()
            except Exception as exc:
                logger.warning("Gagal mirror snapshot IDX ke Supabase (%s): %s", cache_key, exc)

        return entry

    def list_by_endpoint(
        self,
        endpoint: str,
        *,
        ticker_only: bool = False,
        limit: int = 80,
    ) -> list[SnapshotEntry]:
        sql = "SELECT * FROM idx_snapshots WHERE endpoint = ?"
        params: list[Any] = [endpoint]
        if ticker_only:
            sql += " AND ticker IS NOT NULL"
        sql += " ORDER BY stored_at DESC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        out: list[SnapshotEntry] = []
        for row in rows:
            try:
                payload = json.loads(row["payload_json"])
            except Exception:
                continue
            out.append(
                SnapshotEntry(
                    cache_key=row["cache_key"],
                    endpoint=row["endpoint"],
                    ticker=row["ticker"],
                    source_provider=row["source_provider"],
                    as_of=row["as_of"],
                    payload=payload,
                    stored_at=float(row["stored_at"]),
                    ttl_seconds=int(row["ttl_seconds"]),
                )
            )
        return out

    def stats(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM idx_snapshots").fetchone()[0]
            by_ep = conn.execute(
                "SELECT endpoint, COUNT(*) AS cnt FROM idx_snapshots GROUP BY endpoint"
            ).fetchall()
        return {
            "sqlite_path": str(self.db_path),
            "supabase_mirror_enabled": self._supabase is not None,
            "total_snapshots": int(total),
            "by_endpoint": {r["endpoint"]: int(r["cnt"]) for r in by_ep},
        }
