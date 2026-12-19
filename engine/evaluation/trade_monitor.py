from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


RUNNING_TRADE_STATUSES = {"OPEN", "HIT_TP1", "HIT_TP2"}


@dataclass(frozen=True)
class ActiveTradeUpdate:
    new_status: str | None
    hit_event: str | None  # HIT_TP1 | HIT_TP2 | HIT_TP3 | HIT_SL
    close_price: float | None
    realized_pnl_pct: float | None
    has_reversal_warning: bool
    reversal_note: str | None


def evaluate_active_trade(
    trade: dict[str, Any],
    *,
    candle_high: float,
    candle_low: float,
    candle_close: float,
    opposite_signal_note: str | None = None,
    confirm_trend: str | None = None,
    structure_broken: bool = False,
    idx_bearish_at_resistance: bool = False,
) -> ActiveTradeUpdate:
    """
    Evaluates a user-locked active trade against live candle high/low.
    NEVER mutates locked Entry/SL/TP values (PRD v1.1 Section 5.6).
    Conservative rule: if SL & TP hit on same candle, SL executes first.
    """
    status = str(trade["status"])
    if status not in RUNNING_TRADE_STATUSES:
        return ActiveTradeUpdate(None, None, None, None, False, None)

    is_long = trade["direction"] == "LONG"
    entry = float(trade["actual_entry_price"])
    sl = float(trade["locked_sl"])
    tp1 = float(trade["locked_tp1"])
    tp2 = float(trade["locked_tp2"])
    tp3 = float(trade["locked_tp3"])

    def _pnl_pct(exit_price: float) -> float:
        raw = ((exit_price - entry) / entry) * 100.0 if is_long else ((entry - exit_price) / entry) * 100.0
        return round(raw, 3)

    sl_hit = (candle_low <= sl) if is_long else (candle_high >= sl)
    tp1_hit = (candle_high >= tp1) if is_long else (candle_low <= tp1)
    tp2_hit = (candle_high >= tp2) if is_long else (candle_low <= tp2)
    tp3_hit = (candle_high >= tp3) if is_long else (candle_low <= tp3)

    if sl_hit:
        return ActiveTradeUpdate("HIT_SL", "HIT_SL", sl, _pnl_pct(sl), False, None)

    new_status: str | None = None
    hit_event: str | None = None
    close_price: float | None = None
    realized_pnl: float | None = None

    if tp3_hit:
        new_status, hit_event, close_price, realized_pnl = "HIT_TP3", "HIT_TP3", tp3, _pnl_pct(tp3)
    elif tp2_hit and status in {"OPEN", "HIT_TP1"}:
        new_status, hit_event = "HIT_TP2", "HIT_TP2"
    elif tp1_hit and status == "OPEN":
        new_status, hit_event = "HIT_TP1", "HIT_TP1"

    # Non-destructive Reversal Warning (Crypto) / Exit Warning (IDX)
    reasons: list[str] = []
    if opposite_signal_note:
        reasons.append(opposite_signal_note)
    if confirm_trend:
        flipped = (is_long and confirm_trend == "DOWN") or (not is_long and confirm_trend == "UP")
        if flipped:
            reasons.append(f"Tren Confirm TF berbalik ({confirm_trend})")
    if structure_broken:
        reasons.append("Struktur S&R entry ditembus pada candle close")
    if trade["market"] == "idx" and idx_bearish_at_resistance:
        reasons.append("Exit Warning: pola bearish kuat di Resistance 1D")

    has_warn = bool(reasons)
    warn_note = "; ".join(reasons) if reasons else None
    return ActiveTradeUpdate(new_status, hit_event, close_price, realized_pnl, has_warn, warn_note)
