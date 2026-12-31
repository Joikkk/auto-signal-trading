"""
Internal HTTP Server for `idx-sidecar` (Docker internal network ONLY — no public ports).

Endpoints:
  - GET /health
  - GET /internal/idx/screener
  - GET /internal/idx/bandar
  - GET /internal/idx/fundamentals
  - GET /internal/idx/broksum
  - GET /internal/idx/ownership

Protected by optional shared secret `IDX_SIDECAR_INTERNAL_TOKEN` via `X-Internal-Token`
or `Authorization: Bearer <token>`.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import signal
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from engine.idx_sidecar.adapter import IdxSidecarAdapter, IdxUpstreamError
from engine.idx_sidecar.scheduler import IdxSidecarScheduler
from engine.idx_sidecar.validation import IdxValidationError

logger = logging.getLogger("idx_sidecar.server")


def _parse_bool(val: str | None, default: bool = False) -> bool:
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _first(qs: dict[str, list[str]], key: str) -> str | None:
    vals = qs.get(key)
    return vals[0] if vals else None


def create_sidecar_server(
    *,
    host: str = "0.0.0.0",
    port: int = 8787,
    adapter: IdxSidecarAdapter | None = None,
    internal_token: str | None = None,
) -> ThreadingHTTPServer:
    svc = adapter or IdxSidecarAdapter()
    expected_token = (
        internal_token
        if internal_token is not None
        else os.getenv("IDX_SIDECAR_INTERNAL_TOKEN", "").strip()
    )

    class Handler(BaseHTTPRequestHandler):
        server_version = "AutoSignalIdxSidecar/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            logger.info("%s - %s", self.address_string(), fmt % args)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _check_auth(self) -> bool:
            if not expected_token:
                return True
            hdr = self.headers.get("X-Internal-Token", "").strip()
            if not hdr:
                auth = self.headers.get("Authorization", "").strip()
                if auth.lower().startswith("bearer "):
                    hdr = auth[7:].strip()
            return bool(hdr) and hmac.compare_digest(hdr, expected_token)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            qs = parse_qs(parsed.query, keep_blank_values=False)

            if path == "/health":
                self._send_json(HTTPStatus.OK, svc.health())
                return

            if not self._check_auth():
                self._send_json(
                    HTTPStatus.UNAUTHORIZED,
                    {"error": "unauthorized", "message": "Token internal IDX sidecar tidak valid."},
                )
                return

            try:
                force = _parse_bool(_first(qs, "refresh"), default=False)
                if path == "/internal/idx/screener":
                    data = svc.get_screener(
                        preset=_first(qs, "preset"),
                        filter_expr=_first(qs, "filter"),
                        sort=_first(qs, "sort"),
                        desc=not _parse_bool(_first(qs, "asc"), default=False),
                        limit=_first(qs, "limit"),
                        include_fundamentals=_parse_bool(_first(qs, "fundamentals"), default=False),
                        include_returns=_parse_bool(_first(qs, "returns"), default=False),
                        provider=_first(qs, "provider"),
                        force_refresh=force,
                    )
                elif path == "/internal/idx/bandar":
                    data = svc.get_bandar(
                        ticker=_first(qs, "ticker"),
                        period=_first(qs, "period") or "1w",
                        date_str=_first(qs, "date"),
                        from_date=_first(qs, "from"),
                        to_date=_first(qs, "to"),
                        top=_first(qs, "top") or "5",
                        investor=_first(qs, "investor") or "all",
                        board=_first(qs, "board") or "all",
                        source=_first(qs, "source") or "auto",
                        preset=_first(qs, "preset"),
                        filter_expr=_first(qs, "filter"),
                        sort=_first(qs, "sort"),
                        limit=_first(qs, "limit") or "25",
                        force_refresh=force,
                    )
                elif path == "/internal/idx/fundamentals":
                    ticker = _first(qs, "ticker") or ""
                    data = svc.get_fundamentals(
                        ticker=ticker,
                        include_technical=_parse_bool(_first(qs, "technical"), default=True),
                        include_actions=_parse_bool(_first(qs, "actions"), default=True),
                        include_news=_parse_bool(_first(qs, "news"), default=True),
                        provider=_first(qs, "provider") or "auto",
                        force_refresh=force,
                    )
                elif path == "/internal/idx/broksum":
                    mode = (_first(qs, "mode") or "ticker").strip().lower()
                    investor_arg = _first(qs, "investor") or _first(qs, "investor_type") or "all"
                    flow_arg = _first(qs, "flow") or _first(qs, "flow_type") or "all"
                    if mode == "brokers":
                        data = svc.get_brokers_leaderboard(
                            period=_first(qs, "period") or "1w",
                            from_date=_first(qs, "from"),
                            to_date=_first(qs, "to"),
                            investor=investor_arg,
                            flow=flow_arg,
                            limit=_first(qs, "limit") or "50",
                            source=_first(qs, "source") or "auto",
                            force_refresh=force,
                        )
                    elif mode == "broker":
                        data = svc.get_broker_stocks(
                            broker_code=_first(qs, "broker") or "",
                            period=_first(qs, "period") or "1w",
                            from_date=_first(qs, "from"),
                            to_date=_first(qs, "to"),
                            investor=investor_arg,
                            flow=flow_arg,
                            limit=_first(qs, "limit") or "25",
                            scan=_first(qs, "scan") or "25",
                            source=_first(qs, "source") or "auto",
                            force_refresh=force,
                        )
                    else:
                        ticker = _first(qs, "ticker") or ""
                        data = svc.get_broksum(
                            ticker=ticker,
                            period=_first(qs, "period"),
                            date_str=_first(qs, "date"),
                            from_date=_first(qs, "from"),
                            to_date=_first(qs, "to"),
                            investor=investor_arg,
                            flow=flow_arg,
                            board=_first(qs, "board") or "all",
                            source=_first(qs, "source") or "auto",
                            include_bandar=_parse_bool(_first(qs, "bandar"), default=True),
                            force_refresh=force,
                        )
                elif path == "/internal/idx/history":
                    data = svc.get_history(
                        ticker=_first(qs, "ticker") or _first(qs, "symbol") or "",
                        tf=_first(qs, "tf") or "1d",
                        provider=_first(qs, "provider") or "auto",
                        force_refresh=force,
                    )
                elif path == "/internal/idx/ownership":
                    ticker = _first(qs, "ticker") or ""
                    data = svc.get_ownership(
                        ticker=ticker,
                        as_of=_first(qs, "as_of"),
                        include_composition=_parse_bool(_first(qs, "composition"), default=True),
                        include_institutions=_parse_bool(_first(qs, "institutions"), default=True),
                        force_refresh=force,
                    )
                elif path == "/internal/idx/compare":
                    data = svc.get_compare(
                        tickers=_first(qs, "tickers") or _first(qs, "symbols") or "",
                        include_broksum=_parse_bool(_first(qs, "broksum"), default=True),
                        include_actions=_parse_bool(_first(qs, "actions"), default=True),
                        include_news=_parse_bool(_first(qs, "news"), default=True),
                        force_refresh=force,
                    )
                else:
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {"error": "not_found", "message": f"Endpoint tidak dikenal: {path}"},
                    )
                    return

                self._send_json(HTTPStatus.OK, data)
            except IdxValidationError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "validation_error", "message": str(exc)},
                )
            except IdxUpstreamError as exc:
                status = (
                    HTTPStatus.NOT_FOUND
                    if exc.code == "not_found"
                    else HTTPStatus.TOO_MANY_REQUESTS
                    if exc.http_status == 429
                    else HTTPStatus.BAD_GATEWAY
                )
                self._send_json(
                    status,
                    {
                        "error": exc.code,
                        "provider": exc.provider,
                        "http_status": exc.http_status,
                        "message": str(exc),
                    },
                )
            except Exception as exc:
                logger.exception("Unhandled error in idx-sidecar: %s", exc)
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"error": "internal_error", "message": "Terjadi kesalahan internal pada IDX sidecar."},
                )

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    logging.basicConfig(
        level=getattr(logging, os.getenv("ENGINE_LOG_LEVEL", "INFO").upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    host = os.getenv("IDX_SIDECAR_HOST", "0.0.0.0")
    port = int(os.getenv("IDX_SIDECAR_PORT", "8787"))
    adapter = IdxSidecarAdapter()
    scheduler: IdxSidecarScheduler | None = None
    relay: Any | None = None

    if _parse_bool(os.getenv("IDX_SIDECAR_SCHEDULER_ENABLED", "true"), default=True):
        scheduler = IdxSidecarScheduler(adapter)
        scheduler.start()

    if _parse_bool(os.getenv("IDX_SIDECAR_RELAY_ENABLED", "true"), default=True):
        from engine.idx_sidecar.relay import IdxSidecarRelayWorker

        relay = IdxSidecarRelayWorker(adapter)
        relay.start()

    server = create_sidecar_server(host=host, port=port, adapter=adapter)

    def _shutdown(signum: int, _frame: Any) -> None:
        logger.info("Shutting down idx-sidecar (signal=%s)...", signum)
        if relay:
            relay.stop()
        if scheduler:
            scheduler.stop()
        server.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    logger.info("IDX sidecar listening on http://%s:%d (internal network only)", host, port)
    server.serve_forever()


if __name__ == "__main__":
    main()
