from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from engine.notifications.cooldown import can_send_telegram_notification, is_in_quiet_hours
from engine.notifications.email_digest import (
    build_idx_next_day_email_html,
    get_next_idx_trading_date_label,
)
from engine.notifications.telegram_bot import format_signal_telegram_message
from engine.strategies.multi_strategy import SignalDraft
from engine.strategies.risk_manager import TradePlan

WIB = ZoneInfo("Asia/Jakarta")


def test_quiet_hours_overnight_wib() -> None:
    # 23:30 WIB -> inside 23:00-06:00
    t_late = datetime(2026, 12, 19, 23, 30, tzinfo=WIB).astimezone(timezone.utc)
    assert is_in_quiet_hours(t_late, "23:00", "06:00", "Asia/Jakarta") is True

    # 04:15 WIB -> inside 23:00-06:00
    t_early = datetime(2026, 12, 20, 4, 15, tzinfo=WIB).astimezone(timezone.utc)
    assert is_in_quiet_hours(t_early, "23:00", "06:00", "Asia/Jakarta") is True

    # 10:00 WIB -> outside 23:00-06:00
    t_day = datetime(2026, 12, 20, 10, 0, tzinfo=WIB).astimezone(timezone.utc)
    assert is_in_quiet_hours(t_day, "23:00", "06:00", "Asia/Jakarta") is False


def test_telegram_anti_spam_and_active_trade_bypass() -> None:
    t_night = datetime(2026, 12, 19, 23, 30, tzinfo=WIB).astimezone(timezone.utc)
    t_day = datetime(2026, 12, 20, 10, 0, tzinfo=WIB).astimezone(timezone.utc)
    base = dict(
        score=82.0,
        min_score=75,
        telegram_enabled=True,
        chat_id="12345",
        quiet_start="23:00",
        quiet_end="06:00",
        timezone_name="Asia/Jakarta",
        bypass_quiet_for_active_trades=True,
        sent_in_last_hour=2,
        max_per_hour=10,
        in_asset_cooldown=False,
    )

    # New signal blocked during quiet hours
    ok, reason = can_send_telegram_notification(category="NEW_SIGNAL", now_utc=t_night, **base)
    assert ok is False and reason == "quiet_hours"

    # Active Trade bypasses quiet hours
    ok_at, _ = can_send_telegram_notification(category="ACTIVE_TRADE", now_utc=t_night, **base)
    assert ok_at is True

    # Hourly cap enforced for NEW_SIGNAL
    ok_cap, reason_cap = can_send_telegram_notification(
        category="NEW_SIGNAL", now_utc=t_day, **{**base, "sent_in_last_hour": 10}
    )
    assert ok_cap is False and reason_cap == "hourly_cap"

    # Cooldown enforced for NEW_SIGNAL
    ok_cd, reason_cd = can_send_telegram_notification(
        category="NEW_SIGNAL", now_utc=t_day, **{**base, "in_asset_cooldown": True}
    )
    assert ok_cd is False and reason_cd == "asset_cooldown"

    # Allowed during day
    ok_day, _ = can_send_telegram_notification(category="NEW_SIGNAL", now_utc=t_day, **base)
    assert ok_day is True


def test_telegram_format_and_idx_next_day_email_html() -> None:
    draft = SignalDraft(
        market="crypto",
        symbol="SOLUSDT",
        strategy_type="breakout",
        direction="LONG",
        timeframe="1h",
        strategy_version="v1.0.0",
        is_delayed_beta=False,
        confidence_score=84.0,
        tech_score=86.0,
        context_score=76.0,
        plan=TradePlan(143.1, 142.2, 143.1, 139.4, 148.65, 152.35, 157.9, 3.7, 1.5, 2.6, 3.0),
        candle_ts_ms=1797663600000,
        rule_breakdown={"checks": [{"group": "Volume", "label": "Volume Surge 2.1x MA20", "passed": True}]},
        chart_overlays={},
    )
    msg = format_signal_telegram_message(
        draft, "sig-123", "https://joautotradealgo.vercel.app", datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc)
    )
    assert "Skor: 84/100" in msg
    assert "/signal/sig-123" in msg
    assert "bukan rekomendasi investasi" in msg

    # Next trading date skips weekend + Monday holiday
    fri = datetime(2026, 12, 18, 18, 0, tzinfo=WIB)
    label = get_next_idx_trading_date_label(fri, holiday_dates={"2026-12-21"})
    assert "22 Dec 2026" in label

    subj, html = build_idx_next_day_email_html(
        signals=[
            {
                "id": "idx-1",
                "strategy_type": "swing",
                "confidence_score": 81,
                "tech_score": 84,
                "context_score": 76,
                "entry_min": 9400,
                "entry_max": 9500,
                "stop_loss": 9100,
                "tp1": 10100,
                "tp2": 10500,
                "tp3": 11100,
                "assets": {"base_code": "BBCA"},
                "rule_breakdown": {"checks": [{"label": "Breakout Resistance", "passed": True}]},
            }
        ],
        next_trading_date=label,
        app_base_url="https://joautotradealgo.vercel.app",
    )
    assert "IDX Next-Day Buy Plan" in subj
    assert "BBCA" in html
    assert "/idx-plan" in html
    assert "bukan rekomendasi investasi" in html


def test_signal_outcome_event_and_telegram_min_score_filter(monkeypatch) -> None:
    import asyncio
    from engine.notifications import dispatcher
    from engine.notifications.telegram_bot import format_signal_outcome_telegram_message

    assert dispatcher.extract_signal_outcome_event({"outcome": "SL"}) == "SL"
    assert dispatcher.extract_signal_outcome_event({"outcome": "TP1_BE"}) == "TP1_BE"
    assert dispatcher.extract_signal_outcome_event({"outcome": "TP2_BE"}) == "TP2_BE"
    assert dispatcher.extract_signal_outcome_event({"outcome": "TP3", "tp3_hit_at": "x"}) == "TP3"
    assert dispatcher.extract_signal_outcome_event({"tp1_hit_at": "x"}) == "TP1"
    assert dispatcher.extract_signal_outcome_event({"tp2_hit_at": "x"}) == "TP2"
    assert dispatcher.extract_signal_outcome_event({"outcome": "OPEN"}) is None
    assert dispatcher.extract_signal_outcome_event({"outcome": "NO_FILL"}) is None
    assert dispatcher.extract_signal_outcome_event({"highest_r_reached": 0.5}) is None

    msg = format_signal_outcome_telegram_message(
        market="crypto",
        symbol="BTCUSDT",
        strategy_type="breakout",
        direction="LONG",
        timeframe="1h",
        score=82.0,
        event="TP1_BE",
        price=100.0,
        signal_id="sig-999",
        app_base_url="https://joautotradealgo.vercel.app",
        realized_r=0.45,
    )
    assert "BEP SETELAH TP1" in msg
    assert "Skor: 82/100" in msg
    assert "+0.45R" in msg
    assert "/signal/sig-999" in msg
    assert "bukan rekomendasi investasi" in msg

    inbox_calls: list[dict] = []
    tg_calls: list[tuple[str, str]] = []
    log_calls: list[dict] = []

    class _FakeRepo:
        def fetch_all_user_preferences(self):
            return [
                {
                    "user_id": "u1",
                    "telegram_enabled": True,
                    "telegram_chat_id": "12345",
                    "telegram_min_score": 75,
                    "quiet_hours_start": None,
                    "quiet_hours_end": None,
                    "timezone": "Asia/Jakarta",
                }
            ]

        def fetch_user_alert_rule(self, user_id, market, strategy_type):
            return None

        def insert_inbox_notification(self, **kwargs):
            inbox_calls.append(kwargs)

        def log_notification(self, **kwargs):
            log_calls.append(kwargs)

    async def _fake_send(chat_id: str, text: str) -> bool:
        tg_calls.append((chat_id, text))
        return True

    monkeypatch.setattr(dispatcher, "send_telegram_message", _fake_send)

    # Score 70 (< 75 min_score): goes to App Inbox, NOT Telegram
    sig_low = {
        "id": "sig-low",
        "asset_id": "a1",
        "market": "crypto",
        "strategy_type": "intraday",
        "direction": "LONG",
        "timeframe": "15m",
        "confidence_score": 70.0,
        "assets": {"symbol": "ETHUSDT", "base_code": "ETH"},
    }
    asyncio.run(
        dispatcher.dispatch_signal_outcome_notifications(
            repo=_FakeRepo(),  # type: ignore[arg-type]
            signal=sig_low,
            event="SL",
            price=2900.0,
            realized_r=-1.02,
        )
    )
    assert len(inbox_calls) == 1
    assert len(tg_calls) == 0

    # Score 80 (>= 75 min_score): goes to BOTH App Inbox and Telegram
    sig_high = {**sig_low, "id": "sig-high", "confidence_score": 80.0}
    asyncio.run(
        dispatcher.dispatch_signal_outcome_notifications(
            repo=_FakeRepo(),  # type: ignore[arg-type]
            signal=sig_high,
            event="TP1",
            price=3100.0,
            realized_r=None,
        )
    )
    assert len(inbox_calls) == 2
    assert len(tg_calls) == 1
    assert "TP1 TERCAPAI" in tg_calls[0][1]
    assert len(log_calls) == 1

