from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from engine.notifications.cooldown import can_send_telegram_notification
from engine.notifications.email_digest import (
    build_idx_foreign_ob_digest_html,
    collect_idx_foreign_accumulation_from_snapshots,
    enrich_idx_ticker_with_ob_choch,
    get_configured_digest_foreign_brokers,
    get_next_idx_trading_date_label,
    send_email_html,
)
from engine.notifications.telegram_bot import (
    format_active_trade_telegram_message,
    format_ob_radar_telegram_message,
    format_signal_outcome_telegram_message,
    format_signal_telegram_message,
    send_telegram_message,
)
from engine.storage.supabase_repo import SupabaseRepo
from engine.strategies.multi_strategy import SignalDraft

logger = logging.getLogger(__name__)
WIB = ZoneInfo("Asia/Jakarta")


async def dispatch_new_signal_notifications(
    *,
    repo: SupabaseRepo,
    asset_id: str,
    signal_id: str,
    draft: SignalDraft,
    cooldown_minutes: int,
) -> None:
    """Sends In-App Inbox + anti-spam Telegram alert for a newly published signal."""
    # trend_* sends every signal (illiquid 'watchlist' coins too); users filter with their min score
    notify_all = str(draft.strategy_type).startswith("trend_") or bool(
        (getattr(draft, "rule_breakdown", None) or {}).get("notify_all_tiers")
    )
    if getattr(draft, "tier", "signal") != "signal" and not notify_all:
        return
    app_url = os.getenv("APP_BASE_URL", "https://joautotradealgo.vercel.app")
    now_utc = datetime.now(timezone.utc)
    prefs_list = repo.fetch_all_user_preferences()

    min_inbox_score = float(os.getenv("MIN_INBOX_SCORE", "65"))

    for pref in prefs_list:
        uid = str(pref["user_id"])
        # 1. Only write In-App Inbox for tradeable signals meeting the combined score threshold (>= 65)
        if draft.confidence_score >= min_inbox_score:
            repo.insert_inbox_notification(
                user_id=uid,
                category="NEW_SIGNAL",
                market=draft.market,
                signal_id=signal_id,
                title=f"{draft.symbol} • {draft.strategy_type.upper()} {draft.direction} (Skor {round(draft.confidence_score)}/100)",
                body=f"Entry {draft.plan.entry_min}–{draft.plan.entry_max} | SL {draft.plan.stop_loss} | TP1 {draft.plan.tp1}",
            )

        # 2. Selective Telegram push with persistent cooldown & hourly cap
        rule = repo.fetch_user_alert_rule(uid, draft.market, draft.strategy_type)
        tg_enabled = bool(pref.get("telegram_enabled")) and (
            True if rule is None else bool(rule.get("telegram_enabled", True))
        )
        min_score = int(
            rule["telegram_min_score"]
            if rule and rule.get("telegram_min_score") is not None
            else pref.get("telegram_min_score", 75)
        )
        in_cd = repo.has_recent_asset_notification(
            uid, asset_id, draft.strategy_type, draft.direction, cooldown_minutes
        )
        sent_1h = repo.count_recent_telegram_signals(uid, minutes=60)

        allowed, reason = can_send_telegram_notification(
            category="NEW_SIGNAL",
            score=draft.confidence_score,
            min_score=min_score,
            telegram_enabled=tg_enabled,
            chat_id=pref.get("telegram_chat_id"),
            now_utc=now_utc,
            quiet_start=pref.get("quiet_hours_start"),
            quiet_end=pref.get("quiet_hours_end"),
            timezone_name=str(pref.get("timezone") or "Asia/Jakarta"),
            bypass_quiet_for_active_trades=bool(pref.get("bypass_quiet_for_active_trades", True)),
            sent_in_last_hour=sent_1h,
            max_per_hour=int(pref.get("telegram_max_per_hour", 10)),
            in_asset_cooldown=in_cd,
        )
        if allowed:
            text = format_signal_telegram_message(draft, signal_id, app_url, now_utc)
            if await send_telegram_message(str(pref["telegram_chat_id"]), text):
                repo.log_notification(
                    user_id=uid,
                    channel="telegram",
                    category="NEW_SIGNAL",
                    signal_id=signal_id,
                    asset_id=asset_id,
                    strategy_type=draft.strategy_type,
                    direction=draft.direction,
                )
        else:
            logger.info(
                "Telegram skipped %s (skor=%.1f, min=%d): %s",
                draft.symbol,
                draft.confidence_score,
                min_score,
                reason,
            )


async def dispatch_active_trade_telegram(
    *,
    repo: SupabaseRepo,
    user_id: str,
    trade_id: str,
    asset_id: str,
    symbol: str,
    direction: str,
    event: str,
    price: float,
    note: str | None = None,
) -> None:
    app_url = os.getenv("APP_BASE_URL", "https://joautotradealgo.vercel.app")
    now_utc = datetime.now(timezone.utc)
    prefs = [p for p in repo.fetch_all_user_preferences() if str(p["user_id"]) == user_id]
    if not prefs:
        return
    pref = prefs[0]
    allowed, _ = can_send_telegram_notification(
        category="ACTIVE_TRADE",
        score=100.0,
        min_score=0,
        telegram_enabled=bool(pref.get("telegram_enabled")),
        chat_id=pref.get("telegram_chat_id"),
        now_utc=now_utc,
        quiet_start=pref.get("quiet_hours_start"),
        quiet_end=pref.get("quiet_hours_end"),
        timezone_name=str(pref.get("timezone") or "Asia/Jakarta"),
        bypass_quiet_for_active_trades=bool(pref.get("bypass_quiet_for_active_trades", True)),
        sent_in_last_hour=0,
        max_per_hour=999,
        in_asset_cooldown=False,
    )
    if allowed:
        text = format_active_trade_telegram_message(
            symbol=symbol,
            direction=direction,
            event=event,
            price=price,
            note=note,
            app_base_url=app_url,
        )
        if await send_telegram_message(str(pref["telegram_chat_id"]), text):
            repo.log_notification(
                user_id=user_id,
                channel="telegram",
                category="ACTIVE_TRADE",
                active_trade_id=trade_id,
                asset_id=asset_id,
                direction=direction,
            )


def extract_signal_outcome_event(update: dict[str, Any]) -> str | None:
    """Maps a `step_forward_test` update dict to a TP/SL/BEP notification event, or None."""
    outcome = update.get("outcome")
    if outcome in {"SL", "BEP", "TP1_BE", "TP2_BE", "TP3", "TRAIL"}:
        return str(outcome)
    if "tp2_hit_at" in update:
        return "TP2"
    if "tp1_hit_at" in update:
        return "TP1"
    return None


async def dispatch_signal_outcome_notifications(
    *,
    repo: SupabaseRepo,
    signal: dict[str, Any],
    event: str,
    price: float,
    realized_r: float | None = None,
) -> None:
    """
    Sends In-App Inbox + Telegram notifications when a signal hits TP1/TP2/TP3, BEP, or SL.
    Telegram notifications are filtered strictly by each user's configured `telegram_min_score`.
    """
    notify_all = str(signal.get("strategy_type") or "").startswith("trend_") or bool(
        (signal.get("rule_breakdown") or {}).get("notify_all_tiers")
    )
    if signal.get("tier", "signal") != "signal" and not notify_all:
        return
    app_url = os.getenv("APP_BASE_URL", "https://joautotradealgo.vercel.app")
    now_utc = datetime.now(timezone.utc)
    prefs_list = repo.fetch_all_user_preferences()

    signal_id = str(signal["id"])
    asset_id = str(signal["asset_id"])
    market = str(signal["market"])
    strategy_type = str(signal["strategy_type"])
    direction = str(signal["direction"])
    timeframe = str(signal.get("timeframe") or "")
    score = float(signal.get("confidence_score") or 0.0)
    asset = signal.get("assets") or {}
    symbol = str(asset.get("symbol") or asset.get("base_code") or asset_id[:6])

    event_titles = {
        "TP1": "TP1 Tercapai (SL → BEP)",
        "TP2": "TP2 Tercapai",
        "TP3": "TP3 Full Target",
        "BEP": "BEP (+1.5R Protected)",
        "TP1_BE": "BEP (TP1_BE)",
        "TP2_BE": "BEP (TP2_BE)",
        "SL": "Stop Loss (SL)",
        "TRAIL": "Keluar Trailing Stop",
    }
    label = event_titles.get(event, event)
    r_suffix = (
        f" | Realized {'+' if realized_r >= 0 else ''}{realized_r:.2f}R"
        if realized_r is not None
        else ""
    )
    min_inbox_score = float(os.getenv("MIN_INBOX_SCORE", "65"))

    for pref in prefs_list:
        uid = str(pref["user_id"])

        # 1. In-App Inbox notification
        if score >= min_inbox_score:
            repo.insert_inbox_notification(
                user_id=uid,
                category="NEW_SIGNAL",
                market=market,
                signal_id=signal_id,
                title=f"{symbol} • {label} (Skor {round(score)}/100)",
                body=f"{strategy_type.upper()} {direction} ({timeframe}) mencapai {label} di harga {price}{r_suffix}.",
            )

        # 2. Telegram notification (strictly filtered by user's configured min score)
        rule = repo.fetch_user_alert_rule(uid, market, strategy_type)
        tg_enabled = bool(pref.get("telegram_enabled")) and (
            True if rule is None else bool(rule.get("telegram_enabled", True))
        )
        min_score = int(
            rule["telegram_min_score"]
            if rule and rule.get("telegram_min_score") is not None
            else pref.get("telegram_min_score", 75)
        )

        allowed, _ = can_send_telegram_notification(
            category="NEW_SIGNAL",
            score=score,
            min_score=min_score,
            telegram_enabled=tg_enabled,
            chat_id=pref.get("telegram_chat_id"),
            now_utc=now_utc,
            quiet_start=pref.get("quiet_hours_start"),
            quiet_end=pref.get("quiet_hours_end"),
            timezone_name=str(pref.get("timezone") or "Asia/Jakarta"),
            bypass_quiet_for_active_trades=bool(pref.get("bypass_quiet_for_active_trades", True)),
            sent_in_last_hour=0,
            max_per_hour=999,
            in_asset_cooldown=False,
        )
        if allowed:
            text = format_signal_outcome_telegram_message(
                market=market,
                symbol=symbol,
                strategy_type=strategy_type,
                direction=direction,
                timeframe=timeframe,
                score=score,
                event=event,
                price=price,
                signal_id=signal_id,
                app_base_url=app_url,
                realized_r=realized_r,
            )
            if await send_telegram_message(str(pref["telegram_chat_id"]), text):
                repo.log_notification(
                    user_id=uid,
                    channel="telegram",
                    category="SYSTEM",
                    signal_id=signal_id,
                    asset_id=asset_id,
                    direction=direction,
                )


def _load_idx_broksum_snapshots_for_digest(repo: SupabaseRepo) -> list[dict[str, Any]]:
    """Loads recent per-ticker IDX broksum snapshots from Supabase (or local sidecar SQLite fallback)."""
    snapshots: list[dict[str, Any]] = []
    try:
        resp = (
            repo.client.table("idx_sidecar_snapshots")
            .select("payload_json,updated_at")
            .eq("endpoint", "broksum")
            .not_.is_("ticker", "null")
            .order("updated_at", desc=True)
            .limit(120)
            .execute()
        )
        for row in resp.data or []:
            p = row.get("payload_json")
            if isinstance(p, dict):
                snapshots.append(p)
    except Exception as exc:
        logger.warning("Failed reading Supabase idx_sidecar_snapshots for email digest: %r", exc)

    if not snapshots:
        try:
            from engine.idx_sidecar.store import IdxSnapshotStore

            store = IdxSnapshotStore(enable_supabase=False)
            for entry in store.list_by_endpoint("broksum", ticker_only=True, limit=120):
                if isinstance(entry.payload, dict):
                    snapshots.append(entry.payload)
        except Exception as exc:
            logger.debug("Local SQLite idx_sidecar fallback unavailable: %r", exc)
    return snapshots


def run_idx_next_day_email_digest(
    repo: SupabaseRepo,
    holiday_dates: set[str] | None = None,
    force: bool = False,
) -> int:
    """
    Sends redesigned Daily IDX Email Digest (Foreign Accumulation AK/BK + inline OB/CHoCH)
    to opted-in users (once per trading day at >= 18:00 WIB). Email-only; Telegram untouched.
    """
    now_wib = datetime.now(WIB)
    today_str = now_wib.strftime("%Y-%m-%d")
    if not force:
        if now_wib.weekday() >= 5 or (holiday_dates and today_str in holiday_dates):
            return 0
        if now_wib.hour < 18:
            return 0

    app_url = os.getenv("APP_BASE_URL", "https://joautotradealgo.vercel.app")
    today_start_iso = now_wib.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()
    next_date_label = get_next_idx_trading_date_label(now_wib, holiday_dates)
    sent_count = 0

    prefs = repo.fetch_all_user_preferences()
    eligible = [
        p
        for p in prefs
        if p.get("email_idx_digest_enabled")
        and (p.get("email_address") or "").strip()
        and (force or not repo.has_sent_digest_today(str(p["user_id"]), today_start_iso))
    ]
    if not eligible:
        return 0

    # Collect & enrich once per digest run (read-only OB/CHoCH via D1<->1H)
    target_brokers = get_configured_digest_foreign_brokers()
    raw_snapshots = _load_idx_broksum_snapshots_for_digest(repo)
    digest_items = collect_idx_foreign_accumulation_from_snapshots(
        raw_snapshots,
        target_brokers=target_brokers,
        max_items=20,
    )
    for item in digest_items:
        item["ta"] = enrich_idx_ticker_with_ob_choch(item["ticker"])

    subject, html = build_idx_foreign_ob_digest_html(
        items=digest_items,
        next_trading_date=next_date_label,
        app_base_url=app_url,
        target_brokers=target_brokers,
    )

    for pref in eligible:
        uid = str(pref["user_id"])
        to_email = (pref.get("email_address") or "").strip()
        if send_email_html(to_email, subject, html):
            repo.log_notification(user_id=uid, channel="email", category="DAILY_DIGEST")
            repo.insert_inbox_notification(
                user_id=uid,
                category="DAILY_DIGEST",
                market="idx",
                title=f"IDX Digest Asing + OB/CHoCH ({next_date_label})",
                body=(
                    f"Email digest berisi {len(digest_items)} saham akumulasi asing "
                    f"({', '.join(target_brokers)}) + status OB/CHoCH telah dikirim ke {to_email}."
                ),
            )
            sent_count += 1
            logger.info(
                "Sent IDX Foreign Accumulation + OB/CHoCH email digest (%d stocks) to %s",
                len(digest_items),
                to_email,
            )

    return sent_count


async def dispatch_ob_radar_transition_alert(
    *,
    repo: SupabaseRepo,
    item: Any,
) -> int:
    """
    Sends Telegram alert for OB Radar transitions into `BOUNCE` or `BOUNCE_WITH_CHOCH`,
    separated per timeframe group (`[2H][BOUNCE]`, `[H4][BOUNCE_WITH_CHOCH]`, etc.).
    Dedup/cooldown per `symbol + tf_group + ob_id + stage` is enforced by caller.
    """
    app_url = os.getenv("APP_BASE_URL", "https://joautotradealgo.vercel.app")
    now_utc = datetime.now(timezone.utc)
    prefs_list = repo.fetch_all_user_preferences()
    if not prefs_list:
        return 0

    text = format_ob_radar_telegram_message(item, app_url)
    sent = 0
    for pref in prefs_list:
        uid = str(pref["user_id"])
        tg_enabled = bool(pref.get("telegram_enabled"))
        chat_id = str(pref.get("telegram_chat_id") or "").strip()
        allowed, reason = can_send_telegram_notification(
            category="NEW_SIGNAL",
            score=100.0,
            min_score=0,
            telegram_enabled=tg_enabled,
            chat_id=chat_id,
            now_utc=now_utc,
            quiet_start=pref.get("quiet_hours_start"),
            quiet_end=pref.get("quiet_hours_end"),
            timezone_name=str(pref.get("timezone") or "Asia/Jakarta"),
            bypass_quiet_for_active_trades=bool(pref.get("bypass_quiet_for_active_trades", True)),
            sent_in_last_hour=0,
            max_per_hour=999,
            in_asset_cooldown=False,
        )
        if allowed:
            if await send_telegram_message(chat_id, text, parse_mode="HTML"):
                sent += 1
                repo.log_notification(
                    user_id=uid,
                    channel="telegram",
                    category="SYSTEM",
                    strategy_type="ob_radar",
                    direction=str(item.direction),
                )
        else:
            logger.debug(
                "OB Radar Telegram skipped [%s][%s] %s: %s",
                item.tf_group,
                item.reaction_state,
                item.symbol,
                reason,
            )
    return sent

