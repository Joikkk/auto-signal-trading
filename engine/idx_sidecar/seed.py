"""
Initial Snapshot Seeder & Dev/Offline Smoke Utility for `idx-sidecar`.

Populates local SQLite (`idx_sidecar_snapshots.sqlite`) and mirrors to Supabase
`public.idx_sidecar_snapshots` (when `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`
are configured) so fallback caches are never empty.

Modes:
  - `--live`: Fetches real data via `IdxSidecarAdapter` for default liquid tickers
              (BBCA, BBRI, BMRI, DSSA, KETR) and top brokers (YP, AK, BK).
  - `--from-fixtures`: Dev/offline smoke seed ONLY (never used for live production calls).
"""
from __future__ import annotations

import argparse
import logging
from datetime import datetime, timezone
from typing import Any

from engine.idx_sidecar.adapter import IdxSidecarAdapter, IdxUpstreamError
from engine.idx_sidecar.normalizer import (
    normalize_broker_stocks_envelope,
    normalize_broksum_envelope,
)
from engine.idx_sidecar.store import IdxSnapshotStore, get_ttl_for_endpoint

logger = logging.getLogger("idx_sidecar.seed")

DEFAULT_SEED_TICKERS = ["BBCA", "BBRI", "BMRI", "DSSA", "KETR"]
DEFAULT_SEED_BROKERS = ["YP", "AK", "BK"]


def build_dev_fixture_snapshots(as_of: str | None = None) -> list[tuple[str, str, str | None, dict[str, Any]]]:
    """Deterministic dev/offline smoke snapshots matching the canonical IDX contract."""
    ts = as_of or datetime.now(timezone.utc).isoformat()
    bbca_env = {
        "provider": "ipot:fixture",
        "fetched_at": ts,
        "cached": False,
        "stale": False,
        "warnings": ["Dev/offline smoke snapshot fixture (bukan data live bursa)."],
        "data": [
            {
                "symbol": "BBCA",
                "name": "PT Bank Central Asia Tbk",
                "from": "2026-10-12",
                "to": "2026-10-16",
                "investor": "all",
                "board": "all",
                "total_value": 1_850_000_000_000,
                "total_lots": 2_100_000,
                "average_price": 8810,
                "buy_value": 1_850_000_000_000,
                "sell_value": 1_850_000_000_000,
                "foreign_net_value": 245_000_000_000,
                "buyers": [
                    {"rank": 1, "code": "AK", "name": "UBS SEKURITAS INDONESIA", "kind": "foreign", "lots": 420_000, "value": 370_000_000_000, "average_price": 8805},
                    {"rank": 2, "code": "BK", "name": "J.P. MORGAN SEKURITAS INDONESIA", "kind": "foreign", "lots": 310_000, "value": 273_000_000_000, "average_price": 8810},
                    {"rank": 3, "code": "YP", "name": "MIRAE ASSET SEKURITAS INDONESIA", "kind": "local", "lots": 195_000, "value": 171_800_000_000, "average_price": 8812},
                ],
                "sellers": [
                    {"rank": 1, "code": "CC", "name": "MANDIRI SEKURITAS", "kind": "state_owned", "lots": 260_000, "value": 229_000_000_000, "average_price": 8808},
                    {"rank": 2, "code": "PD", "name": "INDO PREMIER SEKURITAS", "kind": "local", "lots": 180_000, "value": 158_500_000_000, "average_price": 8806},
                ],
                "rounded": True,
                "source": "ipot:fixture",
            }
        ],
    }
    bbca_bandar_env = {
        "provider": "ipot:fixture",
        "fetched_at": ts,
        "data": [
            {
                "symbol": "BBCA",
                "name": "PT Bank Central Asia Tbk",
                "period": "1w",
                "top": 5,
                "signal": "accumulation",
                "phase": "quiet_accumulation",
                "net_pct": 11.4,
                "net_value": 211_000_000_000,
                "net_lots": 239_000,
                "price": 8850,
                "price_change_pct": 1.2,
                "bandar_average": 8808,
                "bandar_gain_pct": 0.48,
                "foreign_net_value": 245_000_000_000,
                "foreign_net_pct": 13.2,
                "reasons": ["Fixture smoke snapshot: Top buyers menunjukkan akumulasi stabil."],
                "rounded": True,
            }
        ],
    }
    yp_env = {
        "provider": "ipot:fixture",
        "fetched_at": ts,
        "warnings": ["Dev/offline smoke snapshot fixture (bukan data live bursa)."],
        "data": {
            "broker": "YP",
            "broker_name": "MIRAE ASSET SEKURITAS INDONESIA",
            "period": "1w",
            "from": "2026-10-12",
            "to": "2026-10-16",
            "scanned": 28,
            "checked": 28,
            "bought_value": 412_500_000_000,
            "sold_value": 318_200_000_000,
            "net_value": 94_300_000_000,
            "rows": [
                {
                    "symbol": "BBCA",
                    "name": "PT Bank Central Asia Tbk",
                    "buy_lots": 195_000,
                    "buy_value": 171_800_000_000,
                    "buy_average": 8812,
                    "buy_rank": 3,
                    "sell_lots": 85_000,
                    "sell_value": 74_800_000_000,
                    "sell_average": 8800,
                    "sell_rank": 6,
                    "net_lots": 110_000,
                    "net_value": 97_000_000_000,
                    "share_pct": 6.66,
                },
                {
                    "symbol": "BBRI",
                    "name": "PT Bank Rakyat Indonesia Tbk",
                    "buy_lots": 240_000,
                    "buy_value": 108_000_000_000,
                    "buy_average": 4500,
                    "buy_rank": 2,
                    "sell_lots": 250_000,
                    "sell_value": 112_500_000_000,
                    "sell_average": 4500,
                    "sell_rank": 2,
                    "net_lots": -10_000,
                    "net_value": -4_500_000_000,
                    "share_pct": 5.2,
                },
            ],
        },
    }

    bbca_payload = normalize_broksum_envelope("BBCA", bbca_env, bandar_env=bbca_bandar_env)
    yp_payload = normalize_broker_stocks_envelope("YP", yp_env)
    return [
        ("idx:broksum:BBCA:fixture", "broksum", "BBCA", bbca_payload),
        ("idx:broksum:BROKER:YP:fixture", "broksum", None, yp_payload),
    ]


def seed_from_fixtures(store: IdxSnapshotStore, *, mirror_supabase: bool = False) -> int:
    rows = build_dev_fixture_snapshots()
    for cache_key, endpoint, ticker, payload in rows:
        store.put(
            cache_key=cache_key,
            endpoint=endpoint,
            ticker=ticker,
            source_provider=str(payload.get("source_provider") or "ipot:fixture"),
            as_of=str(payload.get("as_of") or datetime.now(timezone.utc).isoformat()),
            payload=payload,
            ttl_seconds=get_ttl_for_endpoint(endpoint),
            mirror_supabase=mirror_supabase,
        )
    return len(rows)


def seed_live(
    adapter: IdxSidecarAdapter,
    *,
    tickers: list[str] | None = None,
    brokers: list[str] | None = None,
) -> dict[str, int]:
    ok = 0
    failed = 0
    for ticker in (tickers or DEFAULT_SEED_TICKERS):
        try:
            adapter.get_broksum(ticker=ticker, period="1w", include_bandar=True, force_refresh=True)
            ok += 1
        except IdxUpstreamError as exc:
            logger.warning("Seed broksum(%s) gagal: %s", ticker, exc)
            failed += 1
        try:
            adapter.get_fundamentals(ticker=ticker, force_refresh=True)
            ok += 1
        except IdxUpstreamError as exc:
            logger.warning("Seed fundamentals(%s) gagal: %s", ticker, exc)
            failed += 1

    for code in (brokers or DEFAULT_SEED_BROKERS):
        try:
            adapter.get_broker_stocks(broker_code=code, period="1w", limit=30, scan=50, force_refresh=True)
            ok += 1
        except IdxUpstreamError as exc:
            logger.warning("Seed broker(%s) gagal: %s", code, exc)
            failed += 1

    return {"ok": ok, "failed": failed}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    parser = argparse.ArgumentParser(description="Seed IDX sidecar snapshots (live or dev fixture smoke).")
    parser.add_argument("--from-fixtures", action="store_true", help="Seed local SQLite from deterministic dev fixtures (offline smoke test).")
    parser.add_argument("--live", action="store_true", help="Seed from live providers via idx CLI.")
    parser.add_argument("--tickers", default=",".join(DEFAULT_SEED_TICKERS))
    parser.add_argument("--brokers", default=",".join(DEFAULT_SEED_BROKERS))
    args = parser.parse_args()

    adapter = IdxSidecarAdapter()
    if args.from_fixtures:
        n = seed_from_fixtures(adapter.store, mirror_supabase=False)
        logger.info("Seeded %d dev/offline fixture snapshots into %s", n, adapter.store.db_path)
    else:
        tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
        brokers = [b.strip().upper() for b in args.brokers.split(",") if b.strip()]
        res = seed_live(adapter, tickers=tickers, brokers=brokers)
        logger.info("Live seed completed: %s", res)


if __name__ == "__main__":
    main()
