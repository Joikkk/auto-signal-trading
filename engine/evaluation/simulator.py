from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from engine.providers.base import Candle
from engine.strategies.risk_manager import get_idx_tick_size


@dataclass(frozen=True)
class TradeOutcome:
    outcome: str  # NO_FILL | SL | TP1_BE | TP2_BE | TP3 | TIMEOUT | OPEN (data ended before an exit)
    fill_price: float | None
    filled_ts_ms: int | None
    exit_ts_ms: int | None
    highest_r_reached: float
    gross_r: float
    fees_r: float
    realized_r: float
    lowest_r_reached: float = 0.0
    r_plan: float = 0.0
    tp1_hit: bool = False


def compute_round_trip_fees_r(
    *,
    market: str,
    fill_price: float,
    r_unit: float,
    fees_cfg: dict[str, Any] | None = None,
) -> float:
    """Computes transaction + slippage cost expressed in R per PRD v1.1 Lampiran A.6."""
    if r_unit <= 0 or fill_price <= 0:
        return 0.0
    cfg = fees_cfg or {}
    if market == "crypto":
        per_side_pct = float(cfg.get("crypto_perp_taker_pct", 0.05)) + float(
            cfg.get("crypto_slippage_pct", 0.02)
        )
        total_cost = fill_price * (2.0 * per_side_pct / 100.0)
        return round(total_cost / r_unit, 4)

    buy_pct = float(cfg.get("idx_buy_fee_pct", 0.15))
    sell_pct = float(cfg.get("idx_sell_fee_pct", 0.25))
    slip_ticks = int(cfg.get("idx_slippage_ticks", 1))
    tick = get_idx_tick_size(fill_price)
    total_cost = fill_price * ((buy_pct + sell_pct) / 100.0) + (2.0 * slip_ticks * tick)
    return round(total_cost / r_unit, 4)


def compute_after_tp1_sl(
    *,
    mode: str,
    direction: str,
    fill_price: float,
    initial_sl: float,
    r_plan: float,
    structure_pivot: float | None = None,
) -> float:
    """R4: Computes active SL after TP1 is reached (breakeven | minus_half_r | structure | none)."""
    is_long = direction == "LONG"
    if mode == "none":
        return initial_sl
    if mode == "minus_half_r":
        cand = (fill_price - 0.5 * r_plan) if is_long else (fill_price + 0.5 * r_plan)
        return max(initial_sl, cand) if is_long else min(initial_sl, cand)
    if mode == "structure":
        if structure_pivot is None:
            return initial_sl
        return max(initial_sl, structure_pivot) if is_long else min(initial_sl, structure_pivot)
    return fill_price


def simulate_signal_outcome(
    *,
    market: str,
    direction: str,
    entry_min: float,
    entry_max: float,
    stop_loss: float,
    tp1: float,
    tp2: float,
    tp3: float,
    future_candles: list[Candle],
    ttl_bars: int,
    max_hold_bars: int | None = None,
    missed_ratio: float = 0.45,
    fees_cfg: dict[str, Any] | None = None,
    apply_fees: bool = True,
    after_tp1: str = "breakeven",
    be_trigger_r: float | None = None,
) -> TradeOutcome:
    """
    `be_trigger_r` (research variant, default off): once price has moved this many R in favour
    (bar high/low) before TP1, the stop moves to the fill price from the NEXT bar on. A stop-out
    there is labelled "BE_EARLY".

    Shared forward-test & backtest trade simulator implementing PRD v1.1 Section 5.7:
    - Fill within `ttl_bars` before SL or MISSED boundary.
    - Staged 1/3 exits at TP1, TP2, TP3; SL moves to break-even (`fill_price`) after TP1.
    - Conservative same-candle rule: SL hit before TP.
    - Max holding timeout closes remaining legs at last bar close.
    """
    is_long = direction == "LONG"
    missed_level = (
        entry_max + missed_ratio * (tp1 - entry_max)
        if is_long
        else entry_min - missed_ratio * (entry_min - tp1)
    )

    fill_price: float | None = None
    fill_idx: int | None = None
    filled_ts_ms: int | None = None

    # Phase 1: Wait for Entry Zone fill within ttl_bars
    for i, c in enumerate(future_candles[:ttl_bars]):
        if is_long:
            if c.low <= stop_loss and c.open > entry_max:
                return TradeOutcome("NO_FILL", None, None, c.ts_ms, 0.0, 0.0, 0.0, 0.0)
            if c.open <= entry_max and c.open > stop_loss:
                fill_price = c.open
            elif c.low <= entry_max and c.open > entry_max:
                # If candle also hits MISSED before dipping, still treat conservatively
                if c.high >= missed_level and c.close > entry_max:
                    return TradeOutcome("NO_FILL", None, None, c.ts_ms, 0.0, 0.0, 0.0, 0.0)
                fill_price = entry_max
            elif c.high >= missed_level:
                return TradeOutcome("NO_FILL", None, None, c.ts_ms, 0.0, 0.0, 0.0, 0.0)
        else:
            if c.high >= stop_loss and c.open < entry_min:
                return TradeOutcome("NO_FILL", None, None, c.ts_ms, 0.0, 0.0, 0.0, 0.0)
            if c.open >= entry_min and c.open < stop_loss:
                fill_price = c.open
            elif c.high >= entry_min and c.open < entry_min:
                if c.low <= missed_level and c.close < entry_min:
                    return TradeOutcome("NO_FILL", None, None, c.ts_ms, 0.0, 0.0, 0.0, 0.0)
                fill_price = entry_min
            elif c.low <= missed_level:
                return TradeOutcome("NO_FILL", None, None, c.ts_ms, 0.0, 0.0, 0.0, 0.0)

        if fill_price is not None:
            fill_idx = i
            filled_ts_ms = c.ts_ms
            break

    if fill_price is None or fill_idx is None:
        return TradeOutcome("NO_FILL", None, None, None, 0.0, 0.0, 0.0, 0.0)

    r_plan = (entry_max - stop_loss) if is_long else (stop_loss - entry_min)
    if r_plan <= 0:
        return TradeOutcome("NO_FILL", None, None, filled_ts_ms, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

    # Phase 2: Manage staged 1/3 exits from fill bar up to max_hold_bars (M3: normalized by R_plan + MAE)
    active_sl = stop_loss
    tp1_hit = False
    tp2_hit = False
    realized_legs_r = 0.0
    remaining_legs = 3
    highest_r = 0.0
    lowest_r = 0.0
    exit_ts = filled_ts_ms
    be_armed = False

    hold_slice = (
        future_candles[fill_idx : fill_idx + max_hold_bars]
        if max_hold_bars is not None
        else future_candles[fill_idx:]
    )
    for bar_offset, c in enumerate(hold_slice):
        exit_ts = c.ts_ms
        fav_r = ((c.high - fill_price) / r_plan) if is_long else ((fill_price - c.low) / r_plan)
        adv_r = ((c.low - fill_price) / r_plan) if is_long else ((fill_price - c.high) / r_plan)
        highest_r = max(highest_r, fav_r)
        lowest_r = min(lowest_r, adv_r)

        sl_touched = (c.low <= active_sl) if is_long else (c.high >= active_sl)
        tp1_touched = (c.high >= tp1) if is_long else (c.low <= tp1)
        tp2_touched = (c.high >= tp2) if is_long else (c.low <= tp2)
        tp3_touched = (c.high >= tp3) if is_long else (c.low <= tp3)

        # Conservative rule: if SL & TP hit on same bar, SL executes first
        if sl_touched:
            leg_r = ((active_sl - fill_price) / r_plan) if is_long else ((fill_price - active_sl) / r_plan)
            gross_r = realized_legs_r + (remaining_legs / 3.0) * leg_r
            outcome = "TP2_BE" if tp2_hit else ("TP1_BE" if tp1_hit else ("BE_EARLY" if be_armed else "SL"))
            fees_r = compute_round_trip_fees_r(market=market, fill_price=fill_price, r_unit=r_plan, fees_cfg=fees_cfg) if apply_fees else 0.0
            return TradeOutcome(
                outcome,
                fill_price,
                filled_ts_ms,
                exit_ts,
                round(highest_r, 3),
                round(gross_r, 4),
                fees_r,
                round(gross_r - fees_r, 4),
                round(lowest_r, 3),
                round(r_plan, 8),
                tp1_hit,
            )

        if not tp1_hit and tp1_touched:
            tp1_hit = True
            leg_r = ((tp1 - fill_price) / r_plan) if is_long else ((fill_price - tp1) / r_plan)
            realized_legs_r += leg_r / 3.0
            remaining_legs -= 1
            active_sl = compute_after_tp1_sl(
                mode=after_tp1,
                direction=direction,
                fill_price=fill_price,
                initial_sl=stop_loss,
                r_plan=r_plan,
            )

        if tp1_hit and after_tp1 == "structure" and bar_offset >= 6:
            # Confirmed Exec pivot (N=3) at index bar_offset - 3
            p_i = bar_offset - 3
            window_slice = hold_slice[p_i - 3 : p_i + 4]
            if is_long:
                if hold_slice[p_i].low == min(x.low for x in window_slice):
                    active_sl = max(active_sl, hold_slice[p_i].low)
            else:
                if hold_slice[p_i].high == max(x.high for x in window_slice):
                    active_sl = min(active_sl, hold_slice[p_i].high)

        if tp1_hit and not tp2_hit and tp2_touched:
            tp2_hit = True
            leg_r = ((tp2 - fill_price) / r_plan) if is_long else ((fill_price - tp2) / r_plan)
            realized_legs_r += leg_r / 3.0
            remaining_legs -= 1

        if (
            be_trigger_r is not None
            and not tp1_hit
            and not be_armed
            and highest_r >= be_trigger_r
        ):
            be_armed = True
            active_sl = max(active_sl, fill_price) if is_long else min(active_sl, fill_price)

        if tp2_hit and tp3_touched:
            leg_r = ((tp3 - fill_price) / r_plan) if is_long else ((fill_price - tp3) / r_plan)
            gross_r = realized_legs_r + leg_r / 3.0
            fees_r = compute_round_trip_fees_r(market=market, fill_price=fill_price, r_unit=r_plan, fees_cfg=fees_cfg) if apply_fees else 0.0
            return TradeOutcome(
                "TP3",
                fill_price,
                filled_ts_ms,
                exit_ts,
                round(highest_r, 3),
                round(gross_r, 4),
                fees_r,
                round(gross_r - fees_r, 4),
                round(lowest_r, 3),
                round(r_plan, 8),
                True,
            )

    # Max holding timeout: close remaining legs at last bar close (M2 + M3).
    # If the candles ran out BEFORE the hold limit (or there is no limit: disable_timeout), the trade
    # is still running -> "OPEN", marked to market at the last close (not a real TIMEOUT).
    timed_out = max_hold_bars is not None and len(hold_slice) >= max_hold_bars
    last_close = hold_slice[-1].close
    rem_r = ((last_close - fill_price) / r_plan) if is_long else ((fill_price - last_close) / r_plan)
    gross_r = realized_legs_r + (remaining_legs / 3.0) * rem_r
    fees_r = compute_round_trip_fees_r(market=market, fill_price=fill_price, r_unit=r_plan, fees_cfg=fees_cfg) if apply_fees else 0.0
    return TradeOutcome(
        "TIMEOUT" if timed_out else "OPEN",
        fill_price,
        filled_ts_ms,
        exit_ts,
        round(highest_r, 3),
        round(gross_r, 4),
        fees_r,
        round(gross_r - fees_r, 4),
        round(lowest_r, 3),
        round(r_plan, 8),
        tp1_hit,
    )


def summarize_outcomes(outcomes: list[TradeOutcome]) -> dict[str, float | int]:
    total = len(outcomes)
    filled = [o for o in outcomes if o.outcome != "NO_FILL"]
    n_filled = len(filled)
    if n_filled == 0:
        return {
            "total_signals": total,
            "filled_signals": 0,
            "fill_rate_pct": 0.0,
            "win_rate_pct": 0.0,
            "profit_factor": 0.0,
            "expectancy_r": 0.0,
            "total_r": 0.0,
            "max_drawdown_r": 0.0,
            "sharpe": 0.0,
        }

    rs = [o.realized_r for o in filled]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    for r in rs:
        cum += r
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)

    mean_r = sum(rs) / n_filled
    var_r = sum((r - mean_r) ** 2 for r in rs) / max(n_filled - 1, 1)
    std_r = math.sqrt(var_r)
    sharpe = (mean_r / std_r) * math.sqrt(n_filled) if std_r > 0 else 0.0

    return {
        "total_signals": total,
        "filled_signals": n_filled,
        "fill_rate_pct": round((n_filled / total) * 100.0, 2) if total else 0.0,
        "win_rate_pct": round((len(wins) / n_filled) * 100.0, 2),
        "profit_factor": round(pf, 3),
        "expectancy_r": round(mean_r, 4),
        "total_r": round(cum, 3),
        "max_drawdown_r": round(max_dd, 3),
        "sharpe": round(sharpe, 3),
    }
