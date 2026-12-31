"""
Internal CLI Adapter for `fzn0x/idx` (`idx` binary):
  - Executes `idx` strictly via argv list (`shell=False`) with sanitized inputs.
  - Enforces per-call timeout & limited retry with jitter/backoff on transient failures.
  - Detects HTTP 401/403/429, Cloudflare `blocked`, and Stockbit session expiration.
  - Deduplicates concurrent in-flight requests (singleflight request coalescing).
  - Serves fresh cache during IDX-session-aware TTL and falls back to last known
    snapshot (`stale: true`, `fallback_reason`) whenever an upstream provider fails.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from engine.idx_sidecar.metrics import SidecarMetricsRegistry
from engine.idx_sidecar.normalizer import (
    aggregate_brokers_leaderboard_from_records,
    extract_broker_stocks_from_records,
    normalize_bandar_envelope,
    normalize_bandar_screen_envelope,
    normalize_broker_stocks_envelope,
    normalize_broksum_envelope,
    normalize_fundamentals_bundle,
    normalize_history_envelope,
    normalize_ownership_bundle,
    normalize_screener_envelope,
)
from engine.idx_sidecar.store import IdxSnapshotStore, get_idx_session_status, get_ttl_for_endpoint
from engine.idx_sidecar.validation import (
    ALLOWED_BANDAR_PRESETS,
    ALLOWED_BANDAR_SORTS,
    ALLOWED_BOARDS,
    ALLOWED_INVESTORS,
    ALLOWED_PERIODS,
    ALLOWED_PROVIDERS,
    ALLOWED_SCREEN_PRESETS,
    ALLOWED_SCREEN_SORTS,
    ALLOWED_SOURCES,
    validate_broker_code,
    validate_choice,
    validate_date_range,
    validate_filter_dsl,
    validate_history_tf,
    validate_idx_ticker,
    validate_idx_tickers,
    validate_iso_date,
    validate_limit,
    validate_top,
)

logger = logging.getLogger("idx_sidecar.adapter")

HTTP_STATUS_RE = re.compile(r"\b(401|403|429|500|502|503|504)\b")
SECRET_REDACT_RE = re.compile(
    r"(?i)(token|cookie|crumb|authorization|password|secret|key)\s*[:=]\s*[^\s,;\"']+"
)


def _redact(text: str) -> str:
    return SECRET_REDACT_RE.sub(r"\1=<redacted>", text or "")


@dataclass
class CliResult:
    exit_code: int
    stdout: str
    stderr: str
    latency_ms: float


class IdxUpstreamError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        provider: str = "idx",
        code: str = "provider",
        http_status: int | None = None,
        exit_code: int = 3,
    ) -> None:
        super().__init__(_redact(message))
        self.provider = provider
        self.code = code
        self.http_status = http_status
        self.exit_code = exit_code


class _SingleFlight:
    """Thread-safe in-flight request coalescing by cache key."""

    def __init__(self, metrics: SidecarMetricsRegistry) -> None:
        self._lock = threading.Lock()
        self._inflight: dict[str, Future[dict[str, Any]]] = {}
        self._metrics = metrics

    def run(self, key: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        owner = False
        with self._lock:
            fut = self._inflight.get(key)
            if fut is None:
                fut = Future()
                self._inflight[key] = fut
                owner = True
            else:
                self._metrics.record_coalesced()

        if not owner:
            return copy.deepcopy(fut.result())

        try:
            result = fn()
            fut.set_result(result)
            return copy.deepcopy(result)
        except Exception as exc:
            fut.set_exception(exc)
            raise
        finally:
            with self._lock:
                self._inflight.pop(key, None)


class IdxSidecarAdapter:
    """High-level isolated IDX Sidecar adapter wrapping `fzn0x/idx`."""

    def __init__(
        self,
        *,
        binary_path: str | None = None,
        store: IdxSnapshotStore | None = None,
        metrics: SidecarMetricsRegistry | None = None,
        timeout_secs: float | None = None,
        max_retries: int = 1,
        runner: Callable[[list[str], dict[str, str], float], CliResult] | None = None,
    ) -> None:
        self.binary_path = self._resolve_binary(binary_path)
        data_dir = Path(os.getenv("IDX_SIDECAR_DATA_DIR", "./engine/data/idx_sidecar"))
        self.store = store or IdxSnapshotStore(data_dir / "idx_sidecar_snapshots.sqlite")
        self.metrics = metrics or SidecarMetricsRegistry()
        self.timeout_secs = float(timeout_secs if timeout_secs is not None else os.getenv("IDX_TIMEOUT_SECS", "15"))
        self.max_retries = max(0, min(3, int(max_retries)))
        self._runner = runner or self._subprocess_runner
        self._singleflight = _SingleFlight(self.metrics)

    @staticmethod
    def _resolve_binary(explicit: str | None) -> str:
        candidates = [
            explicit,
            os.getenv("IDX_BIN"),
            "/usr/local/bin/idx",
            str(Path.home() / ".local" / "bin" / "idx"),
            "idx",
        ]
        for cand in candidates:
            if not cand:
                continue
            if os.path.isabs(cand) and os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
            found = shutil.which(cand)
            if found:
                return found
        return explicit or os.getenv("IDX_BIN") or "idx"

    def _build_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["IDX_OUTPUT"] = "json"
        env["NO_COLOR"] = "1"
        env["IDX_PROGRESS"] = "never"
        cache_dir = os.getenv("IDX_CACHE_DIR")
        if cache_dir:
            Path(cache_dir).mkdir(parents=True, exist_ok=True)
            env["IDX_CACHE_DIR"] = cache_dir
        return env

    def _subprocess_runner(self, args: list[str], env: dict[str, str], timeout_s: float) -> CliResult:
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                [self.binary_path, *args],
                capture_output=True,
                text=True,
                env=env,
                timeout=timeout_s,
                check=False,
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            return CliResult(
                exit_code=int(proc.returncode),
                stdout=proc.stdout or "",
                stderr=proc.stderr or "",
                latency_ms=elapsed,
            )
        except subprocess.TimeoutExpired as exc:
            elapsed = (time.perf_counter() - t0) * 1000.0
            raise IdxUpstreamError(
                f"idx CLI timed out after {timeout_s:.1f}s",
                code="timeout",
                exit_code=3,
            ) from exc
        except FileNotFoundError as exc:
            elapsed = (time.perf_counter() - t0) * 1000.0
            raise IdxUpstreamError(
                f"Binary `idx` tidak ditemukan di '{self.binary_path}'. Pasang `fzn0x/idx` terlebih dahulu.",
                code="binary_missing",
                exit_code=6,
            ) from exc

    def _classify_cli_error(self, res: CliResult, default_provider: str) -> IdxUpstreamError:
        err_code = "provider"
        err_msg = (res.stderr or res.stdout or f"idx exited with code {res.exit_code}").strip()
        try:
            parsed = json.loads(res.stderr.strip().splitlines()[-1])
            if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
                err_code = str(parsed["error"].get("code") or err_code)
                err_msg = str(parsed["error"].get("message") or err_msg)
        except Exception:
            pass

        http_status: int | None = None
        m = HTTP_STATUS_RE.search(err_msg)
        if m:
            http_status = int(m.group(1))

        lower = err_msg.lower()
        provider = default_provider
        for pname in ("stockbit", "ipot", "yahoo", "msn", "ksei", "idx"):
            if pname in lower:
                provider = pname
                break

        if "unauthorized" in lower or "session expired" in lower or "refused the refresh" in lower:
            http_status = http_status or 401
        elif "forbidden" in lower or "cloudflare" in lower or err_code == "blocked":
            http_status = http_status or 403
        elif "too many requests" in lower or "rate limit" in lower:
            http_status = http_status or 429

        return IdxUpstreamError(
            err_msg,
            provider=provider,
            code=err_code,
            http_status=http_status,
            exit_code=res.exit_code,
        )

    def run_cli_json(
        self,
        args: list[str],
        *,
        provider_hint: str = "idx",
        allow_retry: bool = True,
        timeout_override: float | None = None,
    ) -> dict[str, Any]:
        """Executes `idx -o json ...` with timeout + bounded retry and records per-provider metrics."""
        cmd = ["-o", "json", "--timeout", str(int(max(5, self.timeout_secs))), *args]
        env = self._build_env()
        proc_timeout = (timeout_override or self.timeout_secs) + 8.0
        attempts = (self.max_retries + 1) if allow_retry else 1
        last_exc: IdxUpstreamError | None = None

        for attempt in range(attempts):
            try:
                res = self._runner(cmd, env, proc_timeout)
            except IdxUpstreamError as exc:
                last_exc = exc
                self.metrics.record_upstream_error(
                    provider_hint,
                    latency_ms=proc_timeout * 1000.0,
                    http_status=exc.http_status,
                    error_code=exc.code,
                    message=str(exc),
                )
                if attempt + 1 < attempts and exc.code == "timeout":
                    time.sleep(0.4 * (attempt + 1))
                    continue
                raise

            if res.exit_code == 0:
                try:
                    payload = json.loads(res.stdout)
                except json.JSONDecodeError as exc:
                    err = IdxUpstreamError(
                        f"Output JSON tidak valid dari `idx`: {exc}",
                        provider=provider_hint,
                        code="invalid_json",
                        exit_code=1,
                    )
                    self.metrics.record_upstream_error(
                        provider_hint,
                        latency_ms=res.latency_ms,
                        error_code="invalid_json",
                        message=str(err),
                    )
                    raise err from exc

                prov = str(payload.get("provider") or provider_hint) if isinstance(payload, dict) else provider_hint
                cached_by_cli = bool(payload.get("cached", False)) if isinstance(payload, dict) else False
                self.metrics.record_upstream_success(
                    prov,
                    latency_ms=res.latency_ms,
                    cached_by_cli=cached_by_cli,
                )
                return payload

            err = self._classify_cli_error(res, provider_hint)
            last_exc = err
            # Do NOT retry deterministic usage/not_found/auth errors (401/403/404/exit 2/4/6)
            retryable = (
                attempt + 1 < attempts
                and err.exit_code == 3
                and err.http_status not in (401, 403)
                and err.code not in ("blocked", "usage", "not_found", "config")
            )
            if retryable:
                time.sleep(0.5 * (attempt + 1))
                continue

            self.metrics.record_upstream_error(
                err.provider,
                latency_ms=res.latency_ms,
                http_status=err.http_status,
                error_code=err.code,
                message=str(err),
            )
            raise err

        assert last_exc is not None
        raise last_exc

    @staticmethod
    def _make_cache_key(endpoint: str, params: dict[str, Any]) -> str:
        canonical = json.dumps(params, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        ticker = params.get("ticker") or "ALL"
        return f"idx:{endpoint}:{ticker}:{digest}"

    def _fetch_with_cache_and_fallback(
        self,
        *,
        endpoint: str,
        ticker: str | None,
        params: dict[str, Any],
        fetcher: Callable[[], dict[str, Any]],
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        cache_key = self._make_cache_key(endpoint, params)
        existing = self.store.get(cache_key)

        if existing is not None and not force_refresh and existing.is_fresh():
            self.metrics.record_cache_hit(existing.source_provider, latency_ms=0.5, stale=False)
            out = copy.deepcopy(existing.payload)
            out["cached"] = True
            out["stale"] = False
            out["cache_age_secs"] = existing.age_seconds()
            return out

        def _compute() -> dict[str, Any]:
            # Re-check cache in case another request just populated it
            recheck = self.store.get(cache_key)
            if recheck is not None and not force_refresh and recheck.is_fresh():
                self.metrics.record_cache_hit(recheck.source_provider, latency_ms=0.5, stale=False)
                out = copy.deepcopy(recheck.payload)
                out["cached"] = True
                out["stale"] = False
                out["cache_age_secs"] = recheck.age_seconds()
                return out

            try:
                fresh = fetcher()
                ttl = get_ttl_for_endpoint(endpoint)
                self.store.put(
                    cache_key=cache_key,
                    endpoint=endpoint,
                    ticker=ticker,
                    source_provider=str(fresh.get("source_provider") or "idx"),
                    as_of=str(fresh.get("as_of") or datetime.now(timezone.utc).isoformat()),
                    payload=fresh,
                    ttl_seconds=ttl,
                )
                fresh["cache_age_secs"] = 0
                return fresh
            except IdxUpstreamError as exc:
                # Fallback to last known good snapshot on 401/403/429/blocked/timeout/network errors
                fallback = self.store.get(cache_key)
                if fallback is not None:
                    self.metrics.record_cache_hit(fallback.source_provider, latency_ms=1.0, stale=True)
                    out = copy.deepcopy(fallback.payload)
                    out["cached"] = True
                    out["stale"] = True
                    out["fallback_reason"] = f"{exc.code} (status={exc.http_status or 'n/a'}): {exc}"
                    out["cache_age_secs"] = fallback.age_seconds()
                    warnings = list(out.get("warnings") or [])
                    warnings.append(
                        f"Menampilkan snapshot terakhir ({fallback.age_seconds()}s lalu) karena upstream error: {exc}"
                    )
                    out["warnings"] = warnings
                    return out
                raise

        return self._singleflight.run(cache_key, _compute)

    # ------------------------------------------------------------------
    # Public Domain Endpoints (1:1 with `/api/idx/*`)
    # ------------------------------------------------------------------
    def get_screener(
        self,
        *,
        preset: str | None = None,
        filter_expr: str | None = None,
        sort: str | None = None,
        desc: bool = True,
        limit: int | str | None = 25,
        include_fundamentals: bool = False,
        include_returns: bool = False,
        provider: str | None = None,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        v_preset = (
            validate_choice(preset, ALLOWED_SCREEN_PRESETS, field="preset", default="")
            if preset
            else None
        )
        v_filter = validate_filter_dsl(filter_expr)
        v_sort = (
            validate_choice(sort, ALLOWED_SCREEN_SORTS, field="sort", default="")
            if sort
            else None
        )
        v_limit = validate_limit(limit, default=25, min_val=1, max_val=100)
        v_provider = validate_choice(provider, ALLOWED_PROVIDERS, field="provider", default="auto")

        params = {
            "preset": v_preset,
            "filter": v_filter,
            "sort": v_sort,
            "desc": bool(desc),
            "limit": v_limit,
            "fundamentals": bool(include_fundamentals),
            "returns": bool(include_returns),
            "provider": v_provider,
        }

        def _fetch() -> dict[str, Any]:
            args = ["--provider", v_provider, "stocks", "screen", "--limit", str(v_limit)]
            if v_preset:
                args.extend(["--preset", v_preset])
            if v_filter:
                args.extend(["--filter", v_filter])
            if v_sort:
                args.extend(["--sort", v_sort])
                args.append("--desc" if desc else "--asc")
            if include_fundamentals:
                args.append("--fundamentals")
            if include_returns:
                args.append("--returns")
            env = self.run_cli_json(args, provider_hint="yahoo", timeout_override=max(30.0, self.timeout_secs))
            return normalize_screener_envelope(env)

        return self._fetch_with_cache_and_fallback(
            endpoint="screener",
            ticker=None,
            params=params,
            fetcher=_fetch,
            force_refresh=force_refresh,
        )

    # IDX trading holidays transcribed from `fzn0x/idx/data/holidays.csv` (2026–2027)
    _DEFAULT_IDX_HOLIDAYS: frozenset[str] = frozenset(
        {
            "2026-01-01", "2026-01-16", "2026-02-16", "2026-02-17", "2026-03-18",
            "2026-03-19", "2026-03-20", "2026-03-23", "2026-03-24", "2026-04-03",
            "2026-05-01", "2026-05-14", "2026-05-15", "2026-05-27", "2026-05-28",
            "2026-06-01", "2026-06-16", "2026-08-17", "2026-08-25", "2026-12-24",
            "2026-12-25", "2026-12-31",
            "2027-01-01", "2027-01-05", "2027-02-05", "2027-03-08", "2027-03-09",
            "2027-03-10", "2027-03-11", "2027-03-12", "2027-03-15", "2027-03-25",
            "2027-03-26", "2027-05-06", "2027-05-17", "2027-05-18", "2027-05-19",
            "2027-05-20", "2027-06-01", "2027-08-17", "2027-12-24", "2027-12-31",
        }
    )

    @classmethod
    def _load_idx_holidays(cls) -> set[str]:
        holidays = set(cls._DEFAULT_IDX_HOLIDAYS)
        csv_path = os.getenv("IDX_HOLIDAYS", "").strip()
        if csv_path and Path(csv_path).is_file():
            try:
                for line in Path(csv_path).read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or line.lower().startswith("date,"):
                        continue
                    part = line.split(",", 1)[0].strip()
                    if len(part) == 10 and part[4] == "-" and part[7] == "-":
                        holidays.add(part)
            except OSError:
                pass
        return holidays

    @classmethod
    def _is_idx_trading_day(cls, d: date, holidays: set[str]) -> bool:
        return d.weekday() < 5 and d.isoformat() not in holidays

    @classmethod
    def _latest_idx_trading_day(cls, d: date, holidays: set[str]) -> date:
        cur = d
        while not cls._is_idx_trading_day(cur, holidays):
            cur -= timedelta(days=1)
        return cur

    @classmethod
    def _resolve_period_dates(
        cls,
        period: str | None,
        from_date: str | None,
        to_date: str | None,
        *,
        now_wib: datetime | None = None,
    ) -> tuple[str | None, str | None]:
        """
        Converts `1d`/`1w`/`1m`/`3m` presets into effective `(from_iso, to_iso)` in WIB.
        - `1d`: respects IDX trading holiday calendar (`fzn0x/idx/data/holidays.csv`) + weekends,
          stepping back to the last open IDX trading day when closed.
        - `1w`/`1m`/`3m`: preserves full calendar/week ranges as-is.
        """
        if from_date or to_date:
            return from_date, to_date
        if not period:
            return None, None
        p = period.strip().lower()
        cur = (now_wib or datetime.now(ZoneInfo("Asia/Jakarta"))).date()
        if p == "1d":
            holidays = cls._load_idx_holidays()
            open_day = cls._latest_idx_trading_day(cur, holidays)
            return open_day.isoformat(), open_day.isoformat()

        while cur.weekday() >= 5:
            cur -= timedelta(days=1)
        if p == "1w":
            start = cur - timedelta(days=6)
        elif p == "1m":
            start = cur - timedelta(days=30)
        elif p == "3m":
            start = cur - timedelta(days=90)
        else:
            start = cur
        while start < cur and start.weekday() >= 5:
            start += timedelta(days=1)
        return start.isoformat(), cur.isoformat()

    @staticmethod
    def _normalize_flow(flow: str | None) -> str:
        f = (flow or "all").strip().lower()
        if f in ("accumulation", "akumulasi", "acc", "buy"):
            return "accumulation"
        if f in ("distribution", "distribusi", "dist", "sell"):
            return "distribution"
        return "all"

    @staticmethod
    def _record_matches_broksum_scope(
        rec: dict[str, Any],
        *,
        period: str | None,
        eff_from: str | None,
        eff_to: str | None,
        investor: str,
    ) -> bool:
        if not isinstance(rec, dict) or rec.get("mode") in ("broker", "brokers"):
            return False
        brok = rec.get("broksum")
        if not isinstance(brok, dict):
            return False
        rec_inv = str(brok.get("investor") or "all").strip().lower()
        if rec_inv != investor:
            return False
        rec_period = str(brok.get("period") or "").strip().lower()
        if period and rec_period:
            return rec_period == period.strip().lower()
        if eff_from and eff_to:
            r_from = str(brok.get("from") or "")
            r_to = str(brok.get("to") or "")
            if r_from and r_to:
                try:
                    d_req = (date.fromisoformat(eff_to) - date.fromisoformat(eff_from)).days
                    d_rec = (date.fromisoformat(r_to) - date.fromisoformat(r_from)).days
                    return abs(d_req - d_rec) <= 4
                except ValueError:
                    pass
        return True

    def get_broksum(
        self,
        *,
        ticker: str,
        period: str | None = None,
        date_str: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        investor: str | None = "all",
        flow: str | None = "all",
        board: str | None = "all",
        source: str | None = "auto",
        include_bandar: bool = True,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        v_ticker = validate_idx_ticker(ticker)
        v_period = (
            validate_choice(period, ALLOWED_PERIODS, field="period", default="1d")
            if period
            else None
        )
        v_date = validate_iso_date(date_str, field="date")
        v_from, v_to = validate_date_range(from_date, to_date)
        v_investor = validate_choice(investor, ALLOWED_INVESTORS, field="investor", default="all")
        v_flow = self._normalize_flow(flow)
        v_board = validate_choice(board, ALLOWED_BOARDS, field="board", default="all")
        v_source = validate_choice(source, ALLOWED_SOURCES, field="source", default="auto")

        # Compute effective date range for period presets (1D / 1W / 1M / 3M) so `idx broker`
        # actually fetches the requested multi-day window instead of defaulting to 1D!
        eff_from, eff_to = (
            (None, None)
            if v_date
            else self._resolve_period_dates(v_period, v_from, v_to)
        )

        params = {
            "mode": "ticker",
            "ticker": v_ticker,
            "period": v_period if not (v_from or v_to or v_date) else None,
            "date": v_date,
            "from": eff_from,
            "to": eff_to,
            "investor": v_investor,
            "board": v_board,
            "source": v_source,
            "include_bandar": bool(include_bandar),
        }

        def _fetch() -> dict[str, Any]:
            def _run_broker_cli(f_iso: str | None, t_iso: str | None) -> dict[str, Any]:
                cli_args = [
                    "broker",
                    v_ticker,
                    "--investor",
                    v_investor,
                    "--board",
                    v_board,
                    "--source",
                    v_source,
                ]
                if v_date:
                    cli_args.extend(["--date", v_date])
                else:
                    if f_iso:
                        cli_args.extend(["--from", f_iso])
                    if t_iso:
                        cli_args.extend(["--to", t_iso])
                return self.run_cli_json(cli_args, provider_hint=prov_hint)

            prov_hint = "ipot" if v_source != "stockbit" else "stockbit"
            used_from, used_to = eff_from, eff_to
            env = _run_broker_cli(used_from, used_to)

            # For 1D preset: if the latest open date has no trades yet (e.g. before open or unannounced holiday),
            # step back up to 4 open IDX trading days to find the last session with broksum activity.
            if v_period == "1d" and not (v_date or v_from or v_to) and used_to:
                raw_data = env.get("data")
                item0 = raw_data[0] if isinstance(raw_data, list) and raw_data else (raw_data if isinstance(raw_data, dict) else {})
                if not (item0.get("buyers") or item0.get("sellers")):
                    holidays = self._load_idx_holidays()
                    cursor = date.fromisoformat(used_to)
                    for _ in range(4):
                        cursor = self._latest_idx_trading_day(cursor - timedelta(days=1), holidays)
                        cand = _run_broker_cli(cursor.isoformat(), cursor.isoformat())
                        cd = cand.get("data")
                        ci = cd[0] if isinstance(cd, list) and cd else (cd if isinstance(cd, dict) else {})
                        if ci.get("buyers") or ci.get("sellers"):
                            env = cand
                            used_from = used_to = cursor.isoformat()
                            break

            bandar_env: dict[str, Any] | None = None
            if include_bandar:
                try:
                    b_args = [
                        "bandar",
                        "detect",
                        v_ticker,
                        "--top",
                        "5",
                        "--investor",
                        v_investor,
                        "--board",
                        v_board,
                        "--source",
                        v_source,
                    ]
                    if v_date:
                        b_args.extend(["--date", v_date])
                    elif v_from or v_to:
                        if v_from:
                            b_args.extend(["--from", v_from])
                        if v_to:
                            b_args.extend(["--to", v_to])
                    elif v_period == "1d" and used_from and used_to:
                        b_args.extend(["--from", used_from, "--to", used_to])
                    else:
                        b_args.extend(["--period", v_period or "1d"])
                    bandar_env = self.run_cli_json(b_args, provider_hint=prov_hint, allow_retry=False)
                except IdxUpstreamError:
                    bandar_env = None

            rec = normalize_broksum_envelope(v_ticker, env, bandar_env=bandar_env)
            if isinstance(rec.get("broksum"), dict):
                rec["broksum"]["period"] = v_period or ("custom" if (v_from or v_to or v_date) else "1d")
                rec["broksum"]["investor"] = v_investor
                if used_from and not rec["broksum"].get("from"):
                    rec["broksum"]["from"] = used_from
                if used_to and not rec["broksum"].get("to"):
                    rec["broksum"]["to"] = used_to
            return rec

        res = self._fetch_with_cache_and_fallback(
            endpoint="broksum",
            ticker=v_ticker,
            params=params,
            fetcher=_fetch,
            force_refresh=force_refresh,
        )
        if v_flow != "all" and isinstance(res.get("broksum"), dict):
            want = "AKUMULASI" if v_flow == "accumulation" else "DISTRIBUSI"
            out = copy.deepcopy(res)
            b_net = out["broksum"].get("brokers_net") or []
            out["broksum"]["brokers_net"] = [r for r in b_net if r.get("status") == want]
            out["broksum"]["flow"] = v_flow
            return out
        return res

    def get_broker_stocks(
        self,
        *,
        broker_code: str,
        period: str | None = "1w",
        from_date: str | None = None,
        to_date: str | None = None,
        investor: str | None = "all",
        flow: str | None = "all",
        limit: int | str | None = 25,
        scan: int | str | None = 25,
        source: str | None = "auto",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Mode Broker Drill-down (Broker -> Saham): uses period-matched cached snapshot aggregation + capped scan (default 25)."""
        v_code = validate_broker_code(broker_code)
        v_period = validate_choice(period, ALLOWED_PERIODS, field="period", default="1w")
        v_from, v_to = validate_date_range(from_date, to_date)
        v_investor = validate_choice(investor, ALLOWED_INVESTORS, field="investor", default="all")
        v_flow = self._normalize_flow(flow)
        v_limit = validate_limit(limit, default=25, min_val=1, max_val=100)
        v_scan = validate_limit(scan, default=25, min_val=10, max_val=60)
        v_source = validate_choice(source, ALLOWED_SOURCES, field="source", default="auto")
        eff_from, eff_to = self._resolve_period_dates(v_period, v_from, v_to)
        scope_period = None if (v_from or v_to) else v_period

        params = {
            "mode": "broker",
            "broker": v_code,
            "period": scope_period,
            "from": eff_from,
            "to": eff_to,
            "investor": v_investor,
            "flow": v_flow,
            "limit": v_limit,
            "scan": v_scan,
            "source": v_source,
        }

        def _aggregate_from_cached_tickers(*, stale_flag: bool = False, note: str | None = None) -> dict[str, Any] | None:
            entries = self.store.list_by_endpoint("broksum", ticker_only=True, limit=120)
            recs = [
                e.payload
                for e in entries
                if self._record_matches_broksum_scope(
                    e.payload,
                    period=scope_period,
                    eff_from=eff_from,
                    eff_to=eff_to,
                    investor=v_investor,
                )
            ]
            if not recs and stale_flag:
                recs = [
                    e.payload
                    for e in entries
                    if isinstance(e.payload, dict) and e.payload.get("mode") not in ("broker", "brokers")
                ]
            if not recs:
                return None
            warns = [note] if note else []
            return extract_broker_stocks_from_records(
                v_code,
                recs,
                period=v_period,
                investor=v_investor,
                flow=v_flow,
                limit=v_limit,
                stale=stale_flag,
                warnings=warns,
            )

        # Fast path: aggregate immediately if >= 8 fresh matching broksum snapshots exist locally
        if not force_refresh and not v_from and not v_to:
            cached_entries = self.store.list_by_endpoint("broksum", ticker_only=True, limit=120)
            fresh_recs = [
                e.payload
                for e in cached_entries
                if e.is_fresh()
                and self._record_matches_broksum_scope(
                    e.payload,
                    period=scope_period,
                    eff_from=eff_from,
                    eff_to=eff_to,
                    investor=v_investor,
                )
            ]
            if len(fresh_recs) >= 8:
                return extract_broker_stocks_from_records(
                    v_code,
                    fresh_recs,
                    period=v_period,
                    investor=v_investor,
                    flow=v_flow,
                    limit=v_limit,
                    stale=False,
                    warnings=[
                        f"Diagregasi instan dari {len(fresh_recs)} snapshot broksum ter-cache ({v_period.upper()}, {v_investor})."
                    ],
                )

        def _fetch() -> dict[str, Any]:
            args = [
                "bandar",
                "broker",
                v_code,
                "--limit",
                str(v_limit),
                "--scan",
                str(v_scan),
                "--source",
                v_source,
            ]
            if v_from or v_to:
                if v_from:
                    args.extend(["--from", v_from])
                if v_to:
                    args.extend(["--to", v_to])
            else:
                args.extend(["--period", v_period])
            prov_hint = "ipot" if v_source != "stockbit" else "stockbit"
            try:
                env = self.run_cli_json(
                    args,
                    provider_hint=prov_hint,
                    timeout_override=max(35.0, self.timeout_secs),
                )
                out = normalize_broker_stocks_envelope(v_code, env)
                if isinstance(out.get("broker"), dict):
                    out["broker"]["investor"] = v_investor
                    out["broker"]["flow"] = v_flow
                if v_flow != "all":
                    want = "AKUMULASI" if v_flow == "accumulation" else "DISTRIBUSI"
                    out["stocks"] = [s for s in (out.get("stocks") or []) if s.get("status") == want]
                return out
            except IdxUpstreamError as exc:
                fb = _aggregate_from_cached_tickers(
                    stale_flag=True,
                    note=f"Fallback ke agregasi snapshot lokal karena scan upstream gagal: {exc}",
                )
                if fb is not None:
                    return fb
                raise

        return self._fetch_with_cache_and_fallback(
            endpoint="broksum",
            ticker=None,
            params=params,
            fetcher=_fetch,
            force_refresh=force_refresh,
        )

    def get_brokers_leaderboard(
        self,
        *,
        period: str | None = "1w",
        from_date: str | None = None,
        to_date: str | None = None,
        investor: str | None = "all",
        flow: str | None = "all",
        limit: int | str | None = 50,
        source: str | None = "auto",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Mode Broker Leaderboard (Semua Broker Aktif): aggregates period/investor-matched broksum snapshots + compact 12-ticker warmup."""
        v_period = validate_choice(period, ALLOWED_PERIODS, field="period", default="1w")
        v_from, v_to = validate_date_range(from_date, to_date)
        v_investor = validate_choice(investor, ALLOWED_INVESTORS, field="investor", default="all")
        v_flow = self._normalize_flow(flow)
        v_limit = validate_limit(limit, default=50, min_val=1, max_val=100)
        v_source = validate_choice(source, ALLOWED_SOURCES, field="source", default="auto")
        eff_from, eff_to = self._resolve_period_dates(v_period, v_from, v_to)
        scope_period = None if (v_from or v_to) else v_period

        params = {
            "mode": "brokers",
            "period": scope_period,
            "from": eff_from,
            "to": eff_to,
            "investor": v_investor,
            "flow": v_flow,
            "limit": v_limit,
            "source": v_source,
        }

        warmup_basket = [
            "BBCA", "BBRI", "BMRI", "BBNI", "TLKM", "ASII",
            "AMMN", "DSSA", "ADRO", "ANTM", "KETR", "BREN",
        ]

        def _fetch() -> dict[str, Any]:
            entries = self.store.list_by_endpoint("broksum", ticker_only=True, limit=120)
            recs = [
                e.payload
                for e in entries
                if self._record_matches_broksum_scope(
                    e.payload,
                    period=scope_period,
                    eff_from=eff_from,
                    eff_to=eff_to,
                    investor=v_investor,
                )
            ]
            have_tickers = {str(r.get("ticker") or "").upper() for r in recs if r.get("ticker")}
            warnings: list[str] = []

            # Warm up a compact 12-ticker batch if fewer than 6 matching cached snapshots exist (or force_refresh/custom date)
            if force_refresh or len(have_tickers) < 6 or v_from or v_to:
                fetched_now: list[dict[str, Any]] = []
                consecutive_5xx = 0
                for sym in warmup_basket:
                    if not force_refresh and not v_from and not v_to and sym in have_tickers:
                        continue
                    try:
                        rec = self.get_broksum(
                            ticker=sym,
                            period=None if (v_from or v_to) else v_period,
                            from_date=v_from,
                            to_date=v_to,
                            investor=v_investor,
                            source=v_source,
                            include_bandar=False,
                            force_refresh=force_refresh,
                        )
                        fetched_now.append(rec)
                        consecutive_5xx = 0
                    except IdxUpstreamError as exc:
                        warnings.append(f"{sym}: {exc}")
                        if exc.http_status in (502, 503, 504):
                            consecutive_5xx += 1
                            if consecutive_5xx >= 2:
                                break
                if fetched_now:
                    recs = fetched_now + recs

            used_stale_fallback = False
            if not recs and entries:
                recs = [
                    e.payload
                    for e in entries
                    if isinstance(e.payload, dict) and e.payload.get("mode") not in ("broker", "brokers")
                ]
                if recs:
                    used_stale_fallback = True

            if not recs:
                raise IdxUpstreamError(
                    "; ".join(warnings[:2]) or "Belum ada snapshot broksum untuk menyusun leaderboard broker.",
                    provider="ipot" if v_source != "stockbit" else "stockbit",
                    code="provider",
                )

            return aggregate_brokers_leaderboard_from_records(
                recs,
                period=v_period,
                investor=v_investor,
                flow=v_flow,
                limit=v_limit,
                stale=bool(used_stale_fallback or (warnings and len(have_tickers) > 0)),
                warnings=warnings[:3],
            )

        return self._fetch_with_cache_and_fallback(
            endpoint="broksum",
            ticker=None,
            params=params,
            fetcher=_fetch,
            force_refresh=force_refresh,
        )

    def get_history(
        self,
        *,
        ticker: str,
        tf: str | None = "1d",
        provider: str | None = "auto",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """IDX OHLCV history candles (`idx stocks history <TICKER>`)."""
        v_ticker = validate_idx_ticker(ticker)
        v_tf = validate_history_tf(tf)
        v_provider = validate_choice(provider, ALLOWED_PROVIDERS, field="provider", default="auto")
        tf_cli = {
            "5m": ("5d", "5m"),
            "15m": ("1mo", "15m"),
            "1h": ("3mo", "1h"),
            "1d": ("1y", "1d"),
            "1w": ("2y", "1wk"),
        }[v_tf]

        params = {
            "ticker": v_ticker,
            "tf": v_tf,
            "provider": v_provider,
        }

        def _fetch() -> dict[str, Any]:
            args = [
                "--provider",
                v_provider,
                "stocks",
                "history",
                v_ticker,
                "--period",
                tf_cli[0],
                "--interval",
                tf_cli[1],
            ]
            env = self.run_cli_json(args, provider_hint="yahoo")
            return normalize_history_envelope(v_ticker, v_tf, env)

        return self._fetch_with_cache_and_fallback(
            endpoint="broksum" if v_tf in ("5m", "15m", "1h") else "screener",
            ticker=v_ticker,
            params={"kind": "history", **params},
            fetcher=_fetch,
            force_refresh=force_refresh,
        )

    def get_bandar(
        self,
        *,
        ticker: str | None = None,
        period: str | None = "1w",
        date_str: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        top: int | str | None = 5,
        investor: str | None = "all",
        board: str | None = "all",
        source: str | None = "auto",
        preset: str | None = None,
        filter_expr: str | None = None,
        sort: str | None = None,
        limit: int | str | None = 25,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        v_period = validate_choice(period, ALLOWED_PERIODS, field="period", default="1w")
        v_top = validate_top(top, default=5)
        v_source = validate_choice(source, ALLOWED_SOURCES, field="source", default="auto")

        if ticker:
            v_ticker = validate_idx_ticker(ticker)
            v_date = validate_iso_date(date_str, field="date")
            v_from, v_to = validate_date_range(from_date, to_date)
            v_investor = validate_choice(investor, ALLOWED_INVESTORS, field="investor", default="all")
            v_board = validate_choice(board, ALLOWED_BOARDS, field="board", default="all")

            params = {
                "mode": "detect",
                "ticker": v_ticker,
                "period": v_period,
                "date": v_date,
                "from": v_from,
                "to": v_to,
                "top": v_top,
                "investor": v_investor,
                "board": v_board,
                "source": v_source,
            }

            def _fetch_detect() -> dict[str, Any]:
                args = [
                    "bandar",
                    "detect",
                    v_ticker,
                    "--top",
                    str(v_top),
                    "--investor",
                    v_investor,
                    "--board",
                    v_board,
                    "--source",
                    v_source,
                ]
                if v_date:
                    args.extend(["--date", v_date])
                elif v_from or v_to:
                    if v_from:
                        args.extend(["--from", v_from])
                    if v_to:
                        args.extend(["--to", v_to])
                else:
                    args.extend(["--period", v_period])
                env = self.run_cli_json(args, provider_hint="ipot" if v_source != "stockbit" else "stockbit")
                return normalize_bandar_envelope(v_ticker, env)

            return self._fetch_with_cache_and_fallback(
                endpoint="bandar",
                ticker=v_ticker,
                params=params,
                fetcher=_fetch_detect,
                force_refresh=force_refresh,
            )

        # Market-wide bandarmology screen mode
        v_preset = (
            validate_choice(preset, ALLOWED_BANDAR_PRESETS, field="preset", default="")
            if preset
            else None
        )
        v_filter = validate_filter_dsl(filter_expr)
        v_sort = (
            validate_choice(sort, ALLOWED_BANDAR_SORTS, field="sort", default="")
            if sort
            else None
        )
        v_limit = validate_limit(limit, default=25, min_val=1, max_val=100)
        params = {
            "mode": "screen",
            "period": v_period,
            "top": v_top,
            "preset": v_preset,
            "filter": v_filter,
            "sort": v_sort,
            "limit": v_limit,
            "source": v_source,
        }

        def _fetch_screen() -> dict[str, Any]:
            args = [
                "bandar",
                "screen",
                "--period",
                v_period,
                "--top",
                str(v_top),
                "--limit",
                str(v_limit),
                "--source",
                v_source,
            ]
            if v_preset:
                args.extend(["--preset", v_preset])
            if v_filter:
                args.extend(["--filter", v_filter])
            if v_sort:
                args.extend(["--sort", v_sort])
            env = self.run_cli_json(
                args,
                provider_hint="ipot" if v_source != "stockbit" else "stockbit",
                timeout_override=max(45.0, self.timeout_secs),
            )
            return normalize_bandar_screen_envelope(env)

        return self._fetch_with_cache_and_fallback(
            endpoint="bandar",
            ticker=None,
            params=params,
            fetcher=_fetch_screen,
            force_refresh=force_refresh,
        )

    def get_fundamentals(
        self,
        *,
        ticker: str,
        include_technical: bool = True,
        include_actions: bool = True,
        include_news: bool = True,
        provider: str | None = "auto",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        v_ticker = validate_idx_ticker(ticker)
        v_provider = validate_choice(provider, ALLOWED_PROVIDERS, field="provider", default="auto")
        params = {
            "ticker": v_ticker,
            "technical": bool(include_technical),
            "actions": bool(include_actions),
            "news": bool(include_news),
            "provider": v_provider,
        }

        def _fetch() -> dict[str, Any]:
            fund_env = self.run_cli_json(
                ["--provider", v_provider, "stocks", "fundamental", v_ticker],
                provider_hint="yahoo",
            )
            tech_env: dict[str, Any] | None = None
            actions_env: dict[str, Any] | None = None
            news_env: dict[str, Any] | None = None
            extra_warnings: list[str] = []

            if include_technical:
                try:
                    tech_env = self.run_cli_json(["stocks", "technical", v_ticker], provider_hint="yahoo")
                except IdxUpstreamError as exc:
                    extra_warnings.append(f"technical unavailable: {exc}")

            if include_actions:
                try:
                    actions_env = self.run_cli_json(["stocks", "actions", v_ticker], provider_hint="ipot")
                except IdxUpstreamError as exc:
                    extra_warnings.append(f"corporate_actions unavailable: {exc}")

            if include_news:
                try:
                    news_env = self.run_cli_json(["stocks", "news", v_ticker, "--limit", "10"], provider_hint="news")
                except IdxUpstreamError as exc:
                    extra_warnings.append(f"news unavailable: {exc}")

            rec = normalize_fundamentals_bundle(
                v_ticker,
                fundamentals_env=fund_env,
                technical_env=tech_env,
                actions_env=actions_env,
                news_env=news_env,
            )
            if extra_warnings:
                rec["warnings"] = list(rec.get("warnings") or []) + extra_warnings
            return rec

        return self._fetch_with_cache_and_fallback(
            endpoint="fundamentals",
            ticker=v_ticker,
            params=params,
            fetcher=_fetch,
            force_refresh=force_refresh,
        )

    def get_ownership(
        self,
        *,
        ticker: str,
        as_of: str | None = None,
        include_composition: bool = True,
        include_institutions: bool = True,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        v_ticker = validate_idx_ticker(ticker)
        v_as_of = validate_iso_date(as_of, field="as_of")
        params = {
            "ticker": v_ticker,
            "as_of": v_as_of,
            "composition": bool(include_composition),
            "institutions": bool(include_institutions),
        }

        def _fetch() -> dict[str, Any]:
            holders_env: dict[str, Any] | None = None
            comp_env: dict[str, Any] | None = None
            inst_env: dict[str, Any] | None = None
            extra_warnings: list[str] = []

            try:
                args = ["ownership", "ticker", v_ticker]
                if v_as_of:
                    args.extend(["--as-of", v_as_of])
                holders_env = self.run_cli_json(args, provider_hint="ksei")
            except IdxUpstreamError as exc:
                extra_warnings.append(f"ksei_holders unavailable: {exc}")

            if include_composition:
                try:
                    args = ["ownership", "composition", v_ticker]
                    if v_as_of:
                        args.extend(["--as-of", v_as_of])
                    comp_env = self.run_cli_json(args, provider_hint="ksei")
                except IdxUpstreamError as exc:
                    extra_warnings.append(f"ksei_composition unavailable: {exc}")

            if include_institutions:
                try:
                    inst_env = self.run_cli_json(["ownership", "institutions", v_ticker], provider_hint="msn")
                except IdxUpstreamError as exc:
                    extra_warnings.append(f"institutions unavailable: {exc}")

            if holders_env is None and comp_env is None and inst_env is None:
                raise IdxUpstreamError(
                    "; ".join(extra_warnings) or f"Ownership data unavailable for {v_ticker}",
                    provider="ksei",
                    code="provider",
                )

            rec = normalize_ownership_bundle(
                v_ticker,
                holders_env=holders_env,
                composition_env=comp_env,
                institutions_env=inst_env,
            )
            if extra_warnings:
                rec["warnings"] = list(rec.get("warnings") or []) + extra_warnings
            return rec

        return self._fetch_with_cache_and_fallback(
            endpoint="ownership",
            ticker=v_ticker,
            params=params,
            fetcher=_fetch,
            force_refresh=force_refresh,
        )

    def get_compare(
        self,
        *,
        tickers: str | list[str],
        include_broksum: bool = True,
        include_actions: bool = True,
        include_news: bool = True,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        v_tickers = validate_idx_tickers(tickers, max_count=10)
        if len(v_tickers) < 2:
            from engine.idx_sidecar.validation import IdxValidationError

            raise IdxValidationError("Minimal 2 kode emiten IDX untuk perbandingan.")

        params = {
            "tickers": ",".join(v_tickers),
            "broksum": bool(include_broksum),
            "actions": bool(include_actions),
            "news": bool(include_news),
        }

        def _fetch() -> dict[str, Any]:
            items: list[dict[str, Any]] = []
            warnings: list[str] = []
            for sym in v_tickers:
                try:
                    rec = self.get_fundamentals(
                        ticker=sym,
                        include_technical=True,
                        include_actions=include_actions,
                        include_news=include_news,
                        force_refresh=force_refresh,
                    )
                except IdxUpstreamError as exc:
                    warnings.append(f"{sym} fundamentals unavailable: {exc}")
                    rec = {
                        "ticker": sym,
                        "as_of": datetime.now(timezone.utc).isoformat(),
                        "quote": None,
                        "technical": None,
                        "broksum": None,
                        "accumulation_score": None,
                        "fundamentals": None,
                        "corporate_actions": None,
                        "ownership": None,
                        "news": None,
                        "source_provider": "unavailable",
                        "warnings": [str(exc)],
                    }

                if include_broksum:
                    try:
                        brok = self.get_broksum(
                            ticker=sym,
                            period="1w",
                            include_bandar=True,
                            force_refresh=force_refresh,
                        )
                        rec["broksum"] = brok.get("broksum")
                        rec["accumulation_score"] = brok.get("accumulation_score")
                        if not rec.get("quote") and brok.get("quote"):
                            rec["quote"] = brok.get("quote")
                    except IdxUpstreamError as exc:
                        warnings.append(f"{sym} broksum unavailable: {exc}")

                try:
                    own = self.get_ownership(
                        ticker=sym,
                        include_composition=False,
                        include_institutions=False,
                        force_refresh=False,
                    )
                    rec["ownership"] = own.get("ownership")
                except IdxUpstreamError:
                    pass

                rec["ticker"] = sym
                items.append(rec)

            return {
                "endpoint": "compare",
                "as_of": datetime.now(timezone.utc).isoformat(),
                "source_provider": "idx-sidecar",
                "cached": False,
                "stale": False,
                "warnings": warnings,
                "meta": {
                    "tickers": v_tickers,
                    "loaded": sum(1 for it in items if it.get("quote") or it.get("broksum")),
                    "total": len(v_tickers),
                },
                "items": items,
            }

        return self._fetch_with_cache_and_fallback(
            endpoint="compare",
            ticker=None,
            params=params,
            fetcher=_fetch,
            force_refresh=force_refresh,
        )

    def check_stockbit_session(self) -> dict[str, Any]:
        """Runs `idx -o json stockbit status` (offline local JWT expiry check) & updates alert state."""
        try:
            payload = self.run_cli_json(["stockbit", "status"], provider_hint="stockbit", allow_retry=False)
            return self.metrics.update_stockbit_session_status(payload)
        except Exception as exc:
            return self.metrics.update_stockbit_session_status(
                {"logged_in": False, "renewable": False, "expired": False, "reason": str(exc)}
            )

    def health(self) -> dict[str, Any]:
        version_info: dict[str, Any] | None = None
        cache_info: dict[str, Any] | None = None
        try:
            version_info = self.run_cli_json(["version"], provider_hint="idx", allow_retry=False)
        except Exception as exc:
            version_info = {"error": str(exc)}
        try:
            cache_info = self.run_cli_json(["cache", "stats"], provider_hint="idx", allow_retry=False)
        except Exception as exc:
            cache_info = {"error": str(exc)}
        session = self.check_stockbit_session()
        return {
            "status": "ok" if version_info and "error" not in version_info else "degraded",
            "binary": self.binary_path,
            "idx_cli": version_info,
            "idx_cli_cache": cache_info,
            "idx_session_status": get_idx_session_status(),
            "snapshot_store": self.store.stats(),
            "stockbit_session": session,
            "metrics": self.metrics.snapshot(),
        }
