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


def _normalize_broksum(b: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(b, dict):
        return None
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
        "buyers": b.get("buyers") or [],
        "sellers": b.get("sellers") or [],
    }


def normalize_broksum_envelope(ticker: str, envelope: dict[str, Any]) -> dict[str, Any]:
    data = envelope.get("data")
    item = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else None)
    rec = empty_canonical_record(
        ticker=str((item or {}).get("symbol") or ticker).upper(),
        as_of=envelope.get("fetched_at"),
        source_provider=_merge_providers(envelope.get("provider"), (item or {}).get("source")),
        cached=bool(envelope.get("cached", False)),
        stale=bool(envelope.get("stale", False)),
        warnings=list(envelope.get("warnings") or []),
    )
    rec["broksum"] = _normalize_broksum(item)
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
