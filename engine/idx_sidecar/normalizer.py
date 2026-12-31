"""
Schema Normalizer: maps raw `fzn0x/idx` JSON envelopes into Auto-Signal's canonical
internal IDX contract without inventing missing fields (`null` when omitted by source).

Canonical per-ticker contract:
  - ticker
  - as_of
  - quote
  - technical
  - broksum
  - accumulation_score
  - fundamentals
  - corporate_actions
  - ownership
  - news
  - source_provider
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


BANDAR_SIGNAL_BASE_SCORE: dict[str, int] = {
    "big_accumulation": 90,
    "accumulation": 72,
    "neutral": 50,
    "distribution": 28,
    "big_distribution": 10,
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _merge_providers(*providers: str | None) -> str:
    seen: list[str] = []
    for p in providers:
        if not p:
            continue
        for part in str(p).split("+"):
            clean = part.strip().lower()
            if clean and clean not in seen:
                seen.append(clean)
    return "+".join(seen) if seen else "unknown"


def _compute_accumulation_score(bandar_item: dict[str, Any] | None) -> dict[str, Any] | None:
    """
    Deterministic accumulation score (0..100) derived strictly from `idx.bandar.v1` /
    `idx.bandar.screen.v1` fields (`signal`, `net_pct`, `foreign_net_pct`, `phase`).
    Returns None when no bandar payload is present.
    """
    if not bandar_item:
        return None
    signal = str(bandar_item.get("signal") or "neutral").lower()
    net_pct = bandar_item.get("net_pct")
    foreign_net_pct = bandar_item.get("foreign_net_pct")

    if isinstance(net_pct, (int, float)):
        # Linear map: -25% -> 0, 0% -> 50, +25% -> 100, nudged slightly by foreign flow if present
        raw = 50.0 + float(net_pct) * 2.0
        if isinstance(foreign_net_pct, (int, float)):
            raw += max(-8.0, min(8.0, float(foreign_net_pct) * 0.4))
        score = max(0, min(100, round(raw)))
    else:
        score = BANDAR_SIGNAL_BASE_SCORE.get(signal, 50)

    return {
        "score": score,
        "signal": signal,
        "phase": bandar_item.get("phase"),
        "period": bandar_item.get("period"),
        "top_n": bandar_item.get("top"),
        "net_pct": net_pct,
        "net_value": bandar_item.get("net_value"),
        "net_lots": bandar_item.get("net_lots"),
        "bandar_average": bandar_item.get("bandar_average"),
        "bandar_gain_pct": bandar_item.get("bandar_gain_pct"),
        "foreign_net_value": bandar_item.get("foreign_net_value"),
        "foreign_net_pct": foreign_net_pct,
        "tiers": bandar_item.get("tiers"),
        "reasons": bandar_item.get("reasons") or [],
        "rounded": bandar_item.get("rounded"),
    }


def empty_canonical_record(
    ticker: str,
    *,
    as_of: str | None = None,
    source_provider: str = "unknown",
    cached: bool = False,
    stale: bool = False,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "ticker": ticker,
        "as_of": as_of or _now_iso(),
        "quote": None,
        "technical": None,
        "broksum": None,
        "accumulation_score": None,
        "fundamentals": None,
        "corporate_actions": None,
        "ownership": None,
        "news": None,
        "source_provider": source_provider,
        "cached": bool(cached),
        "stale": bool(stale),
        "warnings": list(warnings or []),
    }


def _normalize_quote(q: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(q, dict):
        return None
    return {
        "name": q.get("name"),
        "currency": q.get("currency"),
        "financial_currency": q.get("financial_currency"),
        "price": q.get("price"),
        "change": q.get("change"),
        "change_pct": q.get("change_pct"),
        "previous_close": q.get("previous_close"),
        "open": q.get("open"),
        "day_high": q.get("day_high"),
        "day_low": q.get("day_low"),
        "volume": q.get("volume"),
        "avg_volume_3m": q.get("avg_volume_3m"),
        "market_cap": q.get("market_cap"),
        "week52_high": q.get("week52_high"),
        "week52_low": q.get("week52_low"),
        "market_state": q.get("market_state"),
        "market_time": q.get("market_time"),
        "behind_session": q.get("behind_session"),
        "source": q.get("source"),
    }


def _compute_broksum_breakdown(
    buyers: list[dict[str, Any]],
    sellers: list[dict[str, Any]],
    total_value: float | None,
) -> tuple[dict[str, float | None], list[dict[str, Any]]]:
    """Computes Top 1/3/5 broker concentration and unified per-broker net flow (buy - sell)."""
    denom = float(total_value) if isinstance(total_value, (int, float)) and total_value > 0 else 0.0
    if denom <= 0:
        buy_sum = sum(float(r.get("value") or 0) for r in buyers)
        sell_sum = sum(float(r.get("value") or 0) for r in sellers)
        denom = max(buy_sum, sell_sum)

    def _top_pct(rows: list[dict[str, Any]], n: int) -> float | None:
        if denom <= 0 or not rows:
            return None
        s = sum(float(r.get("value") or 0) for r in rows[:n])
        return round((s / denom) * 100.0, 2)

    concentration = {
        "top1_buy_pct": _top_pct(buyers, 1),
        "top3_buy_pct": _top_pct(buyers, 3),
        "top5_buy_pct": _top_pct(buyers, 5),
        "top1_sell_pct": _top_pct(sellers, 1),
        "top3_sell_pct": _top_pct(sellers, 3),
        "top5_sell_pct": _top_pct(sellers, 5),
    }

    by_code: dict[str, dict[str, Any]] = {}
    for side_key, rows in (("buy", buyers), ("sell", sellers)):
        for r in rows:
            code = str(r.get("code") or "").upper()
            if not code:
                continue
            entry = by_code.setdefault(
                code,
                {
                    "code": code,
                    "name": r.get("name"),
                    "kind": r.get("kind"),
                    "buy_lots": 0.0,
                    "buy_value": 0.0,
                    "buy_avg": None,
                    "sell_lots": 0.0,
                    "sell_value": 0.0,
                    "sell_avg": None,
                },
            )
            if not entry["name"] and r.get("name"):
                entry["name"] = r.get("name")
            if not entry["kind"] and r.get("kind"):
                entry["kind"] = r.get("kind")
            lots = float(r.get("lots") or 0.0)
            val = float(r.get("value") or 0.0)
            avg = r.get("average_price")
            if side_key == "buy":
                entry["buy_lots"] += lots
                entry["buy_value"] += val
                entry["buy_avg"] = avg
            else:
                entry["sell_lots"] += lots
                entry["sell_value"] += val
                entry["sell_avg"] = avg

    brokers_net: list[dict[str, Any]] = []
    for entry in by_code.values():
        net_val = entry["buy_value"] - entry["sell_value"]
        net_lots = entry["buy_lots"] - entry["sell_lots"]
        gross = entry["buy_value"] + entry["sell_value"]
        net_ratio = (net_val / gross) if gross > 0 else 0.0
        if net_ratio >= 0.05:
            status = "AKUMULASI"
        elif net_ratio <= -0.05:
            status = "DISTRIBUSI"
        else:
            status = "NETRAL"
        brokers_net.append({
            **entry,
            "net_lots": round(net_lots, 2),
            "net_value": round(net_val, 2),
            "avg_price": entry["buy_avg"] if net_val >= 0 else entry["sell_avg"],
            "status": status,
        })

    brokers_net.sort(key=lambda x: abs(float(x["net_value"])), reverse=True)
    return concentration, brokers_net


def _normalize_broksum(b: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(b, dict):
        return None
    buyers = b.get("buyers") or []
    sellers = b.get("sellers") or []
    concentration, brokers_net = _compute_broksum_breakdown(buyers, sellers, b.get("total_value"))
    return {
        "name": b.get("name"),
        "from": b.get("from"),
        "to": b.get("to"),
        "investor": b.get("investor"),
        "board": b.get("board"),
        "total_value": b.get("total_value"),
        "total_lots": b.get("total_lots"),
        "average_price": b.get("average_price"),
        "buy_value": b.get("buy_value"),
        "sell_value": b.get("sell_value"),
        "foreign_net_value": b.get("foreign_net_value"),
        "buyer_count": b.get("buyer_count"),
        "seller_count": b.get("seller_count"),
        "buyers_complete": b.get("buyers_complete"),
        "sellers_complete": b.get("sellers_complete"),
        "rounded": b.get("rounded"),
        "source": b.get("source"),
        "concentration": concentration,
        "brokers_net": brokers_net,
        "buyers": buyers,
        "sellers": sellers,
    }


def normalize_broksum_envelope(
    ticker: str,
    envelope: dict[str, Any],
    *,
    bandar_env: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data = envelope.get("data")
    item = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else None)
    bandar_item = None
    if bandar_env:
        bd = bandar_env.get("data")
        bandar_item = bd[0] if isinstance(bd, list) and bd else (bd if isinstance(bd, dict) else None)

    warnings = list(envelope.get("warnings") or [])
    if bandar_env:
        warnings.extend(bandar_env.get("warnings") or [])

    rec = empty_canonical_record(
        ticker=str((item or {}).get("symbol") or ticker).upper(),
        as_of=envelope.get("fetched_at"),
        source_provider=_merge_providers(
            envelope.get("provider"),
            (item or {}).get("source"),
            bandar_env.get("provider") if bandar_env else None,
        ),
        cached=bool(envelope.get("cached", False)),
        stale=bool(envelope.get("stale", False)),
        warnings=warnings,
    )
    rec["mode"] = "ticker"
    rec["broksum"] = _normalize_broksum(item)
    if bandar_item:
        rec["quote"] = {
            "name": bandar_item.get("name") or (item or {}).get("name"),
            "currency": "IDR",
            "price": bandar_item.get("price"),
            "change_pct": bandar_item.get("price_change_pct"),
        }
        rec["accumulation_score"] = _compute_accumulation_score(bandar_item)
    return rec


def normalize_bandar_envelope(
    ticker: str,
    bandar_env: dict[str, Any],
    *,
    broksum_env: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data = bandar_env.get("data")
    item = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else None)

    brok_item = None
    if broksum_env:
        bd = broksum_env.get("data")
        brok_item = bd[0] if isinstance(bd, list) and bd else (bd if isinstance(bd, dict) else None)

    warnings = list(bandar_env.get("warnings") or [])
    if broksum_env:
        warnings.extend(broksum_env.get("warnings") or [])

    rec = empty_canonical_record(
        ticker=str((item or {}).get("symbol") or ticker).upper(),
        as_of=bandar_env.get("fetched_at"),
        source_provider=_merge_providers(
            bandar_env.get("provider"),
            broksum_env.get("provider") if broksum_env else None,
        ),
        cached=bool(bandar_env.get("cached", False)),
        stale=bool(bandar_env.get("stale", False)),
        warnings=warnings,
    )
    if item:
        rec["quote"] = {
            "name": item.get("name"),
            "currency": "IDR",
            "price": item.get("price"),
            "change_pct": item.get("price_change_pct"),
        }
        rec["accumulation_score"] = _compute_accumulation_score(item)
        # Bandar report embeds top-N buyers/sellers + range totals if no separate broksum call was merged
        rec["broksum"] = _normalize_broksum(brok_item) if brok_item else {
            "name": item.get("name"),
            "from": item.get("from"),
            "to": item.get("to"),
            "investor": item.get("investor"),
            "board": item.get("board"),
            "total_value": item.get("total_value"),
            "total_lots": item.get("total_lots"),
            "foreign_net_value": item.get("foreign_net_value"),
            "rounded": item.get("rounded"),
            "source": bandar_env.get("provider"),
            "buyers": item.get("buyers") or [],
            "sellers": item.get("sellers") or [],
        }
    return rec


def normalize_bandar_screen_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    data = envelope.get("data") or {}
    provider = _merge_providers(envelope.get("provider"))
    fetched_at = envelope.get("fetched_at") or _now_iso()
    rows = data.get("rows") or []

    items: list[dict[str, Any]] = []
    for r in rows:
        sym = str(r.get("symbol") or "").upper()
        if not sym:
            continue
        rec = empty_canonical_record(
            ticker=sym,
            as_of=fetched_at,
            source_provider=provider,
            cached=bool(envelope.get("cached", False)),
            stale=bool(envelope.get("stale", False)),
        )
        rec["quote"] = {
            "name": r.get("name"),
            "currency": "IDR",
            "price": r.get("price"),
            "change_pct": r.get("price_change_pct"),
        }
        rec["accumulation_score"] = _compute_accumulation_score(
            {**r, "period": data.get("period"), "top": data.get("top")}
        )
        rec["broksum"] = {
            "from": data.get("from"),
            "to": data.get("to"),
            "total_value": r.get("total_value"),
            "foreign_net_value": r.get("foreign_net_value"),
            "top_buyers": r.get("top_buyers") or [],
            "top_sellers": r.get("top_sellers") or [],
            "rounded": r.get("rounded"),
            "source": provider,
        }
        items.append(rec)

    return {
        "endpoint": "bandar",
        "mode": "screen",
        "as_of": fetched_at,
        "source_provider": provider,
        "cached": bool(envelope.get("cached", False)),
        "stale": bool(envelope.get("stale", False)),
        "warnings": list(envelope.get("warnings") or []),
        "meta": {
            "period": data.get("period"),
            "from": data.get("from"),
            "to": data.get("to"),
            "top": data.get("top"),
            "preset": data.get("preset"),
            "filters": data.get("filters") or [],
            "sort": data.get("sort"),
            "descending": data.get("descending"),
            "scanned": data.get("scanned"),
            "checked": data.get("checked"),
            "total_matches": data.get("total_matches", len(items)),
        },
        "items": items,
    }


def normalize_screener_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    data = envelope.get("data") or {}
    provider = _merge_providers(envelope.get("provider"), data.get("returns_source"))
    fetched_at = envelope.get("fetched_at") or _now_iso()
    rows = data.get("rows") or []

    items: list[dict[str, Any]] = []
    for r in rows:
        sym = str(r.get("symbol") or "").upper()
        if not sym:
            continue
        rec = empty_canonical_record(
            ticker=sym,
            as_of=fetched_at,
            source_provider=provider,
            cached=bool(envelope.get("cached", False)),
            stale=bool(envelope.get("stale", False)),
        )
        rec["quote"] = {
            "name": r.get("name"),
            "currency": r.get("currency"),
            "financial_currency": r.get("financial_currency"),
            "price": r.get("price"),
            "change_pct": r.get("change_pct"),
            "market_cap": r.get("market_cap"),
            "avg_volume_3m": r.get("avg_volume_3m"),
            "range_52w_pct": r.get("range_52w_pct"),
            "return_1w_pct": r.get("return_1w_pct"),
            "return_1m_pct": r.get("return_1m_pct"),
            "return_3m_pct": r.get("return_3m_pct"),
            "return_6m_pct": r.get("return_6m_pct"),
            "return_ytd_pct": r.get("return_ytd_pct"),
            "return_1y_pct": r.get("return_1y_pct"),
        }
        rec["fundamentals"] = {
            "sector": r.get("sector"),
            "industry": r.get("industry"),
            "valuation": {
                "market_cap": r.get("market_cap"),
                "pe_trailing": r.get("pe_trailing"),
                "pe_forward": r.get("pe_forward"),
                "price_to_book": r.get("price_to_book"),
                "price_to_sales": r.get("price_to_sales"),
                "peg": r.get("peg"),
            },
            "profitability": {
                "roe_pct": r.get("roe_pct"),
                "roa_pct": r.get("roa_pct"),
                "operating_margin_pct": r.get("operating_margin_pct"),
                "net_margin_pct": r.get("net_margin_pct"),
            },
            "health": {
                "debt_to_equity": r.get("debt_to_equity"),
            },
            "growth": {
                "revenue_growth_pct": r.get("revenue_growth_pct"),
                "earnings_growth_pct": r.get("earnings_growth_pct"),
            },
            "dividend": {
                "yield_pct": r.get("dividend_yield_pct"),
            },
            "per_share": {
                "eps_ttm": r.get("eps_ttm"),
            },
        }
        items.append(rec)

    return {
        "endpoint": "screener",
        "as_of": fetched_at,
        "source_provider": provider,
        "cached": bool(envelope.get("cached", False)),
        "stale": bool(envelope.get("stale", False)),
        "warnings": list(envelope.get("warnings") or []),
        "meta": {
            "preset": data.get("preset"),
            "filters": data.get("filters") or [],
            "universe": data.get("universe"),
            "quoted": data.get("quoted"),
            "matched_quote_level": data.get("matched_quote_level"),
            "fundamentals_checked": data.get("fundamentals_checked"),
            "fundamentals_capped": data.get("fundamentals_capped"),
            "total_matches": data.get("total_matches", len(items)),
        },
        "items": items,
    }


def normalize_fundamentals_bundle(
    ticker: str,
    *,
    fundamentals_env: dict[str, Any] | None = None,
    technical_env: dict[str, Any] | None = None,
    actions_env: dict[str, Any] | None = None,
    news_env: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fund = (fundamentals_env or {}).get("data") if isinstance((fundamentals_env or {}).get("data"), dict) else None
    tech = (technical_env or {}).get("data") if isinstance((technical_env or {}).get("data"), dict) else None
    act = (actions_env or {}).get("data") if isinstance((actions_env or {}).get("data"), dict) else None
    nws = (news_env or {}).get("data") if isinstance((news_env or {}).get("data"), dict) else None

    warnings: list[str] = []
    for env in (fundamentals_env, technical_env, actions_env, news_env):
        if env:
            warnings.extend(env.get("warnings") or [])

    provider = _merge_providers(
        (fundamentals_env or {}).get("provider"),
        (technical_env or {}).get("provider"),
        (actions_env or {}).get("provider"),
        (news_env or {}).get("provider"),
    )
    as_of = (
        (fundamentals_env or {}).get("fetched_at")
        or (technical_env or {}).get("fetched_at")
        or _now_iso()
    )
    cached_flags = [bool(e.get("cached", False)) for e in (fundamentals_env, technical_env, actions_env, news_env) if e]
    stale_flags = [bool(e.get("stale", False)) for e in (fundamentals_env, technical_env, actions_env, news_env) if e]

    rec = empty_canonical_record(
        ticker=str((fund or {}).get("symbol") or ticker).upper(),
        as_of=as_of,
        source_provider=provider,
        cached=bool(cached_flags) and all(cached_flags),
        stale=any(stale_flags),
        warnings=warnings,
    )

    if fund:
        rec["quote"] = {
            "name": fund.get("name"),
            "currency": fund.get("currency"),
            "financial_currency": fund.get("financial_currency"),
            "price": fund.get("price"),
            "beta": fund.get("beta"),
            "week52_high": fund.get("week52_high"),
            "week52_low": fund.get("week52_low"),
        }
        rec["fundamentals"] = {
            "sector": fund.get("sector"),
            "industry": fund.get("industry"),
            "valuation": fund.get("valuation"),
            "profitability": fund.get("profitability"),
            "health": fund.get("health"),
            "growth": fund.get("growth"),
            "dividend": fund.get("dividend"),
            "per_share": fund.get("per_share"),
            "analyst": fund.get("analyst"),
            "fiscal_year_end": fund.get("fiscal_year_end"),
            "most_recent_quarter": fund.get("most_recent_quarter"),
            "verdict": fund.get("verdict"),
            "sources": fund.get("sources") or [],
        }

    if tech:
        rec["technical"] = {
            "as_of": tech.get("as_of"),
            "period": tech.get("period"),
            "candles_used": tech.get("candles_used"),
            "price": tech.get("price"),
            "moving_averages": tech.get("moving_averages"),
            "rsi14": tech.get("rsi14"),
            "macd": tech.get("macd"),
            "bollinger": tech.get("bollinger"),
            "atr14": tech.get("atr14"),
            "volume": tech.get("volume"),
            "levels": tech.get("levels"),
            "trend": tech.get("trend"),
            "signal": tech.get("signal"),
        }

    if act:
        rec["corporate_actions"] = {
            "since": act.get("since"),
            "actions": act.get("actions") or [],
            "meetings": act.get("meetings") or [],
            "warrants_rights": act.get("warrants_rights") or [],
        }

    if nws:
        rec["news"] = nws.get("items") or []

    return rec


def normalize_ownership_bundle(
    ticker: str,
    *,
    holders_env: dict[str, Any] | None = None,
    composition_env: dict[str, Any] | None = None,
    institutions_env: dict[str, Any] | None = None,
) -> dict[str, Any]:
    holders = (holders_env or {}).get("data") if isinstance((holders_env or {}).get("data"), dict) else None
    comp = (composition_env or {}).get("data") if isinstance((composition_env or {}).get("data"), dict) else None
    inst = (institutions_env or {}).get("data") if isinstance((institutions_env or {}).get("data"), dict) else None

    warnings: list[str] = []
    for env in (holders_env, composition_env, institutions_env):
        if env:
            warnings.extend(env.get("warnings") or [])

    provider = _merge_providers(
        (holders_env or {}).get("provider"),
        (composition_env or {}).get("provider"),
        (institutions_env or {}).get("provider"),
    )
    as_of = (
        (comp or {}).get("as_of")
        or (holders or {}).get("as_of")
        or (holders_env or {}).get("fetched_at")
        or (composition_env or {}).get("fetched_at")
        or (institutions_env or {}).get("fetched_at")
        or _now_iso()
    )
    cached_flags = [bool(e.get("cached", False)) for e in (holders_env, composition_env, institutions_env) if e]
    stale_flags = [bool(e.get("stale", False)) for e in (holders_env, composition_env, institutions_env) if e]

    rec = empty_canonical_record(
        ticker=ticker.upper(),
        as_of=as_of,
        source_provider=provider,
        cached=bool(cached_flags) and all(cached_flags),
        stale=any(stale_flags),
        warnings=warnings,
    )
    rec["ownership"] = {
        "ksei_holders": holders,
        "ksei_composition": comp,
        "institutions": inst,
    }
    return rec


def normalize_broker_stocks_envelope(broker_code: str, envelope: dict[str, Any]) -> dict[str, Any]:
    """
    Maps `idx.bandar.broker.v1` (`idx bandar broker <CODE>`) into canonical Broker -> Stocks
    breakdown for `/api/idx/broksum?mode=broker&broker=<CODE>`.
    """
    data = envelope.get("data") or {}
    provider = _merge_providers(envelope.get("provider"))
    fetched_at = envelope.get("fetched_at") or _now_iso()
    bought = data.get("bought") or []
    sold = data.get("sold") or []

    by_ticker: dict[str, dict[str, Any]] = {}
    for row in bought:
        sym = str(row.get("symbol") or "").upper()
        if not sym:
            continue
        entry = by_ticker.setdefault(
            sym,
            {
                "ticker": sym,
                "name": row.get("name"),
                "buy_lots": 0.0,
                "buy_value": 0.0,
                "buy_avg": None,
                "buy_rank": None,
                "sell_lots": 0.0,
                "sell_value": 0.0,
                "sell_avg": None,
                "sell_rank": None,
                "share_pct": row.get("share_pct"),
            },
        )
        entry["buy_lots"] += float(row.get("lots") or 0.0)
        entry["buy_value"] += float(row.get("value") or 0.0)
        entry["buy_avg"] = row.get("average_price")
        entry["buy_rank"] = row.get("rank")
        if entry["share_pct"] is None:
            entry["share_pct"] = row.get("share_pct")

    for row in sold:
        sym = str(row.get("symbol") or "").upper()
        if not sym:
            continue
        entry = by_ticker.setdefault(
            sym,
            {
                "ticker": sym,
                "name": row.get("name"),
                "buy_lots": 0.0,
                "buy_value": 0.0,
                "buy_avg": None,
                "buy_rank": None,
                "sell_lots": 0.0,
                "sell_value": 0.0,
                "sell_avg": None,
                "sell_rank": None,
                "share_pct": row.get("share_pct"),
            },
        )
        if not entry["name"] and row.get("name"):
            entry["name"] = row.get("name")
        entry["sell_lots"] += float(row.get("lots") or 0.0)
        entry["sell_value"] += float(row.get("value") or 0.0)
        entry["sell_avg"] = row.get("average_price")
        entry["sell_rank"] = row.get("rank")
        if row.get("share_pct") is not None:
            prev_share = float(entry["share_pct"] or 0.0)
            entry["share_pct"] = max(prev_share, float(row.get("share_pct") or 0.0))

    stocks: list[dict[str, Any]] = []
    for entry in by_ticker.values():
        net_val = entry["buy_value"] - entry["sell_value"]
        net_lots = entry["buy_lots"] - entry["sell_lots"]
        gross = entry["buy_value"] + entry["sell_value"]
        ratio = (net_val / gross) if gross > 0 else 0.0
        if ratio >= 0.05:
            status = "AKUMULASI"
        elif ratio <= -0.05:
            status = "DISTRIBUSI"
        else:
            status = "NETRAL"
        stocks.append({
            **entry,
            "net_lots": round(net_lots, 2),
            "net_value": round(net_val, 2),
            "average_price": entry["buy_avg"] if net_val >= 0 else entry["sell_avg"],
            "status": status,
        })

    stocks.sort(key=lambda x: abs(float(x["net_value"])), reverse=True)
    bought_total = float(data.get("bought_value") or 0.0)
    sold_total = float(data.get("sold_value") or 0.0)

    return {
        "endpoint": "broksum",
        "mode": "broker",
        "as_of": fetched_at,
        "source_provider": provider,
        "cached": bool(envelope.get("cached", False)),
        "stale": bool(envelope.get("stale", False)),
        "warnings": list(envelope.get("warnings") or []),
        "broker": {
            "code": str(data.get("code") or broker_code).upper(),
            "name": data.get("name"),
            "period": data.get("period"),
            "from": data.get("from"),
            "to": data.get("to"),
            "scanned": data.get("scanned"),
            "checked": data.get("checked"),
            "failed": data.get("failed"),
            "bought_value": bought_total,
            "sold_value": sold_total,
            "net_value": round(bought_total - sold_total, 2),
        },
        "stocks": stocks,
    }


def normalize_history_envelope(ticker: str, tf: str, envelope: dict[str, Any]) -> dict[str, Any]:
    """Maps `idx.history.v1` (`idx stocks history`) into KLineData candles for IDX charts."""
    data = envelope.get("data") or {}
    raw_candles = data.get("candles") or []
    candles: list[dict[str, Any]] = []
    for c in raw_candles:
        t_str = c.get("time")
        if not t_str:
            continue
        try:
            dt = datetime.fromisoformat(str(t_str).replace("Z", "+00:00"))
            ts_ms = int(dt.timestamp() * 1000)
        except Exception:
            continue
        o, h, l, cl = c.get("open"), c.get("high"), c.get("low"), c.get("close")
        if None in (o, h, l, cl):
            continue
        candles.append({
            "timestamp": ts_ms,
            "open": float(o),
            "high": float(h),
            "low": float(l),
            "close": float(cl),
            "volume": float(c.get("volume") or 0.0),
        })

    candles.sort(key=lambda x: x["timestamp"])
    return {
        "ticker": str(data.get("symbol") or ticker).upper(),
        "symbol": f"{str(data.get('symbol') or ticker).upper()}.JK",
        "timeframe": tf,
        "requested_timeframe": tf,
        "fallback_used": False,
        "source_provider": _merge_providers(envelope.get("provider")),
        "as_of": envelope.get("fetched_at") or _now_iso(),
        "cached": bool(envelope.get("cached", False)),
        "stale": bool(envelope.get("stale", False)),
        "warnings": list(envelope.get("warnings") or []),
        "candles": candles,
    }


CONFIRMED_FOREIGN_BROKER_CODES: frozenset[str] = frozenset(
    {"AK", "BK", "KZ", "RX", "ZP", "YU", "DP", "FS", "AI", "YP", "KK", "AG", "LS"}
)


def _normalize_flow_filter(flow: str | None) -> str:
    f = (flow or "all").strip().lower()
    if f in ("accumulation", "akumulasi", "acc", "buy"):
        return "accumulation"
    if f in ("distribution", "distribusi", "dist", "sell"):
        return "distribution"
    return "all"


def _matches_investor_kind(kind: str | None, code: str, investor: str) -> bool:
    inv = (investor or "all").strip().lower()
    if inv == "all":
        return True
    k = (kind or "").strip().lower()
    is_foreign = k == "foreign" or (not k and code.upper() in CONFIRMED_FOREIGN_BROKER_CODES)
    if inv == "foreign":
        return is_foreign
    if inv == "domestic":
        return not is_foreign
    return True


def _matches_flow_status(status: str, flow: str) -> bool:
    nf = _normalize_flow_filter(flow)
    if nf == "all":
        return True
    if nf == "accumulation":
        return status == "AKUMULASI"
    if nf == "distribution":
        return status == "DISTRIBUSI"
    return True


def aggregate_brokers_leaderboard_from_records(
    records: list[dict[str, Any]],
    *,
    period: str = "1w",
    investor: str = "all",
    flow: str = "all",
    limit: int = 50,
    stale: bool = False,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """
    Aggregates an all-broker activity leaderboard (`mode="brokers"`) deterministically
    from cached per-ticker `broksum` records (avoids synchronous 100-stock fan-out).
    """
    v_investor = (investor or "all").strip().lower()
    v_flow = _normalize_flow_filter(flow)
    by_code: dict[str, dict[str, Any]] = {}
    providers: list[str] = []
    latest_as_of = ""
    from_dates: list[str] = []
    to_dates: list[str] = []
    scanned_tickers: set[str] = set()

    for rec in records:
        if not isinstance(rec, dict) or rec.get("mode") in ("broker", "brokers"):
            continue
        ticker = str(rec.get("ticker") or "").upper()
        brok = rec.get("broksum")
        if not ticker or not isinstance(brok, dict):
            continue
        if ticker in scanned_tickers:
            continue
        scanned_tickers.add(ticker)

        if rec.get("source_provider"):
            providers.append(str(rec["source_provider"]))
        as_of = str(rec.get("as_of") or "")
        if as_of > latest_as_of:
            latest_as_of = as_of
        if brok.get("from"):
            from_dates.append(str(brok["from"]))
        if brok.get("to"):
            to_dates.append(str(brok["to"]))

        brokers_net = brok.get("brokers_net") or []
        if not brokers_net:
            _, brokers_net = _compute_broksum_breakdown(
                brok.get("buyers") or [],
                brok.get("sellers") or [],
                brok.get("total_value"),
            )

        for row in brokers_net:
            code = str(row.get("code") or "").upper()
            if not code:
                continue
            b_val = float(row.get("buy_value") or 0.0)
            s_val = float(row.get("sell_value") or 0.0)
            b_lots = float(row.get("buy_lots") or 0.0)
            s_lots = float(row.get("sell_lots") or 0.0)
            net_val = b_val - s_val
            entry = by_code.setdefault(
                code,
                {
                    "code": code,
                    "name": row.get("name"),
                    "kind": row.get("kind"),
                    "buy_value": 0.0,
                    "sell_value": 0.0,
                    "buy_lots": 0.0,
                    "sell_lots": 0.0,
                    "tickers": set(),
                    "top_moves": [],
                },
            )
            if not entry["name"] and row.get("name"):
                entry["name"] = row.get("name")
            if not entry["kind"] and row.get("kind"):
                entry["kind"] = row.get("kind")
            entry["buy_value"] += b_val
            entry["sell_value"] += s_val
            entry["buy_lots"] += b_lots
            entry["sell_lots"] += s_lots
            entry["tickers"].add(ticker)
            entry["top_moves"].append((ticker, net_val))

    brokers: list[dict[str, Any]] = []
    for entry in by_code.values():
        if not _matches_investor_kind(entry["kind"], entry["code"], v_investor):
            continue
        b_val = entry["buy_value"]
        s_val = entry["sell_value"]
        total_val = b_val + s_val
        net_val = b_val - s_val
        b_lots = entry["buy_lots"]
        s_lots = entry["sell_lots"]
        total_lots = b_lots + s_lots
        net_lots = b_lots - s_lots
        ratio = (net_val / total_val) if total_val > 0 else 0.0
        status = "AKUMULASI" if ratio >= 0.05 else "DISTRIBUSI" if ratio <= -0.05 else "NETRAL"
        if not _matches_flow_status(status, v_flow):
            continue
        moves = sorted(entry["top_moves"], key=lambda x: abs(x[1]), reverse=True)
        top_buy = [t for t, nv in moves if nv > 0][:3]
        top_sell = [t for t, nv in moves if nv < 0][:3]
        brokers.append(
            {
                "code": entry["code"],
                "name": entry["name"],
                "kind": entry["kind"],
                "buy_value": round(b_val, 2),
                "sell_value": round(s_val, 2),
                "total_value": round(total_val, 2),
                "net_value": round(net_val, 2),
                "buy_lots": round(b_lots, 2),
                "sell_lots": round(s_lots, 2),
                "total_lots": round(total_lots, 2),
                "net_lots": round(net_lots, 2),
                "active_stocks": len(entry["tickers"]),
                "top_buy_tickers": top_buy,
                "top_sell_tickers": top_sell,
                "status": status,
            }
        )

    brokers.sort(key=lambda x: float(x["total_value"]), reverse=True)
    for idx, b in enumerate(brokers, start=1):
        b["rank"] = idx

    return {
        "endpoint": "broksum",
        "mode": "brokers",
        "as_of": latest_as_of or _now_iso(),
        "source_provider": _merge_providers(*providers) if providers else "snapshot",
        "cached": True,
        "stale": bool(stale),
        "warnings": list(warnings or []),
        "meta": {
            "period": period,
            "investor": v_investor,
            "flow": v_flow,
            "from": min(from_dates) if from_dates else None,
            "to": max(to_dates) if to_dates else None,
            "scanned_stocks": len(scanned_tickers),
            "total_brokers": len(brokers),
        },
        "brokers": brokers[: max(1, int(limit))],
    }


def extract_broker_stocks_from_records(
    broker_code: str,
    records: list[dict[str, Any]],
    *,
    period: str = "1w",
    investor: str = "all",
    flow: str = "all",
    limit: int = 50,
    stale: bool = False,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Extracts a single broker's accumulated/distributed stocks from cached `broksum` records."""
    code = broker_code.strip().upper()
    v_investor = (investor or "all").strip().lower()
    v_flow = _normalize_flow_filter(flow)
    stocks: list[dict[str, Any]] = []
    providers: list[str] = []
    latest_as_of = ""
    from_dates: list[str] = []
    to_dates: list[str] = []
    broker_name: str | None = None
    seen_tickers: set[str] = set()
    total_bought = 0.0
    total_sold = 0.0

    for rec in records:
        if not isinstance(rec, dict) or rec.get("mode") in ("broker", "brokers"):
            continue
        ticker = str(rec.get("ticker") or "").upper()
        brok = rec.get("broksum")
        if not ticker or ticker in seen_tickers or not isinstance(brok, dict):
            continue
        seen_tickers.add(ticker)

        if rec.get("source_provider"):
            providers.append(str(rec["source_provider"]))
        as_of = str(rec.get("as_of") or "")
        if as_of > latest_as_of:
            latest_as_of = as_of
        if brok.get("from"):
            from_dates.append(str(brok["from"]))
        if brok.get("to"):
            to_dates.append(str(brok["to"]))

        brokers_net = brok.get("brokers_net") or []
        if not brokers_net:
            _, brokers_net = _compute_broksum_breakdown(
                brok.get("buyers") or [],
                brok.get("sellers") or [],
                brok.get("total_value"),
            )

        hit = next((r for r in brokers_net if str(r.get("code") or "").upper() == code), None)
        if not hit:
            continue
        if not broker_name and hit.get("name"):
            broker_name = str(hit["name"])

        b_val = float(hit.get("buy_value") or 0.0)
        s_val = float(hit.get("sell_value") or 0.0)
        b_lots = float(hit.get("buy_lots") or 0.0)
        s_lots = float(hit.get("sell_lots") or 0.0)
        net_val = b_val - s_val
        net_lots = b_lots - s_lots
        gross = b_val + s_val
        stock_total = float(brok.get("total_value") or 0.0)
        share_pct = round((gross / (2.0 * stock_total)) * 100.0, 2) if stock_total > 0 else None
        ratio = (net_val / gross) if gross > 0 else 0.0
        status = "AKUMULASI" if ratio >= 0.05 else "DISTRIBUSI" if ratio <= -0.05 else "NETRAL"
        if not _matches_flow_status(status, v_flow):
            continue

        total_bought += b_val
        total_sold += s_val
        stocks.append(
            {
                "ticker": ticker,
                "name": (rec.get("quote") or {}).get("name") or brok.get("name"),
                "buy_lots": round(b_lots, 2),
                "buy_value": round(b_val, 2),
                "buy_avg": hit.get("buy_avg"),
                "buy_rank": None,
                "sell_lots": round(s_lots, 2),
                "sell_value": round(s_val, 2),
                "sell_avg": hit.get("sell_avg"),
                "sell_rank": None,
                "net_lots": round(net_lots, 2),
                "net_value": round(net_val, 2),
                "average_price": hit.get("avg_price") or hit.get("buy_avg") or hit.get("sell_avg"),
                "share_pct": share_pct,
                "status": status,
            }
        )

    stocks.sort(key=lambda x: abs(float(x["net_value"])), reverse=True)
    return {
        "endpoint": "broksum",
        "mode": "broker",
        "as_of": latest_as_of or _now_iso(),
        "source_provider": _merge_providers(*providers) if providers else "snapshot",
        "cached": True,
        "stale": bool(stale),
        "warnings": list(warnings or []),
        "broker": {
            "code": code,
            "name": broker_name,
            "period": period,
            "investor": v_investor,
            "flow": v_flow,
            "from": min(from_dates) if from_dates else None,
            "to": max(to_dates) if to_dates else None,
            "scanned": len(seen_tickers),
            "checked": len(seen_tickers),
            "bought_value": round(total_bought, 2),
            "sold_value": round(total_sold, 2),
            "net_value": round(total_bought - total_sold, 2),
        },
        "stocks": stocks[: max(1, int(limit))],
    }


