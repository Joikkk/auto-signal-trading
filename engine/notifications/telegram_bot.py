from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from engine.strategies.multi_strategy import SignalDraft

logger = logging.getLogger(__name__)
WIB = ZoneInfo("Asia/Jakarta")
DISCLAIMER = "⚠️ Alat bantu analisa pribadi, bukan rekomendasi investasi."


def format_signal_telegram_message(
    draft: SignalDraft,
    signal_id: str,
    app_base_url: str,
    created_at: datetime,
) -> str:
    """Formats Telegram alert matching PRD v1.1 Section 6.2."""
    icon = "🟢" if draft.direction == "LONG" else "🔴"
    mkt_label = "KRIPTO" if draft.market == "crypto" else "SAHAM IDX"
    candle_wib = datetime.fromtimestamp(draft.candle_ts_ms / 1000.0, tz=WIB).strftime("%H:%M WIB")
    created_wib = created_at.astimezone(WIB).strftime("%H:%M:%S WIB")
    p = draft.plan

    reasons = [
        f"• {c['label']}"
        for c in (draft.rule_breakdown.get("checks") or [])[:4]
        if c.get("passed")
    ]
    reasons_block = "\n".join(reasons) if reasons else "• Setup teknikal deterministik terkonfirmasi"
    link = f"{app_base_url.rstrip('/')}/signal/{signal_id}"

    return (
        f"{icon} [{mkt_label} • {draft.strategy_type.upper()} • {draft.direction}] {draft.symbol} ({draft.timeframe})\n"
        f"⭐ Skor: {round(draft.confidence_score)}/100 | Status: IDEAL\n"
        f"🕒 Candle: {candle_wib} | Terbit: {created_wib}\n\n"
        f"🎯 Entry Zone : {p.entry_min} - {p.entry_max}\n"
        f"🛑 Stop Loss  : {p.stop_loss} (-{p.sl_distance_pct}%)\n"
        f"✅ TP1 (1:{p.initial_rr}) : {p.tp1} | TP2: {p.tp2} | TP3: {p.tp3}\n\n"
        f"📊 Alasan:\n{reasons_block}\n"
        f"🔗 Buka Chart & Ambil Trade: {link}\n"
        f"{DISCLAIMER}"
    )


def format_active_trade_telegram_message(
    *,
    symbol: str,
    direction: str,
    event: str,
    price: float,
    note: str | None = None,
    app_base_url: str = "",
) -> str:
    icon = "✅" if "TP" in event else ("🛑" if "SL" in event else "⚠️")
    link = f"{app_base_url.rstrip('/')}/trades" if app_base_url else ""
    extra = f"\n📝 {note}" if note else ""
    link_line = f"\n🔗 Cek Active Trades: {link}" if link else ""
    return (
        f"{icon} [ACTIVE TRADE • {event}] {symbol} ({direction})\n"
        f"💰 Harga: {price}{extra}{link_line}\n"
        f"{DISCLAIMER}"
    )


async def send_telegram_message(chat_id: str, text: str) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
            )
            if resp.status_code != 200:
                logger.warning("Telegram sendMessage failed (%d): %s", resp.status_code, resp.text[:200])
                return False
            return True
    except Exception as exc:
        logger.warning("Telegram sendMessage error: %r", exc)
        return False
