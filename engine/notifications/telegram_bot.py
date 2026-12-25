from __future__ import annotations

import html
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


def _fmt_px_compact(v: float | None) -> str:
    if v is None:
        return "-"
    val = float(v)
    abs_v = abs(val)
    if abs_v >= 1000:
        return f"{val:.2f}".rstrip("0").rstrip(".")
    if abs_v >= 1:
        return f"{val:.4f}".rstrip("0").rstrip(".")
    if abs_v >= 0.01:
        return f"{val:.5f}".rstrip("0").rstrip(".")
    if abs_v >= 0.0001:
        return f"{val:.6f}".rstrip("0").rstrip(".")
    return f"{val:.8f}".rstrip("0").rstrip(".")


def _short_ema_label(alignment: str | None) -> str:
    a = (alignment or "").upper()
    if a == "BULL_FULL":
        return "EMA Bull"
    if a == "BULL_CAUTION":
        return "EMA Bull*"
    if a == "BEAR_FULL":
        return "EMA Bear"
    if a == "BEAR_CAUTION":
        return "EMA Bear*"
    return "EMA Mix"


def _short_kumo_label(ichimoku: dict[str, Any] | None) -> str:
    ichi = ichimoku or {}
    pos = str(ichi.get("price_vs_kumo") or "").upper()
    if pos == "ABOVE_KUMO":
        return "Above Kumo"
    if pos == "BELOW_KUMO":
        return "Below Kumo"
    if pos == "INSIDE_KUMO":
        return "In Kumo"
    ctx = str(ichi.get("context") or "").lower()
    if "atas" in ctx:
        return "Above Kumo"
    if "bawah" in ctx:
        return "Below Kumo"
    if "dalam" in ctx:
        return "In Kumo"
    return "Kumo -"


def format_ob_radar_telegram_message(
    item: Any,
    app_base_url: str,
) -> str:
    """
    Formats a concise HTML non-call OB Radar alert for Telegram (`parse_mode="HTML"`):
      - With CHoCH (`BOUNCE_WITH_CHOCH`): 🔥 header + CHoCH price/ATR
      - Without CHoCH (`BOUNCE`): 🔔 header + Wait CHoCH LTF
      - Includes compact Trend summary, clickable Chart link, and disclaimer footer.
    """
    is_choch = item.reaction_state == "BOUNCE_WITH_CHOCH"
    sym = html.escape(str(item.symbol))
    group_tf = html.escape(str(item.tf_group))
    ob_dir_title = "Bullish" if str(item.direction).upper() == "BULLISH" else "Bearish"
    score = int(item.ob_score)

    ob_low = _fmt_px_compact(item.ob_low)
    ob_high = _fmt_px_compact(item.ob_high)
    price = _fmt_px_compact(item.last_price)

    trend_raw = str(item.trend_label or "SIDEWAYS").upper()
    trend_short = "Up" if trend_raw == "UP" else "Down" if trend_raw == "DOWN" else "Sideways"
    ema_short = html.escape(_short_ema_label(getattr(item, "ema_alignment", None)))
    adx_val = f"{float(item.adx):.0f}" if item.adx is not None else "-"
    kumo_short = html.escape(_short_kumo_label(getattr(item, "ichimoku", None)))
    stoch_k = f"{float(item.stoch_rsi_k):.0f}" if item.stoch_rsi_k is not None else "-"
    stoch_d = f"{float(item.stoch_rsi_d):.0f}" if item.stoch_rsi_d is not None else "-"

    chart_url_raw = (
        f"{app_base_url.rstrip('/')}/chart/{item.symbol}"
        f"?market=crypto&tf={item.htf}"
        f"&obLow={item.ob_low}&obHigh={item.ob_high}"
        f"&obDir={item.direction}&obTs={item.origin_ts_ms}"
        f"&obTf={item.tf_group}_{item.ltf.upper()}"
    )
    chart_url = html.escape(chart_url_raw, quote=True)

    if is_choch:
        choch_score = int(getattr(item, "choch_score", 0) or 0)
        if choch_score <= 0:
            choch_score = 1
        choch_sources = list(getattr(item, "choch_sources", None) or [])
        belt_tags = [
            "HTF" if s == "HTF_SMC" else "LTF" if s == "LTF_ATR" else s
            for s in choch_sources
        ]
        belt_suffix = f" {'+'.join(belt_tags)}" if belt_tags else ""
        choch_px = _fmt_px_compact(item.choch_level)
        choch_atr = (
            f"+{float(item.choch_atr_dist):.2f} ATR"
            if item.choch_atr_dist is not None
            else "-"
        )
        header = (
            f"🔥 <b>{sym}</b> · {group_tf} · {ob_dir_title} OB "
            f"(<code>{score}/3</code> · CHoCH <code>{choch_score}/2</code>{html.escape(belt_suffix)} ✅)"
        )
        zone_line = (
            f"• Zone: <code>{ob_low}–{ob_high}</code> | Px: <code>{price}</code> | "
            f"CHoCH: <code>{choch_px}</code> ({html.escape(choch_atr)})"
        )
    else:
        header = f"🔔 <b>{sym}</b> · {group_tf} · {ob_dir_title} OB (<code>{score}/3</code> · Bounce)"
        zone_line = f"• Zone: <code>{ob_low}–{ob_high}</code> | Px: <code>{price}</code> | Wait CHoCH LTF"

    trend_line = (
        f"• Trend: {trend_short} ({ema_short}, ADX <code>{adx_val}</code>, "
        f"{kumo_short}, Stoch <code>{stoch_k}/{stoch_d}</code>)"
    )
    chart_line = f'• <a href="{chart_url}">Chart</a>'
    footer = "<i>Bukan rekomendasi investasi.</i>"

    return f"{header}\n{zone_line}\n{trend_line}\n{chart_line}\n\n{footer}"


async def send_telegram_message(
    chat_id: str,
    text: str,
    *,
    parse_mode: str | None = None,
) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code != 200:
                logger.warning("Telegram sendMessage failed (%d): %s", resp.status_code, resp.text[:200])
                return False
            return True
    except Exception as exc:
        logger.warning("Telegram sendMessage error: %r", exc)
        return False
