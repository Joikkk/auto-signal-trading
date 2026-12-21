from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

WIB = ZoneInfo("Asia/Jakarta")


LIMIT_ENTRY_STYLES = frozenset({"limit_watch", "zone_limit"})


def entry_style_of(rule_breakdown: Any) -> str | None:
    """Returns rule_breakdown['plan']['entry_style'] when present (v1.1 drafts / signal rows)."""
    if not isinstance(rule_breakdown, dict):
        return None
    plan = rule_breakdown.get("plan")
    if isinstance(plan, dict) and plan.get("entry_style"):
        return str(plan["entry_style"])
    return None


def effective_missed_ratio(entry_style: str | None, params: dict[str, Any]) -> float:
    """
    MISSED level as a fraction of the way from entry to TP1.

    Market-style entries keep `general.missed_progress_ratio` (0.45). Limit / Watch Zone entries
    are published while price is still ABOVE the zone (up to `watch_zone_max_dist_atr`), so the
    0.45 rule marked ~9 of 10 of them MISSED at birth. With `entry.watch_zone_missed_at_tp1`
    (default true) a resting limit order is only MISSED when price reaches TP1 before filling.
    """
    base = float(params.get("general", {}).get("missed_progress_ratio", 0.45))
    if entry_style in LIMIT_ENTRY_STYLES and bool(params.get("entry", {}).get("watch_zone_missed_at_tp1", True)):
        return 1.0
    return base


@dataclass(frozen=True)
class ValidityResult:
    status: str  # IDEAL | LATE | MISSED | INVALIDATED | EXPIRED
    live_rr: float
    price_deviation_pct: float
    near_sl_warning: bool


def evaluate_signal_validity(
    *,
    direction: str,
    entry_min: float,
    entry_max: float,
    stop_loss: float,
    tp1: float,
    current_price: float,
    candle_high: float,
    candle_low: float,
    now: datetime,
    expires_at: datetime,
    missed_ratio: float = 0.45,
    near_sl_ratio: float = 0.35,
) -> ValidityResult:
    """
    Deterministic Signal Entry Validity state machine per PRD v1.1 Section 5.6.
    Evaluated in strict priority order: INVALIDATED -> MISSED -> EXPIRED -> IDEAL -> LATE.
    Uses candle high/low for SL & MISSED touch checks so wicks are never missed.
    """
    is_long = direction == "LONG"

    if is_long:
        missed_level = entry_max + missed_ratio * (tp1 - entry_max)
        near_sl_level = stop_loss + near_sl_ratio * (entry_min - stop_loss)
        denom = current_price - stop_loss
        live_rr = round((tp1 - current_price) / denom, 3) if denom > 0 else 0.0
        dev_pct = (
            round(((current_price - entry_max) / entry_max) * 100.0, 3)
            if current_price > entry_max
            else (
                round(((current_price - entry_min) / entry_min) * 100.0, 3)
                if current_price < entry_min
                else 0.0
            )
        )

        # 1. INVALIDATED
        if candle_low <= stop_loss or current_price <= stop_loss:
            return ValidityResult("INVALIDATED", 0.0, dev_pct, False)
        # 2. MISSED (includes touching TP1)
        if candle_high >= missed_level or current_price >= missed_level:
            return ValidityResult("MISSED", live_rr, dev_pct, False)
        # 3. EXPIRED
        if now > expires_at:
            return ValidityResult("EXPIRED", live_rr, dev_pct, False)
        # 4 & 6. IDEAL (with optional Near-SL warning flag)
        if current_price <= entry_max:
            near_sl = current_price <= near_sl_level
            return ValidityResult("IDEAL", live_rr, dev_pct, near_sl)
        # 5. LATE / CHASING
        return ValidityResult("LATE", live_rr, dev_pct, False)

    # SHORT (symmetric)
    missed_level = entry_min - missed_ratio * (entry_min - tp1)
    near_sl_level = stop_loss - near_sl_ratio * (stop_loss - entry_max)
    denom = stop_loss - current_price
    live_rr = round((current_price - tp1) / denom, 3) if denom > 0 else 0.0
    dev_pct = (
        round(((entry_min - current_price) / entry_min) * 100.0, 3)
        if current_price < entry_min
        else (
            round(((entry_max - current_price) / entry_max) * 100.0, 3)
            if current_price > entry_max
            else 0.0
        )
    )

    if candle_high >= stop_loss or current_price >= stop_loss:
        return ValidityResult("INVALIDATED", 0.0, dev_pct, False)
    if candle_low <= missed_level or current_price <= missed_level:
        return ValidityResult("MISSED", live_rr, dev_pct, False)
    if now > expires_at:
        return ValidityResult("EXPIRED", live_rr, dev_pct, False)
    if current_price >= entry_min:
        near_sl = current_price >= near_sl_level
        return ValidityResult("IDEAL", live_rr, dev_pct, near_sl)
    return ValidityResult("LATE", live_rr, dev_pct, False)


def add_idx_trading_days(
    start: datetime, trading_days: int, holiday_dates: set[str] | None = None
) -> datetime:
    """Advances `start` by `trading_days` BEI trading days (skips Sat/Sun & holidays)."""
    holidays = holiday_dates or set()
    cur = start.astimezone(WIB)
    remaining = max(0, trading_days)
    while remaining > 0:
        cur += timedelta(days=1)
        if cur.weekday() < 5 and cur.strftime("%Y-%m-%d") not in holidays:
            remaining -= 1
    return cur


def compute_signal_deadlines(
    *,
    market: str,
    strategy_type: str,
    created_at: datetime,
    strategy_cfg: dict[str, Any],
    holiday_dates: set[str] | None = None,
) -> tuple[datetime, datetime | None]:
    """
    Returns `(expires_at, max_hold_until)` per PRD v1.1 Lampiran A.6.
    `max_hold_until` is None when the strategy has `disable_timeout: true` (swing since dev.3):
    the trade runs until SL or the final TP, never TIMEOUT.
    """
    no_timeout = bool(strategy_cfg.get("disable_timeout", False))
    if market == "crypto":
        ttl_min = int(strategy_cfg.get("ttl_minutes_crypto", 120))
        expires_at = created_at + timedelta(minutes=ttl_min)
        if no_timeout:
            return expires_at, None
        if "max_hold_days_crypto" in strategy_cfg:
            max_hold = created_at + timedelta(days=int(strategy_cfg["max_hold_days_crypto"]))
        else:
            max_hold = created_at + timedelta(hours=int(strategy_cfg.get("max_hold_hours_crypto", 24)))
        return expires_at, max_hold

    # IDX
    if "ttl_trading_days_idx" in strategy_cfg:
        exp_day = add_idx_trading_days(created_at, int(strategy_cfg["ttl_trading_days_idx"]), holiday_dates)
        expires_at = exp_day.replace(hour=16, minute=0, second=0, microsecond=0)
    elif "ttl_trading_hours_idx" in strategy_cfg:
        expires_at = created_at + timedelta(hours=int(strategy_cfg["ttl_trading_hours_idx"]))
    else:
        expires_at = created_at + timedelta(minutes=int(strategy_cfg.get("ttl_minutes_idx", 30)))

    if no_timeout:
        return expires_at, None
    if "max_hold_trading_days_idx" in strategy_cfg:
        hold_day = add_idx_trading_days(created_at, int(strategy_cfg["max_hold_trading_days_idx"]), holiday_dates)
        max_hold = hold_day.replace(hour=16, minute=0, second=0, microsecond=0)
    elif strategy_cfg.get("max_hold_same_day_idx"):
        max_hold = created_at.astimezone(WIB).replace(hour=16, minute=0, second=0, microsecond=0)
    else:
        max_hold = created_at + timedelta(hours=int(strategy_cfg.get("max_hold_hours_idx", 4)))

    return expires_at, max_hold
