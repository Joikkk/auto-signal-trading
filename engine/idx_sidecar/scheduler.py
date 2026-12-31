"""
IDX-session-aligned background scheduler for `idx-sidecar`.

Schedule aligned to regular BEI/IDX trading hours (WIB / Asia/Jakarta):
  - Near-real-time (during active IDX session: Pre-Open / Open / Pre-Close):
      * Refreshes `broksum` and `bandar` for the configured liquid IDX watchlist.
  - Batch / Periodic (pre-open, post-close, and low-frequency off-hours):
      * Mass `screener` presets (`large-cap`, `high-dividend`, `low-pe`)
      * `fundamentals` + `corporate_actions` + `news` per watchlist ticker
      * `ownership` (KSEI snapshot sync + per-ticker holders/composition)
  - Session Health Monitor:
      * Periodically checks `idx stockbit status` and emits a clear alert if expired/expiring.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

from engine.idx_sidecar.adapter import IdxSidecarAdapter
from engine.idx_sidecar.store import is_idx_session_active
from engine.idx_sidecar.validation import validate_idx_tickers

logger = logging.getLogger("idx_sidecar.scheduler")

DEFAULT_WATCHLIST = ["BBCA", "BBRI", "BMRI", "TLKM", "ASII", "DSSA", "KETR", "ADRO", "AMMN", "BBNI"]


class IdxSidecarScheduler:
    def __init__(
        self,
        adapter: IdxSidecarAdapter,
        *,
        watchlist: list[str] | None = None,
        tick_seconds: int = 30,
        near_rt_interval_secs: int = 120,
        off_hours_broksum_interval_secs: int = 1800,
        screener_interval_secs: int = 1800,
        fundamentals_interval_secs: int = 21600,
        ownership_interval_secs: int = 43200,
        session_check_interval_secs: int = 1800,
    ) -> None:
        self.adapter = adapter
        if watchlist is not None:
            self.watchlist = watchlist
        else:
            raw = os.getenv("IDX_SIDECAR_WATCHLIST", ",".join(DEFAULT_WATCHLIST))
            try:
                self.watchlist = validate_idx_tickers(raw, max_count=50)
            except Exception:
                self.watchlist = list(DEFAULT_WATCHLIST)
        self.tick_seconds = max(5, int(tick_seconds))
        self.near_rt_interval_secs = max(60, int(near_rt_interval_secs))
        self.off_hours_broksum_interval_secs = max(300, int(off_hours_broksum_interval_secs))
        self.screener_interval_secs = max(300, int(screener_interval_secs))
        self.fundamentals_interval_secs = max(1800, int(fundamentals_interval_secs))
        self.ownership_interval_secs = max(3600, int(ownership_interval_secs))
        self.session_check_interval_secs = max(300, int(session_check_interval_secs))

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_runs: dict[str, float] = {
            "near_rt": 0.0,
            "off_hours_broksum": 0.0,
            "screener": 0.0,
            "fundamentals": 0.0,
            "ownership": 0.0,
            "session_check": 0.0,
        }

    def run_once(self, *, now_ts: float | None = None, session_active: bool | None = None) -> dict[str, Any]:
        """Executes due jobs synchronously (also used directly in unit tests)."""
        now = time.time() if now_ts is None else now_ts
        active = is_idx_session_active() if session_active is None else session_active
        executed: list[str] = []

        if (now - self._last_runs["session_check"]) >= self.session_check_interval_secs:
            self._last_runs["session_check"] = now
            self.adapter.check_stockbit_session()
            executed.append("session_check")

        # Near-real-time broksum + bandar refresh ONLY during active IDX session
        if active and (now - self._last_runs["near_rt"]) >= self.near_rt_interval_secs:
            self._last_runs["near_rt"] = now
            for ticker in self.watchlist:
                try:
                    self.adapter.get_broksum(ticker=ticker, period="1w")
                    self.adapter.get_bandar(ticker=ticker, period="1d")
                except Exception as exc:
                    logger.warning("Near-RT IDX refresh gagal (%s): %s", ticker, exc)
            try:
                self.adapter.get_brokers_leaderboard(period="1w")
            except Exception as exc:
                logger.warning("Near-RT leaderboard broker sync gagal: %s", exc)
            executed.append("near_rt")
        elif not active and (now - self._last_runs["off_hours_broksum"]) >= self.off_hours_broksum_interval_secs:
            # Low-frequency off-hours snapshot sync so Supabase cache stays warm after 16:00 WIB
            self._last_runs["off_hours_broksum"] = now
            for ticker in self.watchlist:
                try:
                    self.adapter.get_broksum(ticker=ticker, period="1w")
                except Exception as exc:
                    logger.warning("Off-hours broksum sync gagal (%s): %s", ticker, exc)
            try:
                self.adapter.get_brokers_leaderboard(period="1w")
            except Exception as exc:
                logger.warning("Off-hours leaderboard broker sync gagal: %s", exc)
            executed.append("off_hours_broksum")

        # Batch screener refresh
        if (now - self._last_runs["screener"]) >= self.screener_interval_secs:
            self._last_runs["screener"] = now
            for preset in ("large-cap", "high-dividend", "low-pe"):
                try:
                    self.adapter.get_screener(preset=preset, limit=25)
                except Exception as exc:
                    logger.warning("Batch screener gagal (preset=%s): %s", preset, exc)
            executed.append("screener")

        # Batch fundamentals + corporate actions
        if (now - self._last_runs["fundamentals"]) >= self.fundamentals_interval_secs:
            self._last_runs["fundamentals"] = now
            for ticker in self.watchlist:
                try:
                    self.adapter.get_fundamentals(ticker=ticker)
                except Exception as exc:
                    logger.warning("Batch fundamentals gagal (%s): %s", ticker, exc)
            executed.append("fundamentals")

        # Batch KSEI ownership sync + per-ticker snapshot
        if (now - self._last_runs["ownership"]) >= self.ownership_interval_secs:
            self._last_runs["ownership"] = now
            try:
                self.adapter.run_cli_json(["ownership", "sync"], provider_hint="ksei", timeout_override=60.0)
            except Exception as exc:
                logger.warning("KSEI ownership sync skipped/failed: %s", exc)
            for ticker in self.watchlist:
                try:
                    self.adapter.get_ownership(ticker=ticker)
                except Exception as exc:
                    logger.warning("Batch ownership gagal (%s): %s", ticker, exc)
            executed.append("ownership")

        return {"session_active": active, "executed": executed}

    def _loop(self) -> None:
        logger.info("IDX sidecar scheduler started | watchlist=%s", ",".join(self.watchlist))
        while not self._stop_event.is_set():
            try:
                self.run_once()
            except Exception as exc:
                logger.exception("IDX scheduler tick error: %s", exc)
            self._stop_event.wait(self.tick_seconds)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="idx-sidecar-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)
