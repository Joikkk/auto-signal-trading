"""
Supabase On-Demand Relay Worker for local `idx-sidecar`.

Polls `public.idx_sidecar_requests` (status = 'pending') so the Vercel-hosted web app
can invoke local `idx-sidecar` (including Stockbit broker summary & KSEI ownership)
securely via Supabase without exposing any local port or uploading session tokens.

Strictly isolated to IDX endpoints. Zero impact on Crypto workers.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from engine.idx_sidecar.adapter import IdxSidecarAdapter, IdxUpstreamError
from engine.idx_sidecar.validation import IdxValidationError

logger = logging.getLogger("idx_sidecar.relay")


def _parse_bool(val: Any, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def dispatch_sidecar_request(
    adapter: IdxSidecarAdapter,
    endpoint: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    """Dispatches a validated relay request dict to the matching IdxSidecarAdapter method."""
    force = _parse_bool(params.get("refresh"), default=False)
    ep = (endpoint or "").strip().lower()

    if ep == "broksum":
        mode = str(params.get("mode") or "ticker").strip().lower()
        investor_arg = str(params.get("investor") or params.get("investor_type") or "all")
        flow_arg = str(params.get("flow") or params.get("flow_type") or "all")
        if mode == "brokers":
            return adapter.get_brokers_leaderboard(
                period=str(params.get("period") or "1w"),
                from_date=params.get("from"),
                to_date=params.get("to"),
                investor=investor_arg,
                flow=flow_arg,
                limit=params.get("limit") or 50,
                source=str(params.get("source") or "auto"),
                force_refresh=force,
            )
        if mode == "broker":
            return adapter.get_broker_stocks(
                broker_code=str(params.get("broker") or ""),
                period=str(params.get("period") or "1w"),
                from_date=params.get("from"),
                to_date=params.get("to"),
                investor=investor_arg,
                flow=flow_arg,
                limit=params.get("limit") or 25,
                scan=params.get("scan") or 25,
                source=str(params.get("source") or "auto"),
                force_refresh=force,
            )
        return adapter.get_broksum(
            ticker=str(params.get("ticker") or ""),
            period=params.get("period"),
            date_str=params.get("date"),
            from_date=params.get("from"),
            to_date=params.get("to"),
            investor=investor_arg,
            flow=flow_arg,
            board=str(params.get("board") or "all"),
            source=str(params.get("source") or "auto"),
            include_bandar=_parse_bool(params.get("bandar"), default=True),
            force_refresh=force,
        )

    if ep == "bandar":
        return adapter.get_bandar(
            ticker=params.get("ticker"),
            period=str(params.get("period") or "1w"),
            date_str=params.get("date"),
            from_date=params.get("from"),
            to_date=params.get("to"),
            top=params.get("top") or 5,
            investor=str(params.get("investor") or "all"),
            board=str(params.get("board") or "all"),
            source=str(params.get("source") or "auto"),
            preset=params.get("preset"),
            filter_expr=params.get("filter"),
            sort=params.get("sort"),
            limit=params.get("limit") or 25,
            force_refresh=force,
        )

    if ep == "fundamentals":
        return adapter.get_fundamentals(
            ticker=str(params.get("ticker") or ""),
            include_technical=_parse_bool(params.get("technical"), default=True),
            include_actions=_parse_bool(params.get("actions"), default=True),
            include_news=_parse_bool(params.get("news"), default=True),
            provider=str(params.get("provider") or "auto"),
            force_refresh=force,
        )

    if ep == "screener":
        return adapter.get_screener(
            preset=params.get("preset"),
            filter_expr=params.get("filter"),
            sort=params.get("sort"),
            desc=not _parse_bool(params.get("asc"), default=False),
            limit=params.get("limit"),
            include_fundamentals=_parse_bool(params.get("fundamentals"), default=False),
            include_returns=_parse_bool(params.get("returns"), default=False),
            provider=params.get("provider"),
            force_refresh=force,
        )

    if ep == "ownership":
        return adapter.get_ownership(
            ticker=str(params.get("ticker") or ""),
            as_of=params.get("as_of"),
            include_composition=_parse_bool(params.get("composition"), default=True),
            include_institutions=_parse_bool(params.get("institutions"), default=True),
            force_refresh=force,
        )

    if ep == "compare":
        return adapter.get_compare(
            tickers=str(params.get("tickers") or params.get("symbols") or ""),
            include_broksum=_parse_bool(params.get("broksum"), default=True),
            include_actions=_parse_bool(params.get("actions"), default=True),
            include_news=_parse_bool(params.get("news"), default=True),
            force_refresh=force,
        )

    raise IdxValidationError(f"Endpoint relay tidak dikenal: '{endpoint}'.")


class IdxSidecarRelayWorker:
    """Background thread polling `public.idx_sidecar_requests` via service_role Supabase client."""

    def __init__(
        self,
        adapter: IdxSidecarAdapter,
        *,
        poll_interval_secs: float = 1.0,
        cleanup_interval_secs: float = 300.0,
    ) -> None:
        self.adapter = adapter
        self.poll_interval_secs = max(0.5, float(poll_interval_secs))
        self.cleanup_interval_secs = max(60.0, float(cleanup_interval_secs))
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_cleanup = 0.0
        self._missing_table_logged = False
        self._supabase = self._init_supabase()

    def _init_supabase(self) -> Any | None:
        if getattr(self.adapter.store, "_supabase", None) is not None:
            return self.adapter.store._supabase
        url = os.getenv("SUPABASE_URL", "").strip()
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        if not url or not key:
            return None
        try:
            from supabase import create_client

            return create_client(url, key)
        except Exception as exc:
            logger.warning("Supabase relay disabled: %s", exc)
            return None

    def process_once(self) -> int:
        if self._supabase is None:
            return 0

        now_ts = time.time()
        if (now_ts - self._last_cleanup) >= self.cleanup_interval_secs:
            self._last_cleanup = now_ts
            self._cleanup_old_rows()

        try:
            resp = (
                self._supabase.table("idx_sidecar_requests")
                .select("id,endpoint,query_params,created_at")
                .eq("status", "pending")
                .order("created_at", desc=False)
                .limit(5)
                .execute()
            )
            rows = resp.data or []
            self._missing_table_logged = False
        except Exception as exc:
            msg = str(exc)
            if "idx_sidecar_requests" in msg and ("does not exist" in msg or "PGRST205" in msg):
                if not self._missing_table_logged:
                    logger.warning(
                        "Tabel `public.idx_sidecar_requests` belum ada di Supabase. "
                        "Jalankan migrasi `supabase/migrations/20261231000002_idx_sidecar_relay.sql` di SQL Editor."
                    )
                    self._missing_table_logged = True
                return 0
            logger.warning("Gagal polling idx_sidecar_requests: %s", exc)
            return 0

        processed = 0
        for row in rows:
            req_id = row.get("id")
            if not req_id:
                continue
            endpoint = str(row.get("endpoint") or "")
            qparams = row.get("query_params") if isinstance(row.get("query_params"), dict) else {}

            # Claim atomically so two workers never process the same request
            try:
                now_iso = datetime.now(timezone.utc).isoformat()
                claim = (
                    self._supabase.table("idx_sidecar_requests")
                    .update({"status": "processing", "updated_at": now_iso})
                    .eq("id", req_id)
                    .eq("status", "pending")
                    .execute()
                )
                if not claim.data:
                    continue
            except Exception:
                continue

            logger.info("Processing Supabase IDX relay job id=%s endpoint=%s params=%s", req_id, endpoint, qparams)
            try:
                payload = dispatch_sidecar_request(self.adapter, endpoint, qparams)
                self._supabase.table("idx_sidecar_requests").update(
                    {
                        "status": "completed",
                        "response_json": payload,
                        "error_message": None,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }
                ).eq("id", req_id).execute()
                processed += 1
            except (IdxValidationError, IdxUpstreamError) as exc:
                self._supabase.table("idx_sidecar_requests").update(
                    {
                        "status": "error",
                        "error_message": str(exc),
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }
                ).eq("id", req_id).execute()
            except Exception as exc:
                logger.exception("Unhandled error in IDX relay job %s: %s", req_id, exc)
                self._supabase.table("idx_sidecar_requests").update(
                    {
                        "status": "error",
                        "error_message": f"Internal sidecar relay error: {exc}",
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }
                ).eq("id", req_id).execute()
        return processed

    def _cleanup_old_rows(self) -> None:
        if self._supabase is None:
            return
        try:
            cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
            self._supabase.table("idx_sidecar_requests").delete().lt("created_at", cutoff).execute()
        except Exception:
            pass

    def _loop(self) -> None:
        if self._supabase is None:
            logger.info("IDX sidecar relay worker skipped (SUPABASE_URL / SERVICE_ROLE_KEY unset).")
            return
        logger.info("IDX sidecar Supabase relay worker started (poll=%.1fs)", self.poll_interval_secs)
        while not self._stop_event.is_set():
            try:
                n = self.process_once()
                if n > 0:
                    continue  # immediately check if more jobs are queued
            except Exception as exc:
                logger.warning("IDX relay tick error: %s", exc)
            self._stop_event.wait(self.poll_interval_secs)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="idx-sidecar-relay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)
