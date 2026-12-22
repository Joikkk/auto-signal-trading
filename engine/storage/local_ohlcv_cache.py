from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.providers.base import Candle


class LocalDataCache:
    """SQLite cache on Local Runner for OHLCV + Day-1 sentiment/fundamental history snapshots."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ohlcv (
                    market TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    ts_ms INTEGER NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume REAL NOT NULL,
                    PRIMARY KEY (market, symbol, timeframe, ts_ms)
                );

                CREATE TABLE IF NOT EXISTS sentiment_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    captured_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sent_snap_sym
                    ON sentiment_snapshots (symbol, captured_at);

                CREATE TABLE IF NOT EXISTS fundamental_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    captured_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_fund_snap_sym
                    ON fundamental_snapshots (symbol, captured_at);

                CREATE TABLE IF NOT EXISTS kv_state (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ob_watchlist (
                    zone_key TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    tf_pair TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ob_wl_sym_tf
                    ON ob_watchlist (symbol, tf_pair);

                CREATE TABLE IF NOT EXISTS smc_watchlist (
                    zone_key TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    tf_pair TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_smc_wl_sym_tf_eng
                    ON smc_watchlist (symbol, tf_pair, engine);
                """
            )

    def upsert_ob_watchlist(self, zone_key: str, payload: dict[str, Any]) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ob_watchlist (zone_key, symbol, tf_pair, direction, status, payload_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(zone_key) DO UPDATE SET
                    status = excluded.status,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (
                    zone_key,
                    str(payload["symbol"]),
                    str(payload["tf_pair"]),
                    str(payload["direction"]),
                    str(payload.get("status", "WATCHLIST")),
                    json.dumps(payload),
                    now_iso,
                ),
            )

    def list_ob_watchlist(
        self, *, symbol: str | None = None, tf_pair: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if symbol:
            clauses.append("symbol = ?")
            args.append(symbol)
        if tf_pair:
            clauses.append("tf_pair = ?")
            args.append(tf_pair)
        if status:
            clauses.append("status = ?")
            args.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT payload_json FROM ob_watchlist {where} ORDER BY updated_at DESC",
                tuple(args),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for (raw,) in rows:
            try:
                out.append(json.loads(raw))
            except Exception:
                continue
        return out

    def delete_ob_watchlist(self, zone_keys: list[str]) -> int:
        if not zone_keys:
            return 0
        with self._connect() as conn:
            conn.executemany("DELETE FROM ob_watchlist WHERE zone_key = ?", [(k,) for k in zone_keys])
        return len(zone_keys)

    def upsert_smc_watchlist(self, zone_key: str, payload: dict[str, Any]) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO smc_watchlist (zone_key, symbol, tf_pair, engine, direction, status, payload_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(zone_key) DO UPDATE SET
                    status = excluded.status,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (
                    zone_key,
                    str(payload["symbol"]),
                    str(payload["tf_pair"]),
                    str(payload.get("engine", "V1_Pivot")),
                    str(payload["direction"]),
                    str(payload.get("status", "WATCHLIST")),
                    json.dumps(payload),
                    now_iso,
                ),
            )

    def list_smc_watchlist(
        self,
        *,
        symbol: str | None = None,
        tf_pair: str | None = None,
        engine: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if symbol:
            clauses.append("symbol = ?")
            args.append(symbol)
        if tf_pair:
            clauses.append("tf_pair = ?")
            args.append(tf_pair)
        if engine:
            clauses.append("engine = ?")
            args.append(engine)
        if status:
            clauses.append("status = ?")
            args.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT payload_json FROM smc_watchlist {where} ORDER BY updated_at DESC",
                tuple(args),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for (raw,) in rows:
            try:
                out.append(json.loads(raw))
            except Exception:
                continue
        return out

    def delete_smc_watchlist(self, zone_keys: list[str]) -> int:
        if not zone_keys:
            return 0
        with self._connect() as conn:
            conn.executemany("DELETE FROM smc_watchlist WHERE zone_key = ?", [(k,) for k in zone_keys])
        return len(zone_keys)

    def get_state(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value_json FROM kv_state WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row[0])
        except Exception:
            return default

    def set_state(self, key: str, value: Any) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kv_state (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(value), now_iso),
            )

    def upsert_candles(
        self, market: str, symbol: str, timeframe: str, candles: list[Candle]
    ) -> int:
        if not candles:
            return 0
        rows = [
            (market, symbol, timeframe, c.ts_ms, c.open, c.high, c.low, c.close, c.volume)
            for c in candles
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO ohlcv (market, symbol, timeframe, ts_ms, open, high, low, close, volume)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(market, symbol, timeframe, ts_ms) DO UPDATE SET
                    open=excluded.open,
                    high=excluded.high,
                    low=excluded.low,
                    close=excluded.close,
                    volume=excluded.volume
                """,
                rows,
            )
        return len(rows)

    def get_candles(
        self, market: str, symbol: str, timeframe: str, limit: int = 300
    ) -> list[Candle]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT ts_ms, open, high, low, close, volume
                FROM ohlcv
                WHERE market = ? AND symbol = ? AND timeframe = ?
                ORDER BY ts_ms DESC
                LIMIT ?
                """,
                (market, symbol, timeframe, limit),
            ).fetchall()
        rows.reverse()
        return [Candle(*r) for r in rows]

    def record_sentiment_snapshot(self, symbol: str, payload: dict[str, Any]) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sentiment_snapshots (symbol, captured_at, payload_json) VALUES (?, ?, ?)",
                (symbol, now_iso, json.dumps(payload)),
            )

    def record_fundamental_snapshot(self, symbol: str, payload: dict[str, Any]) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO fundamental_snapshots (symbol, captured_at, payload_json) VALUES (?, ?, ?)",
                (symbol, now_iso, json.dumps(payload)),
            )
