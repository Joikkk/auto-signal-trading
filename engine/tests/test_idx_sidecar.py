"""
Unit & Integration tests for the isolated IDX Sidecar Engine (`fzn0x/idx`).
Uses recorded fixtures in `engine/tests/fixtures/idx_sidecar/` (zero external network calls).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from engine.idx_sidecar.adapter import CliResult, IdxSidecarAdapter, IdxUpstreamError
from engine.idx_sidecar.metrics import SidecarMetricsRegistry
from engine.idx_sidecar.scheduler import IdxSidecarScheduler
from engine.idx_sidecar.server import create_sidecar_server
from engine.idx_sidecar.store import (
    IdxSnapshotStore,
    get_idx_session_status,
    get_ttl_for_endpoint,
)
from engine.idx_sidecar.validation import (
    IdxValidationError,
    validate_date_range,
    validate_filter_dsl,
    validate_idx_ticker,
    validate_limit,
)

FIXTURES_PATH = Path(__file__).parent / "fixtures" / "idx_sidecar" / "idx_envelopes.json"
WIB = ZoneInfo("Asia/Jakarta")


def _load_fixtures() -> dict[str, Any]:
    return json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))


def _make_fixture_runner(
    fixtures: dict[str, Any],
    *,
    fail_with: CliResult | None = None,
    delay_secs: float = 0.0,
    call_counter: list[list[str]] | None = None,
):
    def _runner(args: list[str], _env: dict[str, str], _timeout: float) -> CliResult:
        if call_counter is not None:
            call_counter.append(list(args))
        if delay_secs > 0:
            time.sleep(delay_secs)
        if fail_with is not None:
            return fail_with

        joined = " ".join(args)
        if "version" in args:
            return CliResult(0, json.dumps({"version": "0.8.6", "providers": ["yahoo", "msn"]}), "", 4.0)
        if "cache" in args and "stats" in args:
            return CliResult(0, json.dumps({"dir": "/tmp/idx_cache", "files": 3, "bytes": 4096}), "", 2.0)
        if "stockbit" in args and "status" in args:
            return CliResult(
                0,
                json.dumps({
                    "logged_in": False,
                    "renewable": False,
                    "expired": True,
                    "reason": "refresh token expired",
                    "access": {"present": False, "expires_at": None, "expires_in_secs": None},
                    "refresh": {"present": True, "expires_at": 1700000000, "expires_in_secs": -120},
                }),
                "",
                3.0,
            )
        if "stocks screen" in joined:
            return CliResult(0, json.dumps(fixtures["screener"]), "", 45.0)
        if "bandar broker" in joined:
            return CliResult(0, json.dumps(fixtures["bandar_broker"]), "", 35.0)
        if "stocks history" in joined:
            return CliResult(0, json.dumps(fixtures["history"]), "", 18.0)
        if "broker" in args:
            broker_idx = args.index("broker")
            req_sym = args[broker_idx + 1] if broker_idx + 1 < len(args) else "BBCA"
            payload = json.loads(json.dumps(fixtures["broker"]))
            if req_sym.isalpha() and len(req_sym) == 4:
                d = payload.get("data")
                if isinstance(d, dict):
                    d["symbol"] = req_sym.upper()
                elif isinstance(d, list) and d and isinstance(d[0], dict):
                    d[0]["symbol"] = req_sym.upper()
            return CliResult(0, json.dumps(payload), "", 22.0)
        if "bandar detect" in joined:
            return CliResult(0, json.dumps(fixtures["bandar_detect"]), "", 28.0)
        if "bandar screen" in joined:
            return CliResult(0, json.dumps(fixtures["bandar_screen"]), "", 55.0)
        if "stocks fundamental" in joined:
            return CliResult(0, json.dumps(fixtures["fundamentals"]), "", 30.0)
        if "stocks technical" in joined:
            return CliResult(0, json.dumps(fixtures["technical"]), "", 18.0)
        if "stocks actions" in joined:
            return CliResult(0, json.dumps(fixtures["actions"]), "", 15.0)
        if "stocks news" in joined:
            return CliResult(0, json.dumps(fixtures["news"]), "", 12.0)
        if "ownership ticker" in joined:
            return CliResult(0, json.dumps(fixtures["ownership_holders"]), "", 8.0)
        if "ownership composition" in joined:
            return CliResult(0, json.dumps(fixtures["ownership_composition"]), "", 9.0)
        if "ownership institutions" in joined:
            return CliResult(0, json.dumps(fixtures["ownership_institutions"]), "", 14.0)
        if "ownership sync" in joined:
            return CliResult(0, json.dumps({"schema": "idx.ownership.snapshot-sync.v1", "provider": "github-mirror", "data": {"action": "up_to_date"}}), "", 10.0)
        return CliResult(2, "", json.dumps({"error": {"code": "usage", "message": f"unexpected args: {joined}"}}), 1.0)

    return _runner


def test_real_idx_binary_json_jsonl_csv_and_cache_if_installed() -> None:
    """Verifies installed `idx` binary handles -o json, -o jsonl, -o csv, and cache stats offline."""
    idx_bin = shutil.which("idx") or str(Path.home() / ".local" / "bin" / "idx")
    if not (os.path.isfile(idx_bin) and os.access(idx_bin, os.X_OK)):
        pytest.skip("idx binary not installed in this environment")

    v = subprocess.run([idx_bin, "-o", "json", "version"], capture_output=True, text=True, check=True)
    assert "version" in json.loads(v.stdout)

    cs = subprocess.run([idx_bin, "-o", "json", "cache", "stats"], capture_output=True, text=True, check=True)
    assert "dir" in json.loads(cs.stdout)

    jl = subprocess.run([idx_bin, "-o", "jsonl", "market", "holidays", "--year", "2026"], capture_output=True, text=True, check=True)
    lines = [l for l in jl.stdout.splitlines() if l.strip()]
    assert len(lines) >= 10
    assert "date" in json.loads(lines[0])

    csv_out = subprocess.run([idx_bin, "-o", "csv", "market", "holidays", "--year", "2026"], capture_output=True, text=True, check=True)
    assert csv_out.stdout.splitlines()[0].startswith("date,")


def test_strict_input_validation_and_injection_defense() -> None:
    assert validate_idx_ticker("bbca") == "BBCA"
    assert validate_idx_ticker("BBRI.JK") == "BBRI"

    for bad in ("", "BTCUSDT", "BBC", "BBCA1", "BBCA;ls", "../etc", "BBCA --offline"):
        with pytest.raises(IdxValidationError):
            validate_idx_ticker(bad)

    assert validate_date_range("2026-10-01", "2026-10-16") == ("2026-10-01", "2026-10-16")
    with pytest.raises(IdxValidationError):
        validate_date_range("2026-10-20", "2026-10-01")
    with pytest.raises(IdxValidationError):
        validate_date_range("2024-01-01", "2026-01-01")

    assert validate_limit("25") == 25
    with pytest.raises(IdxValidationError):
        validate_limit(500)

    assert validate_filter_dsl("pe<10,div>5,mcap>5T") == "pe<10,div>5,mcap>5T"
    with pytest.raises(IdxValidationError):
        validate_filter_dsl("pe<10;rm -rf /")
    with pytest.raises(IdxValidationError):
        validate_filter_dsl("--no-cache")


def test_normalizer_canonical_contract_for_all_five_endpoints(tmp_path: Path) -> None:
    fixtures = _load_fixtures()
    store = IdxSnapshotStore(tmp_path / "snap.sqlite", enable_supabase=False)
    adapter = IdxSidecarAdapter(store=store, runner=_make_fixture_runner(fixtures))

    canonical_keys = {
        "ticker",
        "as_of",
        "quote",
        "technical",
        "broksum",
        "accumulation_score",
        "fundamentals",
        "corporate_actions",
        "ownership",
        "news",
        "source_provider",
    }

    # 1) Broksum
    brok = adapter.get_broksum(ticker="BBCA")
    assert canonical_keys.issubset(brok.keys())
    assert brok["ticker"] == "BBCA"
    assert brok["broksum"]["foreign_net_value"] == 303900000000.0
    assert brok["source_provider"] == "ipot"
    assert brok["fundamentals"] is None  # never invents missing sections

    # 2) Bandar detect + screen
    bandar = adapter.get_bandar(ticker="BBCA", period="1w")
    assert canonical_keys.issubset(bandar.keys())
    assert bandar["accumulation_score"]["signal"] == "accumulation"
    assert bandar["accumulation_score"]["score"] >= 70
    assert bandar["broksum"]["total_lots"] == 1650000

    bscreen = adapter.get_bandar(preset="accumulation", limit=10)
    assert bscreen["mode"] == "screen"
    assert len(bscreen["items"]) == 1
    assert canonical_keys.issubset(bscreen["items"][0].keys())

    # 3) Fundamentals (+ technical, corporate_actions, news)
    fund = adapter.get_fundamentals(ticker="BBCA")
    assert canonical_keys.issubset(fund.keys())
    assert fund["fundamentals"]["valuation"]["pe_trailing"] == pytest.approx(12.87)
    assert fund["fundamentals"]["health"]["debt_to_equity"] is None  # preserves null!
    assert fund["technical"]["rsi14"] == pytest.approx(54.2)
    assert len(fund["corporate_actions"]["actions"]) == 1
    assert len(fund["news"]) == 1

    # 4) Ownership (KSEI holders + composition + MSN institutions)
    own = adapter.get_ownership(ticker="BBCA")
    assert canonical_keys.issubset(own.keys())
    assert own["ownership"]["ksei_holders"]["holders"][0]["controller_or_affiliate"] == "CONTROLLER"
    assert own["ownership"]["ksei_composition"]["foreign_pct"] == pytest.approx(67.2201)
    assert own["ownership"]["institutions"]["institutions_pct"] == pytest.approx(24.5)

    # 5) Screener
    scr = adapter.get_screener(preset="low-pe", limit=10)
    assert scr["endpoint"] == "screener"
    assert len(scr["items"]) == 1
    assert canonical_keys.issubset(scr["items"][0].keys())
    assert scr["items"][0]["ticker"] == "BBCA"


def test_fallback_to_stale_snapshot_on_401_403_429_and_metrics(tmp_path: Path) -> None:
    fixtures = _load_fixtures()
    store = IdxSnapshotStore(tmp_path / "snap.sqlite", enable_supabase=False)
    metrics = SidecarMetricsRegistry()

    # Populate snapshot first
    ok_adapter = IdxSidecarAdapter(store=store, metrics=metrics, runner=_make_fixture_runner(fixtures))
    fresh = ok_adapter.get_broksum(ticker="BBCA")
    assert fresh["stale"] is False

    # Simulate 429 rate-limit failure on refresh -> must fall back to stale snapshot and record 429 metric
    err_429 = CliResult(
        3,
        "",
        json.dumps({"error": {"code": "provider", "message": "ipot HTTP 429 too many requests"}}),
        12.0,
    )
    failing_adapter = IdxSidecarAdapter(
        store=store,
        metrics=metrics,
        max_retries=0,
        runner=_make_fixture_runner(fixtures, fail_with=err_429),
    )
    stale_resp = failing_adapter.get_broksum(ticker="BBCA", force_refresh=True)
    assert stale_resp["stale"] is True
    assert stale_resp["cached"] is True
    assert "429" in stale_resp["fallback_reason"]
    assert stale_resp["broksum"]["foreign_net_value"] == 303900000000.0

    # Simulate 401 Stockbit session expired -> records status_401 + session alert
    err_401 = CliResult(
        3,
        "",
        json.dumps({"error": {"code": "provider", "message": "stockbit HTTP 401 unauthorized: refused the refresh token"}}),
        9.0,
    )
    sb_adapter = IdxSidecarAdapter(
        store=store,
        metrics=metrics,
        max_retries=0,
        runner=_make_fixture_runner(fixtures, fail_with=err_401),
    )
    with pytest.raises(IdxUpstreamError) as exc_info:
        sb_adapter.get_broksum(ticker="BBRI", source="stockbit")
    assert exc_info.value.http_status == 401

    session_alert = ok_adapter.check_stockbit_session()
    assert session_alert["state"] == "expired"
    assert "ALERT:" in (session_alert["message"] or "")

    snap = metrics.snapshot()
    assert snap["providers"]["ipot"]["status_429"] == 1
    assert snap["providers"]["stockbit"]["status_401"] == 1
    assert snap["stockbit_session"]["state"] == "expired"


def test_singleflight_request_coalescing_deduplicates_concurrent_calls(tmp_path: Path) -> None:
    fixtures = _load_fixtures()
    calls: list[list[str]] = []
    store = IdxSnapshotStore(tmp_path / "snap.sqlite", enable_supabase=False)
    metrics = SidecarMetricsRegistry()
    adapter = IdxSidecarAdapter(
        store=store,
        metrics=metrics,
        runner=_make_fixture_runner(fixtures, delay_secs=0.15, call_counter=calls),
    )

    results: list[dict[str, Any]] = []
    threads = [
        threading.Thread(target=lambda: results.append(adapter.get_broksum(ticker="BBCA", include_bandar=False)))
        for _ in range(5)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 5
    # Only 1 actual subprocess CLI execution should occur across 5 concurrent identical requests
    assert len(calls) == 1
    assert metrics.snapshot()["coalesced_requests"] == 4


def test_idx_session_ttl_and_scheduler_behavior(tmp_path: Path) -> None:
    # Tuesday 10:00 WIB -> Open (short near-RT TTL)
    open_dt = datetime(2026, 11, 3, 10, 0, tzinfo=WIB)
    assert get_idx_session_status(open_dt) == "Open"
    assert get_ttl_for_endpoint("broksum", open_dt) == 90

    # Saturday 10:00 WIB -> Closed (long off-hours TTL)
    closed_dt = datetime(2026, 11, 7, 10, 0, tzinfo=WIB)
    assert get_idx_session_status(closed_dt) == "Closed"
    assert get_ttl_for_endpoint("broksum", closed_dt) == 1800

    fixtures = _load_fixtures()
    store = IdxSnapshotStore(tmp_path / "snap.sqlite", enable_supabase=False)
    adapter = IdxSidecarAdapter(store=store, runner=_make_fixture_runner(fixtures))
    sched = IdxSidecarScheduler(adapter, watchlist=["BBCA"])

    # Off-hours: skips near_rt, runs batch jobs
    off_res = sched.run_once(now_ts=1_000_000.0, session_active=False)
    assert "near_rt" not in off_res["executed"]
    assert "screener" in off_res["executed"]
    assert "fundamentals" in off_res["executed"]
    assert "ownership" in off_res["executed"]

    # Active session: executes near_rt
    on_res = sched.run_once(now_ts=1_000_200.0, session_active=True)
    assert "near_rt" in on_res["executed"]


def test_internal_http_sidecar_server_auth_and_endpoints(tmp_path: Path) -> None:
    fixtures = _load_fixtures()
    store = IdxSnapshotStore(tmp_path / "snap.sqlite", enable_supabase=False)
    adapter = IdxSidecarAdapter(store=store, runner=_make_fixture_runner(fixtures))
    server = create_sidecar_server(host="127.0.0.1", port=0, adapter=adapter, internal_token="test-secret-xyz")
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    try:
        base = f"http://127.0.0.1:{port}"
        # /health is accessible internally without token
        with urllib.request.urlopen(f"{base}/health", timeout=3) as resp:
            h = json.loads(resp.read().decode("utf-8"))
            assert h["status"] == "ok"

        # Missing internal token -> 401
        with pytest.raises(urllib.error.HTTPError) as e401:
            urllib.request.urlopen(f"{base}/internal/idx/broksum?ticker=BBCA", timeout=3)
        assert e401.value.code == 401

        # Invalid ticker -> 400
        req_bad = urllib.request.Request(
            f"{base}/internal/idx/broksum?ticker=BTCUSDT",
            headers={"X-Internal-Token": "test-secret-xyz"},
        )
        with pytest.raises(urllib.error.HTTPError) as e400:
            urllib.request.urlopen(req_bad, timeout=3)
        assert e400.value.code == 400

        # Valid authorized request (mode=ticker) -> 200 normalized JSON with concentration & brokers_net
        req_ok = urllib.request.Request(
            f"{base}/internal/idx/broksum?mode=ticker&ticker=BBCA",
            headers={"X-Internal-Token": "test-secret-xyz"},
        )
        with urllib.request.urlopen(req_ok, timeout=3) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            assert resp.status == 200
            assert body["ticker"] == "BBCA"
            assert body["broksum"]["foreign_net_value"] == 303900000000.0
            assert body["broksum"]["concentration"]["top1_buy_pct"] is not None
            assert len(body["broksum"]["brokers_net"]) >= 3
            assert body["accumulation_score"]["signal"] == "accumulation"

        # Mode=broker (Broker -> Saham)
        req_brk = urllib.request.Request(
            f"{base}/internal/idx/broksum?mode=broker&broker=YP&period=1w",
            headers={"X-Internal-Token": "test-secret-xyz"},
        )
        with urllib.request.urlopen(req_brk, timeout=3) as resp:
            body_brk = json.loads(resp.read().decode("utf-8"))
            assert resp.status == 200
            assert body_brk["mode"] == "broker"
            assert body_brk["broker"]["code"] == "YP"
            tickers = {s["ticker"] for s in body_brk["stocks"]}
            assert {"BBCA", "DSSA", "KETR"}.issubset(tickers)

        # History endpoint for IDX chart candles
        req_hist = urllib.request.Request(
            f"{base}/internal/idx/history?ticker=BBCA&tf=1d",
            headers={"X-Internal-Token": "test-secret-xyz"},
        )
        with urllib.request.urlopen(req_hist, timeout=3) as resp:
            body_hist = json.loads(resp.read().decode("utf-8"))
            assert resp.status == 200
            assert body_hist["ticker"] == "BBCA"
            assert len(body_hist["candles"]) == 2

        # Unsupported IDX TF (4h) -> 400
        req_bad_tf = urllib.request.Request(
            f"{base}/internal/idx/history?ticker=BBCA&tf=4h",
            headers={"X-Internal-Token": "test-secret-xyz"},
        )
        with pytest.raises(urllib.error.HTTPError) as e_tf:
            urllib.request.urlopen(req_bad_tf, timeout=3)
        assert e_tf.value.code == 400

        # Multi-stock compare endpoint
        req_cmp = urllib.request.Request(
            f"{base}/internal/idx/compare?tickers=BBCA,BBRI",
            headers={"X-Internal-Token": "test-secret-xyz"},
        )
        with urllib.request.urlopen(req_cmp, timeout=3) as resp:
            body_cmp = json.loads(resp.read().decode("utf-8"))
            assert resp.status == 200
            assert body_cmp["endpoint"] == "compare"
            assert [it["ticker"] for it in body_cmp["items"]] == ["BBCA", "BBRI"]
    finally:
        server.shutdown()
        server.server_close()


def test_seed_from_fixtures_populates_snapshot_store(tmp_path: Path) -> None:
    from engine.idx_sidecar.seed import seed_from_fixtures

    store = IdxSnapshotStore(tmp_path / "seed.sqlite", enable_supabase=False)
    count = seed_from_fixtures(store, mirror_supabase=False)
    assert count == 2
    bbca = store.get("idx:broksum:BBCA:fixture")
    yp = store.get("idx:broksum:BROKER:YP:fixture")
    assert bbca is not None and bbca.payload["ticker"] == "BBCA"
    assert yp is not None and yp.payload["mode"] == "broker"
    assert yp.payload["broker"]["code"] == "YP"


def test_relay_dispatch_handles_broksum_broker_and_compare(tmp_path: Path) -> None:
    from engine.idx_sidecar.relay import dispatch_sidecar_request

    fixtures = _load_fixtures()
    store = IdxSnapshotStore(tmp_path / "relay.sqlite", enable_supabase=False)
    adapter = IdxSidecarAdapter(store=store, runner=_make_fixture_runner(fixtures))

    bbca = dispatch_sidecar_request(adapter, "broksum", {"mode": "ticker", "ticker": "BBCA", "period": "1w"})
    assert bbca["ticker"] == "BBCA"
    assert bbca["broksum"]["foreign_net_value"] == 303900000000.0

    yp = dispatch_sidecar_request(adapter, "broksum", {"mode": "broker", "broker": "YP", "period": "1w"})
    assert yp["mode"] == "broker"
    assert yp["broker"]["code"] == "YP"

    cmp_res = dispatch_sidecar_request(adapter, "compare", {"tickers": "BBCA,BBRI"})
    assert cmp_res["endpoint"] == "compare"
    assert [it["ticker"] for it in cmp_res["items"]] == ["BBCA", "BBRI"]

    lb_res = dispatch_sidecar_request(adapter, "broksum", {"mode": "brokers", "period": "1w", "limit": "20"})
    assert lb_res["mode"] == "brokers"
    assert len(lb_res["brokers"]) >= 1
    assert lb_res["meta"]["scanned_stocks"] >= 1


def test_brokers_leaderboard_and_broker_502_cached_fallback(tmp_path: Path) -> None:
    fixtures = _load_fixtures()
    store = IdxSnapshotStore(tmp_path / "lb.sqlite", enable_supabase=False)
    ok_adapter = IdxSidecarAdapter(store=store, runner=_make_fixture_runner(fixtures))

    # Warm 2 tickers in SQLite cache (BBCA & BBRI using fixture brokers including YP/AK/CC)
    for sym in ("BBCA", "BBRI"):
        ok_adapter.get_broksum(ticker=sym, include_bandar=False)

    # Simulate upstream IPOT 502 failure for all live calls
    err_502 = CliResult(
        3,
        "",
        json.dumps({"error": {"code": "provider", "message": "ipot HTTP 502 bad gateway"}}),
        5.0,
    )
    failing_adapter = IdxSidecarAdapter(
        store=store,
        max_retries=0,
        runner=_make_fixture_runner(fixtures, fail_with=err_502),
    )

    # 1) All-brokers leaderboard aggregates directly from cached snapshots without crashing on 502
    lb = failing_adapter.get_brokers_leaderboard(period="1w", limit=30)
    assert lb["mode"] == "brokers"
    assert lb["meta"]["scanned_stocks"] == 2
    assert len(lb["brokers"]) >= 3
    codes = [b["code"] for b in lb["brokers"]]
    assert "AK" in codes
    assert lb["brokers"][0]["rank"] == 1
    assert lb["brokers"][0]["total_value"] >= lb["brokers"][-1]["total_value"]

    # 2) Single-broker drill-down falls back to cached ticker snapshots when live scan returns 502
    ak_stocks = failing_adapter.get_broker_stocks(broker_code="AK", period="1w", scan=25)
    assert ak_stocks["mode"] == "broker"
    assert ak_stocks["broker"]["code"] == "AK"
    assert len(ak_stocks["stocks"]) == 2
    assert ak_stocks["stale"] is True


def test_broksum_period_presets_pass_real_date_range_and_isolate_cache(tmp_path: Path) -> None:
    fixtures = _load_fixtures()
    calls: list[list[str]] = []
    store = IdxSnapshotStore(tmp_path / "periods.sqlite", enable_supabase=False)
    adapter = IdxSidecarAdapter(store=store, runner=_make_fixture_runner(fixtures, call_counter=calls))

    r_1d = adapter.get_broksum(ticker="BBCA", period="1d", include_bandar=False)
    r_1w = adapter.get_broksum(ticker="BBCA", period="1w", include_bandar=False)
    r_1m = adapter.get_broksum(ticker="BBCA", period="1m", include_bandar=False)
    r_3m = adapter.get_broksum(ticker="BBCA", period="3m", include_bandar=False)

    # 1D respects fzn0x/idx IDX holiday calendar (2026-12-31 is Libur Bursa -> rolls back to 2026-12-30)
    f_hol, t_hol = adapter._resolve_period_dates(
        "1d", None, None, now_wib=datetime(2026, 12, 31, 14, 0, tzinfo=WIB)
    )
    assert f_hol == "2026-12-30" and t_hol == "2026-12-30"

    # Every period preset must trigger a distinct CLI call with real `--from` and `--to`
    assert len(calls) == 4
    from_dates = [c[c.index("--from") + 1] for c in calls]
    assert len(set(from_dates)) == 4
    assert r_1d["broksum"]["period"] == "1d"
    assert r_1w["broksum"]["period"] == "1w"
    assert r_1m["broksum"]["period"] == "1m"
    assert r_3m["broksum"]["period"] == "3m"

    # Flow filter filters brokers_net strictly
    r_acc = adapter.get_broksum(ticker="BBCA", period="1w", flow="accumulation", include_bandar=False)
    assert all(b["status"] == "AKUMULASI" for b in r_acc["broksum"]["brokers_net"])
    r_dist = adapter.get_broksum(ticker="BBCA", period="1w", flow="distribution", include_bandar=False)
    assert all(b["status"] == "DISTRIBUSI" for b in r_dist["broksum"]["brokers_net"])

    # Leaderboard investor=foreign & flow=accumulation filter works cleanly
    lb_f = adapter.get_brokers_leaderboard(period="1w", investor="foreign", flow="accumulation", limit=30)
    assert lb_f["meta"]["investor"] == "foreign"
    assert lb_f["meta"]["flow"] == "accumulation"
    assert all(b["status"] == "AKUMULASI" for b in lb_f["brokers"])


def test_idx_foreign_ob_email_digest_ak_bk_and_inline_ob_choch() -> None:
    import numpy as np
    import pandas as pd

    from engine.notifications.email_digest import (
        build_idx_foreign_ob_digest_html,
        collect_idx_foreign_accumulation_from_snapshots,
        enrich_idx_ticker_with_ob_choch,
    )

    snapshots = [
        {
            "mode": "ticker",
            "ticker": "BBCA",
            "as_of": "2026-12-31T09:15:00Z",
            "source_provider": "stockbit",
            "quote": {"name": "Bank Central Asia Tbk", "price": 9150},
            "broksum": {
                "from": "2026-12-31",
                "to": "2026-12-31",
                "foreign_net_value": 180_000_000_000,
                "brokers_net": [
                    {"code": "AK", "buy_value": 140_000_000_000, "sell_value": 20_000_000_000, "net_value": 120_000_000_000, "net_lots": 131_000},
                    {"code": "BK", "buy_value": 80_000_000_000, "sell_value": 30_000_000_000, "net_value": 50_000_000_000, "net_lots": 54_000},
                ],
            },
        },
        {
            "mode": "ticker",
            "ticker": "BMRI",
            "as_of": "2026-12-31T09:15:00Z",
            "source_provider": "stockbit",
            "quote": {"name": "Bank Mandiri Tbk", "price": 6200},
            "broksum": {
                "from": "2026-12-31",
                "to": "2026-12-31",
                "foreign_net_value": 60_000_000_000,
                "brokers_net": [
                    {"code": "KZ", "buy_value": 70_000_000_000, "sell_value": 15_000_000_000, "net_value": 55_000_000_000, "net_lots": 88_000},
                ],
            },
        },
    ]

    items = collect_idx_foreign_accumulation_from_snapshots(snapshots, target_brokers=("AK", "BK", "KZ", "RX"))
    assert [it["ticker"] for it in items] == ["BBCA", "BMRI"]
    assert items[0]["has_primary"] is True
    assert items[1]["has_primary"] is False

    # Synthetic D1/1H OHLCV for deterministic read-only OB/CHoCH enrichment
    idx_1d = pd.date_range("2026-06-01", periods=120, freq="D", tz="UTC")
    base = np.linspace(8500, 9200, 120) + np.sin(np.linspace(0, 12, 120)) * 120
    df_1d = pd.DataFrame(
        {"open": base - 30, "high": base + 75, "low": base - 80, "close": base + 20, "volume": np.full(120, 1e7)},
        index=idx_1d,
    )
    idx_1h = pd.date_range("2026-12-10", periods=120, freq="h", tz="UTC")
    base_h = np.linspace(9050, 9180, 120) + np.sin(np.linspace(0, 15, 120)) * 45
    df_1h = pd.DataFrame(
        {"open": base_h - 10, "high": base_h + 25, "low": base_h - 25, "close": base_h + 5, "volume": np.full(120, 2e6)},
        index=idx_1h,
    )

    for it in items:
        it["ta"] = enrich_idx_ticker_with_ob_choch(it["ticker"], htf_df=df_1d, ltf_df=df_1h)
        assert "ob_status_label" in it["ta"]
        assert "choch_label" in it["ta"]

    subj, html = build_idx_foreign_ob_digest_html(
        items=items,
        next_trading_date="Jumat, 01 Jan 2027",
        app_base_url="https://joautotradealgo.vercel.app",
        target_brokers=("AK", "BK", "KZ", "RX"),
    )
    assert "AK/BK" in subj
    assert "BBCA" in html and "BMRI" in html
    assert "AK" in html and "BK" in html and "KZ" in html
    assert "Status &amp; Zona OB (D1)" in html
    assert "Status CHoCH (D1↔1H)" in html
    assert "Alat bantu analisa pribadi, bukan rekomendasi investasi." in html




