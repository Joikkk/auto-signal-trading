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

    if draft.strategy_type.startswith("trend_"):
        tr = draft.rule_breakdown.get("trend") or {}
        return (
            f"{icon} [{mkt_label} • {draft.strategy_type.upper()} • {draft.direction}] {draft.symbol} ({draft.timeframe})\n"
            f"📈 Trend following ({draft.strategy_version}) | Candle: {candle_wib} | Terbit: {created_wib}\n\n"
            f"🎯 Entry      : market ~{p.entry_max}\n"
            f"🛑 Stop awal  : {p.stop_loss} (-{p.sl_distance_pct}%)\n"
            f"🏁 Keluar     : trailing stop {tr.get('trail_atr_mult', 3)} ATR, digeser tiap close {tr.get('trail_tf', draft.timeframe)}\n"
            f"📏 Referensi 1R/2R/3R: {p.tp1} | {p.tp2} | {p.tp3} (bukan TP)\n\n"
            f"📊 Alasan:\n{reasons_block}\n"
            f"🔗 Buka Chart: {link}\n"
            f"{DISCLAIMER}"
        )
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


def format_signal_outcome_telegram_message(
    *,
    market: str,
    symbol: str,
    strategy_type: str,
    direction: str,
    timeframe: str,
    score: float,
    event: str,
    price: float,
    signal_id: str,
    app_base_url: str = "",
    realized_r: float | None = None,
) -> str:
    """Formats Telegram alert when a published signal hits TP1/TP2/TP3, BEP, or SL."""
    mkt_label = "KRIPTO" if market == "crypto" else "SAHAM IDX"
    labels = {
        "TP1": ("🎯", "TP1 TERCAPAI (SL → BEP)"),
        "TP2": ("🎯", "TP2 TERCAPAI"),
        "TP3": ("✅", "TP3 FULL TARGET"),
        "TP1_BE": ("🟡", "BEP SETELAH TP1"),
        "TP2_BE": ("🟡", "BEP SETELAH TP2"),
        "SL": ("🛑", "STOP LOSS (SL)"),
        "TRAIL": ("🏁", "KELUAR TRAILING STOP"),
    }
    icon, label = labels.get(event, ("ℹ️", event))
    r_line = (
        f"\n📈 Realized R: {'+' if realized_r >= 0 else ''}{realized_r:.2f}R (bersih)"
        if realized_r is not None
        else ""
    )
    link = f"{app_base_url.rstrip('/')}/signal/{signal_id}" if app_base_url else ""
    link_line = f"\n🔗 Detail Sinyal: {link}" if link else ""
    return (
        f"{icon} [SINYAL • {label}]\n"
        f"[{mkt_label} • {strategy_type.upper()} • {direction}] {symbol} ({timeframe})\n"
        f"⭐ Skor: {round(score)}/100\n"
        f"💰 Harga: {price}{r_line}{link_line}\n"
        f"{DISCLAIMER}"
    )


def format_ob_radar_telegram_message(
    item: Any,
    app_base_url: str,
) -> str:
    """
    Formats a strictly non-call OB Radar transition alert for Telegram:
      - Tags: `[2H][BOUNCE]`, `[H4][BOUNCE]`, `[D1][BOUNCE]`
              `[2H][BOUNCE_WITH_CHOCH]`, `[H4][BOUNCE_WITH_CHOCH]`, `[D1][BOUNCE_WITH_CHOCH]`
      - Full checklist: Group/TF + LTF pair, OB Score (X/3), Reaction State, Trend (EMA+Ichimoku+ADX),
        Stoch RSI, Context Hint (non-call), and disclaimer.
    """
    tag = f"[{item.tf_group}][{item.reaction_state}]"
    icon = "🔥" if item.reaction_state == "BOUNCE_WITH_CHOCH" else "🔔"
    dir_lbl = "BULLISH OB" if item.direction == "BULLISH" else "BEARISH OB"
    sources_str = ", ".join(item.sources_hit)
    choch_line = (
        f"\n✅ LTF CHoCH ({item.ltf.upper()}): {item.choch_level:.6g} (+{item.choch_atr_dist:.2f} ATR)"
        if item.choch_level is not None and item.choch_atr_dist is not None
        else ""
    )
    ichi_ctx = (item.ichimoku or {}).get("context", "-")
    chart_url = (
        f"{app_base_url.rstrip('/')}/chart/{item.symbol}"
        f"?market=crypto&tf={item.htf}"
        f"&obLow={item.ob_low}&obHigh={item.ob_high}"
        f"&obDir={item.direction}&obTs={item.origin_ts_ms}"
        f"&obTf={item.tf_group}_{item.ltf.upper()}"
    )
    return (
        f"{icon} {tag} {item.symbol} — {dir_lbl}\n"
        f"• Group/TF: {item.tf_group} ({item.htf.upper()} ↔ {item.ltf.upper()})\n"
        f"• OB Score: {item.ob_score}/3 ({sources_str})\n"
        f"• Area OB: {item.ob_low:.6g} – {item.ob_high:.6g} | Harga: {item.last_price:.6g}\n"
        f"• State: {item.reaction_state}"
        f"{choch_line}\n"
        f"• Trend: {item.trend_label} | EMA: {item.ema_alignment} | ADX: {item.adx:.1f} (+DI {item.plus_di:.1f} / -DI {item.minus_di:.1f})\n"
        f"• Ichimoku: {ichi_ctx}\n"
        f"• Stoch RSI: K {item.stoch_rsi_k:.1f} / D {item.stoch_rsi_d:.1f} ({item.stoch_rsi_label})\n"
        f"• Context: {item.context_hint}\n"
        f"🔗 Chart: {chart_url}\n"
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
