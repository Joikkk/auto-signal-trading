from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from engine.indicators.sr_detector import SRZone


def get_idx_tick_size(price: float) -> float:
    """Official BEI (IDX) fraksi harga per PRD v1.1 Section 5.5."""
    if price < 200:
        return 1.0
    if price < 500:
        return 2.0
    if price < 2000:
        return 5.0
    if price < 5000:
        return 10.0
    return 25.0


def round_to_tick(price: float, tick: float, mode: str) -> float:
    """Conservatively rounds `price` up or down to `tick` without floating drift."""
    if tick <= 0:
        return price
    steps = price / tick
    rounded_steps = math.ceil(steps - 1e-12) if mode == "up" else math.floor(steps + 1e-12)
    decimals = max(0, -int(math.floor(math.log10(tick)))) if tick < 1 else 0
    return round(rounded_steps * tick, decimals + 2)


def round_market_price(price: float, market: str, mode: str, tick_size: float | None = None) -> float:
    if market == "idx":
        tick = get_idx_tick_size(price)
        return float(round_to_tick(price, tick, mode))
    if tick_size and tick_size > 0:
        return round_to_tick(price, tick_size, mode)
    return round(price, 8)


@dataclass(frozen=True)
class TradePlan:
    signal_close_price: float
    entry_min: float
    entry_max: float
    stop_loss: float
    tp1: float
    tp2: float
    tp3: float
    risk_r: float
    initial_rr: float
    sl_distance_pct: float
    headroom_r: float
    headroom_known: bool = True


def build_trade_plan(
    *,
    market: str,
    direction: str,
    close_price: float,
    atr_value: float,
    swing_level: float,
    strategy_cfg: dict[str, Any],
    general_cfg: dict[str, Any],
    major_zones: list[SRZone] | None = None,
    tick_size: float | None = None,
) -> TradePlan | None:
    """
    Computes conservative Entry Zone, structural SL, and TP1-TP3 per PRD v1.1 Section 5.5.
    Returns None (signal rejected) if structural SL is outside strategy bounds,
    Major S&R blocks TP1, or post-rounding checks fail.
    """
    if close_price <= 0 or atr_value <= 0:
        return None

    entry_mult = float(general_cfg.get("entry_zone_atr_mult", 0.25))
    sl_buf_mult = float(general_cfg.get("sl_buffer_atr_mult", 0.50))
    tp_mults = general_cfg.get("tp_multipliers", {"tp1": 1.5, "tp2": 2.5, "tp3": 4.0})
    min_rr_tp1 = float(general_cfg.get("min_rr_tp1", 1.5))
    min_sl_ticks = int(general_cfg.get("min_sl_ticks", 2))
    sl_min_pct = float(strategy_cfg["sl_pct_min"])
    sl_max_pct = float(strategy_cfg["sl_pct_max"])
    zones = major_zones or []

    if direction == "LONG":
        raw_e_min = close_price - entry_mult * atr_value
        raw_e_max = close_price
        raw_sl = swing_level - sl_buf_mult * atr_value
        if raw_sl >= raw_e_min or raw_sl <= 0:
            return None

        # Conservative rounding (PRD 5.5)
        e_min = round_market_price(raw_e_min, market, "up", tick_size)
        e_max = round_market_price(raw_e_max, market, "down", tick_size)
        if e_min > e_max:
            e_min = e_max
        sl = round_market_price(raw_sl, market, "down", tick_size)

        r_unit = e_max - sl
        if r_unit <= 0:
            return None
        sl_pct = (r_unit / e_max) * 100.0
        if not (sl_min_pct <= sl_pct <= sl_max_pct):
            return None

        eff_tick = get_idx_tick_size(sl) if market == "idx" else (tick_size or 0.0)
        if eff_tick > 0 and r_unit < min_sl_ticks * eff_tick - 1e-12:
            return None

        raw_tp1 = e_max + float(tp_mults["tp1"]) * r_unit
        raw_tp2 = e_max + float(tp_mults["tp2"]) * r_unit
        raw_tp3 = e_max + float(tp_mults["tp3"]) * r_unit

        # B3: Check opposing Major Resistance above E_max OR containing E_max
        opposing = sorted(
            [
                z
                for z in zones
                if z.is_major
                and z.kind == "RESISTANCE"
                and (z.low > e_max or (z.low <= e_max < z.high))
            ],
            key=lambda z: z.low,
        )
        headroom_r = float("inf")
        headroom_known = bool(opposing)
        if opposing:
            nearest_res = opposing[0].low
            headroom_r = (nearest_res - e_max) / r_unit
            if nearest_res < raw_tp1:
                return None  # Major Resistance blocks path to TP1 (or price inside zone)
            if raw_tp1 < nearest_res < raw_tp2:
                raw_tp2 = nearest_res

        tp1 = round_market_price(raw_tp1, market, "down", tick_size)
        tp2 = round_market_price(raw_tp2, market, "down", tick_size)
        tp3 = round_market_price(raw_tp3, market, "down", tick_size)
        initial_rr = (tp1 - e_max) / r_unit
        tp1_tick = get_idx_tick_size(tp1) if market == "idx" else (tick_size or 0.0)
        rr_tol = (tp1_tick / r_unit) if tp1_tick > 0 else 0.0
        if initial_rr < min_rr_tp1 - rr_tol - 1e-9 or not (tp1 < tp2 < tp3):
            return None

    else:  # SHORT
        raw_e_min = close_price
        raw_e_max = close_price + entry_mult * atr_value
        raw_sl = swing_level + sl_buf_mult * atr_value
        if raw_sl <= raw_e_max:
            return None

        e_min = round_market_price(raw_e_min, market, "up", tick_size)
        e_max = round_market_price(raw_e_max, market, "down", tick_size)
        if e_min > e_max:
            e_max = e_min
        sl = round_market_price(raw_sl, market, "up", tick_size)

        r_unit = sl - e_min
        if r_unit <= 0:
            return None
        sl_pct = (r_unit / e_min) * 100.0
        if not (sl_min_pct <= sl_pct <= sl_max_pct):
            return None

        eff_tick = tick_size or 0.0
        if eff_tick > 0 and r_unit < min_sl_ticks * eff_tick - 1e-12:
            return None

        raw_tp1 = e_min - float(tp_mults["tp1"]) * r_unit
        raw_tp2 = e_min - float(tp_mults["tp2"]) * r_unit
        raw_tp3 = e_min - float(tp_mults["tp3"]) * r_unit
        if raw_tp3 <= 0:
            return None

        # B3: Check opposing Major Support below E_min OR containing E_min
        opposing = sorted(
            [
                z
                for z in zones
                if z.is_major
                and z.kind == "SUPPORT"
                and (z.high < e_min or (z.low < e_min <= z.high))
            ],
            key=lambda z: z.high,
            reverse=True,
        )
        headroom_r = float("inf")
        headroom_known = bool(opposing)
        if opposing:
            nearest_sup = opposing[0].high
            headroom_r = (e_min - nearest_sup) / r_unit
            if nearest_sup > raw_tp1:
                return None  # Major Support blocks path to TP1 (or price inside zone)
            if raw_tp2 < nearest_sup < raw_tp1:
                raw_tp2 = nearest_sup

        tp1 = round_market_price(raw_tp1, market, "up", tick_size)
        tp2 = round_market_price(raw_tp2, market, "up", tick_size)
        tp3 = round_market_price(raw_tp3, market, "up", tick_size)
        initial_rr = (e_min - tp1) / r_unit
        tp1_tick = tick_size or 0.0
        rr_tol = (tp1_tick / r_unit) if tp1_tick > 0 else 0.0
        if initial_rr < min_rr_tp1 - rr_tol - 1e-9 or not (tp3 < tp2 < tp1):
            return None

    return TradePlan(
        signal_close_price=close_price,
        entry_min=e_min,
        entry_max=e_max,
        stop_loss=sl,
        tp1=tp1,
        tp2=tp2,
        tp3=tp3,
        risk_r=round(r_unit, 8),
        initial_rr=round(initial_rr, 3),
        sl_distance_pct=round(sl_pct, 3),
        headroom_r=round(headroom_r, 3) if math.isfinite(headroom_r) else 99.0,
        headroom_known=headroom_known,
    )
