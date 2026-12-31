"""
Per-provider observability metrics & session-expiry alert tracking for `idx-sidecar`.

Tracks latency (avg & p95), cache hit ratio, error rate, HTTP 401/403/429 & Cloudflare
blocked counts per upstream provider (`yahoo`, `msn`, `ipot`, `idx`, `stockbit`, `ksei`, `news`),
plus clear alerts when the opt-in Stockbit session expires or approaches expiry.
"""
from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("idx_sidecar.metrics")


@dataclass
class ProviderStats:
    provider: str
    requests_total: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    stale_fallbacks: int = 0
    errors_total: int = 0
    status_401: int = 0
    status_403: int = 0
    status_429: int = 0
    status_blocked: int = 0
    timeouts: int = 0
    latencies_ms: deque[float] = field(default_factory=lambda: deque(maxlen=200))
    last_error: str | None = None
    last_error_at: str | None = None
    last_success_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        lats = sorted(self.latencies_ms)
        avg_ms = round(sum(lats) / len(lats), 1) if lats else 0.0
        p95_idx = min(len(lats) - 1, int(0.95 * len(lats))) if lats else 0
        p95_ms = round(lats[p95_idx], 1) if lats else 0.0
        cache_den = self.cache_hits + self.cache_misses
        hit_ratio = round(self.cache_hits / cache_den, 4) if cache_den > 0 else 0.0
        err_rate = round(self.errors_total / self.requests_total, 4) if self.requests_total > 0 else 0.0
        return {
            "provider": self.provider,
            "requests_total": self.requests_total,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "cache_hit_ratio": hit_ratio,
            "stale_fallbacks": self.stale_fallbacks,
            "errors_total": self.errors_total,
            "error_rate": err_rate,
            "status_401": self.status_401,
            "status_403": self.status_403,
            "status_429": self.status_429,
            "status_blocked": self.status_blocked,
            "timeouts": self.timeouts,
            "avg_latency_ms": avg_ms,
            "p95_latency_ms": p95_ms,
            "last_error": self.last_error,
            "last_error_at": self.last_error_at,
            "last_success_at": self.last_success_at,
        }


class SidecarMetricsRegistry:
    """Thread-safe metrics registry for IDX sidecar observability."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._providers: dict[str, ProviderStats] = {}
        self._session_alert: dict[str, Any] = {
            "provider": "stockbit",
            "state": "unknown",  # unknown | healthy | expiring_soon | expired | not_configured
            "logged_in": False,
            "renewable": False,
            "expired": False,
            "message": None,
            "checked_at": None,
        }
        self._coalesced_requests: int = 0

    def _get(self, provider: str) -> ProviderStats:
        key = (provider or "unknown").strip().lower()
        if key not in self._providers:
            self._providers[key] = ProviderStats(provider=key)
        return self._providers[key]

    def record_coalesced(self) -> None:
        with self._lock:
            self._coalesced_requests += 1

    def record_cache_hit(self, provider: str, *, latency_ms: float = 0.0, stale: bool = False) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            st = self._get(provider)
            st.requests_total += 1
            st.cache_hits += 1
            if stale:
                st.stale_fallbacks += 1
            st.latencies_ms.append(max(0.0, float(latency_ms)))
            st.last_success_at = now_iso

    def record_upstream_success(self, provider: str, *, latency_ms: float, cached_by_cli: bool = False) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            st = self._get(provider)
            st.requests_total += 1
            if cached_by_cli:
                st.cache_hits += 1
            else:
                st.cache_misses += 1
            st.latencies_ms.append(max(0.0, float(latency_ms)))
            st.last_success_at = now_iso

    def record_upstream_error(
        self,
        provider: str,
        *,
        latency_ms: float,
        http_status: int | None = None,
        error_code: str | None = None,
        message: str = "",
        used_stale_fallback: bool = False,
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            st = self._get(provider)
            st.requests_total += 1
            st.cache_misses += 1
            st.errors_total += 1
            st.latencies_ms.append(max(0.0, float(latency_ms)))
            if http_status == 401:
                st.status_401 += 1
            elif http_status == 403:
                st.status_403 += 1
            elif http_status == 429:
                st.status_429 += 1
            if error_code == "blocked":
                st.status_blocked += 1
            if error_code == "timeout":
                st.timeouts += 1
            if used_stale_fallback:
                st.stale_fallbacks += 1
            st.last_error = message[:300]
            st.last_error_at = now_iso

        logger.warning(
            "IDX provider error | provider=%s status=%s code=%s fallback=%s latency_ms=%.1f msg=%s",
            provider,
            http_status,
            error_code,
            used_stale_fallback,
            latency_ms,
            message[:200],
        )

    def update_stockbit_session_status(self, status_payload: dict[str, Any]) -> dict[str, Any]:
        """Evaluates `idx -o json stockbit status` and raises clear alerts on expiry (never logs tokens)."""
        now_iso = datetime.now(timezone.utc).isoformat()
        logged_in = bool(status_payload.get("logged_in", False))
        renewable = bool(status_payload.get("renewable", False))
        expired = bool(status_payload.get("expired", False))
        reason = status_payload.get("reason")
        refresh_info = status_payload.get("refresh") or {}
        refresh_in = refresh_info.get("expires_in_secs")

        if expired:
            state = "expired"
            msg = (
                "ALERT: Sesi login Stockbit sudah kedaluwarsa. "
                "Jalankan `docker compose exec idx-sidecar idx stockbit login --manual` untuk memperbarui sesi."
            )
            logger.error(msg)
        elif not logged_in:
            state = "not_configured"
            msg = str(reason or "Sesi Stockbit belum aktif (menggunakan provider publik gratis IPOT/Yahoo/MSN/IDX/KSEI).")
        elif isinstance(refresh_in, (int, float)) and refresh_in < 86400:
            state = "expiring_soon"
            hrs = max(0.0, float(refresh_in) / 3600.0)
            msg = (
                f"WARNING: Refresh token Stockbit akan kedaluwarsa dalam ~{hrs:.1f} jam. "
                "Siapkan pembaruan sesi dengan `idx stockbit login`."
            )
            logger.warning(msg)
        elif not renewable:
            state = "expiring_soon"
            msg = "WARNING: Sesi Stockbit tidak dapat auto-refresh (refresh token tidak tersedia/habis)."
            logger.warning(msg)
        else:
            state = "healthy"
            msg = None

        snap = {
            "provider": "stockbit",
            "state": state,
            "logged_in": logged_in,
            "renewable": renewable,
            "expired": expired,
            "refresh_expires_in_secs": refresh_in if isinstance(refresh_in, (int, float)) else None,
            "message": msg,
            "checked_at": now_iso,
        }
        with self._lock:
            self._session_alert = snap
        return snap

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "coalesced_requests": self._coalesced_requests,
                "stockbit_session": dict(self._session_alert),
                "providers": {k: v.to_dict() for k, v in sorted(self._providers.items())},
            }
