from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo


def _parse_hhmm(raw: str | None, default: time) -> time:
    if not raw:
        return default
    parts = str(raw).strip().split(":")
    try:
        return time(int(parts[0]), int(parts[1]))
    except (ValueError, IndexError):
        return default


def is_in_quiet_hours(
    now_utc: datetime,
    quiet_start: str | None,
    quiet_end: str | None,
    timezone_name: str = "Asia/Jakarta",
) -> bool:
    """Checks whether `now_utc` falls inside user's quiet hours (supports overnight ranges like 23:00-06:00)."""
    if not quiet_start or not quiet_end:
        return False
    tz = ZoneInfo(timezone_name or "Asia/Jakarta")
    local_t = now_utc.astimezone(tz).time()
    start_t = _parse_hhmm(quiet_start, time(23, 0))
    end_t = _parse_hhmm(quiet_end, time(6, 0))
    if start_t == end_t:
        return False
    if start_t < end_t:
        return start_t <= local_t < end_t
    # Overnight window (e.g. 23:00 -> 06:00)
    return local_t >= start_t or local_t < end_t


def can_send_telegram_notification(
    *,
    category: str,  # "NEW_SIGNAL" | "ACTIVE_TRADE"
    score: float,
    min_score: int,
    telegram_enabled: bool,
    chat_id: str | None,
    now_utc: datetime,
    quiet_start: str | None,
    quiet_end: str | None,
    timezone_name: str,
    bypass_quiet_for_active_trades: bool,
    sent_in_last_hour: int,
    max_per_hour: int,
    in_asset_cooldown: bool,
) -> tuple[bool, str]:
    """Deterministic anti-spam guard per PRD v1.1 Section 6.2."""
    if not telegram_enabled or not chat_id:
        return False, "telegram_disabled"

    in_quiet = is_in_quiet_hours(now_utc, quiet_start, quiet_end, timezone_name)

    if category == "ACTIVE_TRADE":
        if in_quiet and not bypass_quiet_for_active_trades:
            return False, "quiet_hours"
        return True, "ok"

    # NEW_SIGNAL rules
    if score < min_score:
        return False, "below_min_score"
    if in_quiet:
        return False, "quiet_hours"
    if in_asset_cooldown:
        return False, "asset_cooldown"
    if sent_in_last_hour >= max_per_hour:
        return False, "hourly_cap"
    return True, "ok"
