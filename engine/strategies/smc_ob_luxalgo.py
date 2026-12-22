"""
SMC Order Block V2 (LuxAlgo Structure + OB Engine) for A/B Testing vs Baseline V1.

Ported from user-supplied `SMC Lux Algo.txt` (Smart Money Concepts [LuxAlgo], CC BY-NC-SA 4.0,
personal non-commercial research):
  - Market Structure (`leg`, `getCurrentStructure`, `displayStructure`):
      * Swing Structure (size = 50) & Internal Structure (size = 5)
      * BOS & CHoCH on close crossover/crossunder of uncrossed pivot level
      * HTF: Swing & Internal BOS aligned with EMA 50/200
      * LTF: Internal CHoCH (size = 5) for Track B + LuxAlgo LTF swing levels for SL
  - Order Block (`storeOrdeBlock` + Volatility Filter):
      * atrMeasure = Wilder ATR(200); highVolatilityBar = (high - low) >= 2 * atrMeasure
      * parsedHigh / parsedLow swap on high-volatility bars
      * Bearish OB = argmax(parsedHigh) in [pivot.barIndex, bos_idx)
      * Bullish OB = argmin(parsedLow)  in [pivot.barIndex, bos_idx)
      * Mandatory 3-candle FVG confirmation in the impulse leg (consistent with Baseline V1)
      * Mitigation = CLOSE only (HTF body close passes outer edge; wicks do NOT invalidate)
  - Ignored LuxAlgo features: Color Candles / showTrendInput, EQH/EQL, MTF levels, Premium/Discount.

All other strategy rules (EMA 50/200 hard filter, EMA 21 NORMAL/CAUTION flag, 3 TF pairs,
LTF refinement + 50% HTF fallback, max 2 re-entries, anti-retest same LTF OB, Track A Engulfing +
abnormal-candle Fib 50% limit, TTL 15 LTF bars, 0 spread + standard fees, 16-combo SL/TP matrix)
are kept IDENTICAL to Baseline V1 (`engine/strategies/smc_ob.py`).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from engine.strategies.smc_ob import (
    SL_MODES,
    TF_DURATION_MS,
    TF_PAIRS,
    TP_MODES,
    TRACKS,
    RefinedZone,
    SmcSetupEvent,
    WatchlistZone,
    check_engulfing_bar,
    check_weak_engulfing_continuation,
    ensure_smc_indicators,
    evaluate_htf_ema_filter,
    fvg_gap_bounds,
    has_fvg_at,
    price_touches_zone,
    should_prune_watchlist_zone,
)
from engine.strategies.tv_trial import BEARISH, BULLISH, _leg_starts, wilder_atr


@dataclass(frozen=True)
class LuxOrderBlock:
    created_idx: int
    ob_idx: int
    ob_ts_ms: int
    low: float
    high: float
    direction: str  # BULLISH | BEARISH
    kind: str  # swing | internal
    tag: str  # BOS | CHOCH
    pivot_idx: int
    pivot_level: float
    has_fvg: bool


@dataclass(frozen=True)
class LuxStructureSeries:
    """Strictly causal LuxAlgo structure outputs indexed by bar `i`."""
    obs_by_created_idx: dict[int, list[LuxOrderBlock]]
    internal_choch_bull_ob: dict[int, LuxOrderBlock]  # bar i -> Bullish Internal CHoCH OB (if FVG valid)
    internal_choch_bear_ob: dict[int, LuxOrderBlock]  # bar i -> Bearish Internal CHoCH OB (if FVG valid)
    ltf_swing_low: np.ndarray   # latest confirmed LuxAlgo internal/swing low level at bar i
    ltf_swing_high: np.ndarray  # latest confirmed LuxAlgo internal/swing high level at bar i


@dataclass
class _LuxPivot:
    level: float = float("nan")
    last: float = float("nan")
    crossed: bool = False
    idx: int = -1
    prev_seen: float = float("nan")


def _leg_has_fvg(
    highs: np.ndarray, lows: np.ndarray, start_idx: int, end_idx: int, direction: str
) -> bool:
    """Checks if at least one same-direction 3-candle FVG completed in [max(2, start_idx+2), end_idx]."""
    lo = max(2, start_idx + 2)
    for k in range(lo, end_idx + 1):
        if has_fvg_at(highs, lows, k, direction):
            return True
    return False


def run_luxalgo_structure(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    ts_ms: np.ndarray,
    *,
    swing_size: int = 50,
    internal_size: int = 5,
    atr_len: int = 200,
) -> LuxStructureSeries:
    """
    Exact causal port of LuxAlgo `leg`, `getCurrentStructure`, `displayStructure`, and `storeOrdeBlock`
    with `atrMeasure = ta.atr(200)` volatility parsing and FVG validation.
    """
    n = len(closes)
    atr200 = wilder_atr(highs, lows, closes, atr_len)
    with np.errstate(invalid="ignore"):
        high_vol = (highs - lows) >= 2.0 * atr200
    parsed_high = np.where(high_vol, lows, highs)
    parsed_low = np.where(high_vol, highs, lows)

    legs = {
        "swing": (swing_size, *_leg_starts(highs, lows, swing_size)),
        "internal": (internal_size, *_leg_starts(highs, lows, internal_size)),
    }
    leg_state = {"swing": 0, "internal": 0}
    piv = {k: (_LuxPivot(), _LuxPivot()) for k in ("swing", "internal")}  # (high, low)
    bias = {"swing": 0, "internal": 0}

    obs_by_created_idx: dict[int, list[LuxOrderBlock]] = {}
    internal_choch_bull_ob: dict[int, LuxOrderBlock] = {}
    internal_choch_bear_ob: dict[int, LuxOrderBlock] = {}
    ltf_swing_low = np.full(n, np.nan, dtype=float)
    ltf_swing_high = np.full(n, np.nan, dtype=float)

    def _build_ob(pv: _LuxPivot, i: int, b: int, kind: str, tag: str) -> LuxOrderBlock | None:
        if pv.idx < 0 or pv.idx >= i:
            return None
        seg = slice(pv.idx, i)
        if b == BEARISH:
            k = pv.idx + int(np.argmax(parsed_high[seg]))
            direction = "BEARISH"
        else:
            k = pv.idx + int(np.argmin(parsed_low[seg]))
            direction = "BULLISH"
        ob_lo = float(min(parsed_high[k], parsed_low[k]))
        ob_hi = float(max(parsed_high[k], parsed_low[k]))
        if ob_hi <= ob_lo:
            return None
        fvg_ok = _leg_has_fvg(highs, lows, k, i, direction)
        return LuxOrderBlock(
            created_idx=i,
            ob_idx=k,
            ob_ts_ms=int(ts_ms[k]),
            low=ob_lo,
            high=ob_hi,
            direction=direction,
            kind=kind,
            tag=tag,
            pivot_idx=pv.idx,
            pivot_level=float(pv.level),
            has_fvg=fvg_ok,
        )

    for i in range(n):
        # 1) getCurrentStructure(swing_size) then getCurrentStructure(internal_size)
        for name in ("swing", "internal"):
            size, nh, nl = legs[name]
            old = leg_state[name]
            new = old
            if nh[i]:
                new = 0  # BEARISH_LEG -> pivot high at i - size
            elif nl[i]:
                new = 1  # BULLISH_LEG -> pivot low at i - size
            if new != old:
                leg_state[name] = new
                ph, pl = piv[name]
                pv, val = (pl, lows[i - size]) if new == 1 else (ph, highs[i - size])
                pv.last, pv.level, pv.crossed, pv.idx = pv.level, float(val), False, i - size

        # Record latest confirmed LuxAlgo internal swing levels (fallback to swing if internal NaN)
        ih, il = piv["internal"]
        sh, sl_ = piv["swing"]
        ltf_swing_low[i] = il.level if np.isfinite(il.level) else sl_.level
        ltf_swing_high[i] = ih.level if np.isfinite(ih.level) else sh.level

        # 2) displayStructure(internal=true) then displayStructure(internal=false)
        prev_c = closes[i - 1] if i > 0 else np.nan
        for name in ("internal", "swing"):
            ph, pl = piv[name]
            is_internal = name == "internal"

            crossed_up = (
                np.isfinite(ph.level)
                and closes[i] > ph.level
                and np.isfinite(ph.prev_seen)
                and prev_c <= ph.prev_seen
            )
            extra_up = (ph.level != sh.level) if is_internal else True
            if crossed_up and not ph.crossed and extra_up:
                tag = "CHOCH" if bias[name] == BEARISH else "BOS"
                ph.crossed = True
                bias[name] = BULLISH
                ob = _build_ob(ph, i, BULLISH, name, tag)
                if ob is not None:
                    obs_by_created_idx.setdefault(i, []).append(ob)
                    if is_internal and tag == "CHOCH" and ob.has_fvg:
                        internal_choch_bull_ob[i] = ob

            crossed_dn = (
                np.isfinite(pl.level)
                and closes[i] < pl.level
                and np.isfinite(pl.prev_seen)
                and prev_c >= pl.prev_seen
            )
            extra_dn = (pl.level != sl_.level) if is_internal else True
            if crossed_dn and not pl.crossed and extra_dn:
                tag = "CHOCH" if bias[name] == BULLISH else "BOS"
                pl.crossed = True
                bias[name] = BEARISH
                ob = _build_ob(pl, i, BEARISH, name, tag)
                if ob is not None:
                    obs_by_created_idx.setdefault(i, []).append(ob)
                    if is_internal and tag == "CHOCH" and ob.has_fvg:
                        internal_choch_bear_ob[i] = ob

        for name in ("internal", "swing"):
            ph, pl = piv[name]
            ph.prev_seen, pl.prev_seen = ph.level, pl.level

    return LuxStructureSeries(
        obs_by_created_idx=obs_by_created_idx,
        internal_choch_bull_ob=internal_choch_bull_ob,
        internal_choch_bear_ob=internal_choch_bear_ob,
        ltf_swing_low=ltf_swing_low,
        ltf_swing_high=ltf_swing_high,
    )


def refine_ltf_zone_luxalgo(
    *,
    zone: WatchlistZone,
    ltf_struct: LuxStructureSeries,
    ltf_highs: np.ndarray,
    ltf_lows: np.ndarray,
    ltf_ts: np.ndarray,
    htf_dur_ms: int,
    current_ltf_idx: int,
) -> RefinedZone:
    """
    LTF Refinement using LuxAlgo LTF OBs (with FVG) created inside the HTF OB window and
    lying within [htf_ob_low, htf_ob_high]. Prioritizes the most extreme unmitigated OB;
    falls back to 50% HTF OB level if none found or wider than HTF OB.
    """
    htf_width = zone.htf_ob_high - zone.htf_ob_low
    htf_mid = (zone.htf_ob_low + zone.htf_ob_high) / 2.0
    fallback = (
        RefinedZone(low=zone.htf_ob_low, high=htf_mid, mid=htf_mid, source="HTF_MID_50", ltf_ob_ts_ms=None)
        if zone.direction == "BULLISH"
        else RefinedZone(low=htf_mid, high=zone.htf_ob_high, mid=htf_mid, source="HTF_MID_50", ltf_ob_ts_ms=None)
    )

    if current_ltf_idx < 3 or len(ltf_ts) == 0:
        return fallback

    win_start = zone.htf_ob_ts_ms
    win_end = max(zone.htf_ob_ts_ms + htf_dur_ms, zone.htf_bos_ts_ms + htf_dur_ms)
    i0 = int(np.searchsorted(ltf_ts, win_start, side="left"))
    i1 = min(current_ltf_idx, int(np.searchsorted(ltf_ts, win_end, side="right")))
    if i1 <= i0:
        return fallback

    candidates: list[tuple[float, float, float, int]] = []
    for c_idx in range(i0, i1):
        for ob in ltf_struct.obs_by_created_idx.get(c_idx, ()):
            if ob.direction != zone.direction or not ob.has_fvg:
                continue
            if ob.low < zone.htf_ob_low - 1e-12 or ob.high > zone.htf_ob_high + 1e-12:
                continue
            if (ob.high - ob.low) > htf_width + 1e-12:
                continue

            # Ensure OB was not already mitigated (by close/extreme) before arrival
            check_end = max(ob.created_idx + 1, current_ltf_idx - 1)
            if check_end > ob.created_idx + 1:
                if zone.direction == "BULLISH":
                    if float(np.min(ltf_lows[ob.created_idx + 1 : check_end])) < ob.low:
                        continue
                else:
                    if float(np.max(ltf_highs[ob.created_idx + 1 : check_end])) > ob.high:
                        continue

            sort_key = ob.low if zone.direction == "BULLISH" else -ob.high
            candidates.append((sort_key, ob.low, ob.high, ob.ob_ts_ms))

    if not candidates:
        return fallback

    candidates.sort(key=lambda x: x[0])
    _, best_lo, best_hi, best_ts = candidates[0]
    return RefinedZone(
        low=best_lo,
        high=best_hi,
        mid=(best_lo + best_hi) / 2.0,
        source="LTF_OB",
        ltf_ob_ts_ms=best_ts,
    )


def _luxalgo_ltf_swing_ref(
    *,
    direction: str,
    ltf_struct: LuxStructureSeries,
    ltf_lows: np.ndarray,
    ltf_highs: np.ndarray,
    current_idx: int,
    entry_price: float,
    fallback_bars: int = 12,
) -> float:
    """Returns latest confirmed LuxAlgo LTF swing low/high on protective side of entry (with local sweep fallback)."""
    if direction == "BULLISH":
        lv = float(ltf_struct.ltf_swing_low[current_idx])
        if np.isfinite(lv) and lv < entry_price:
            return lv
        lo_i = max(0, current_idx - fallback_bars)
        return float(np.min(ltf_lows[lo_i : current_idx + 1]))
    hv = float(ltf_struct.ltf_swing_high[current_idx])
    if np.isfinite(hv) and hv > entry_price:
        return hv
    lo_i = max(0, current_idx - fallback_bars)
    return float(np.max(ltf_highs[lo_i : current_idx + 1]))


def scan_symbol_smc_luxalgo_setups(
    *,
    symbol: str,
    tf_pair: str,
    htf_df: pd.DataFrame,
    ltf_df: pd.DataFrame,
    track: str,
    cfg: dict[str, Any] | None = None,
) -> list[SmcSetupEvent]:
    """
    Strictly-causal V2 historical scanner using LuxAlgo Market Structure + Order Blocks:
      - HTF: LuxAlgo Swing (50) & Internal (5) BOS aligned with EMA 50/200 -> OB + FVG -> WATCHLIST
      - HTF Mitigation: CLOSE only (body close passes outer edge; wicks do NOT invalidate)
      - LTF Refinement: LuxAlgo LTF OB + FVG inside HTF OB (fallback: 50% HTF OB)
      - Track A: Engulfing (Strong/Weak + abnormal candle > 2.0x ATR -> Limit Fib 50%, TTL 15)
      - Track B: LuxAlgo LTF Internal CHoCH (size = 5) + LuxAlgo LTF OB (+ FVG) -> Limit Order, TTL 15
    """
    if tf_pair not in TF_PAIRS:
        raise ValueError(f"Invalid tf_pair {tf_pair!r}; allowed: {list(TF_PAIRS)}")
    if track not in TRACKS:
        raise ValueError(f"Invalid track {track!r}; allowed: {TRACKS}")
    if htf_df is None or ltf_df is None or len(htf_df) < 215 or len(ltf_df) < 50:
        return []

    c = cfg or {}
    swing_len = int(c.get("luxalgo_swing_length", 50))
    internal_len = int(c.get("luxalgo_internal_length", 5))
    atr_len = int(c.get("luxalgo_atr_length", 200))
    max_entries = int(c.get("max_entries_per_htf_ob", 2))
    abnormal_atr_mult = float(c.get("abnormal_candle_atr_mult", 2.0))
    limit_ttl_bars = int(c.get("limit_ttl_bars", 15))
    touch_memory_bars = int(c.get("touch_memory_bars", 24))
    min_ema_bars = int(c.get("min_htf_ema_bars", 200))

    htf_tf, ltf_tf = TF_PAIRS[tf_pair]
    htf_dur_ms = TF_DURATION_MS[htf_tf]
    ltf_dur_ms = TF_DURATION_MS[ltf_tf]

    hdf = ensure_smc_indicators(htf_df)
    ldf = ensure_smc_indicators(ltf_df)

    h_h = hdf["high"].to_numpy(dtype=float)
    h_l = hdf["low"].to_numpy(dtype=float)
    h_c = hdf["close"].to_numpy(dtype=float)
    h_ts = hdf["ts_ms"].to_numpy(dtype=np.int64)
    h_close_ts = h_ts + htf_dur_ms
    h_e21 = hdf["ema_21"].to_numpy(dtype=float)
    h_e50 = hdf["ema_50"].to_numpy(dtype=float)
    h_e200 = hdf["ema_200"].to_numpy(dtype=float)

    l_o = ldf["open"].to_numpy(dtype=float)
    l_h = ldf["high"].to_numpy(dtype=float)
    l_l = ldf["low"].to_numpy(dtype=float)
    l_c = ldf["close"].to_numpy(dtype=float)
    l_ts = ldf["ts_ms"].to_numpy(dtype=np.int64)
    l_close_ts = l_ts + ltf_dur_ms
    l_atr = ldf["atr_14"].to_numpy(dtype=float)

    htf_struct = run_luxalgo_structure(
        h_h, h_l, h_c, h_ts, swing_size=swing_len, internal_size=internal_len, atr_len=atr_len
    )
    ltf_struct = run_luxalgo_structure(
        l_h, l_l, l_c, l_ts, swing_size=swing_len, internal_size=internal_len, atr_len=atr_len
    )

    watchlist: dict[str, WatchlistZone] = {}
    zone_touch_bar: dict[str, int] = {}
    zone_weak_engulf_bar: dict[str, int] = {}
    zone_refined: dict[str, RefinedZone] = {}

    setups: list[SmcSetupEvent] = []
    htf_ptr = 0
    n_htf = len(h_ts)

    for li in range(len(l_ts)):
        t_now = int(l_close_ts[li])

        # Stage 1: Advance all HTF bars closed on or before `t_now`
        while htf_ptr < n_htf and int(h_close_ts[htf_ptr]) <= t_now:
            hi = htf_ptr
            htf_ptr += 1
            trend_dir, ema_flag = evaluate_htf_ema_filter(
                float(h_e21[hi]), float(h_e50[hi]), float(h_e200[hi])
            )

            # Prune invalidated zones (CLOSE mitigation only, EMA flip, max_entries)
            to_remove: list[str] = []
            for zkey, z in watchlist.items():
                z.ema21_flag = ema_flag
                if z.status == "WATCHLIST":
                    if z.direction == "BULLISH" and float(h_h[hi]) > z.htf_bos_swing:
                        z.htf_bos_swing = float(h_h[hi])
                    elif z.direction == "BEARISH" and float(h_l[hi]) < z.htf_bos_swing:
                        z.htf_bos_swing = float(h_l[hi])
                prune, _ = should_prune_watchlist_zone(
                    z, htf_close=float(h_c[hi]), htf_trend_dir=trend_dir, max_entries=max_entries
                )
                if prune:
                    to_remove.append(zkey)
            for zkey in to_remove:
                watchlist.pop(zkey, None)
                zone_touch_bar.pop(zkey, None)
                zone_weak_engulf_bar.pop(zkey, None)
                zone_refined.pop(zkey, None)

            # Register new LuxAlgo HTF BOS Order Blocks (Swing & Internal BOS + FVG + EMA 50/200 aligned)
            if hi >= min_ema_bars and trend_dir is not None:
                for ob in htf_struct.obs_by_created_idx.get(hi, ()):
                    if ob.tag != "BOS" or ob.direction != trend_dir or not ob.has_fvg:
                        continue
                    bos_swing = (
                        float(np.max(h_h[ob.ob_idx : hi + 1]))
                        if ob.direction == "BULLISH"
                        else float(np.min(h_l[ob.ob_idx : hi + 1]))
                    )
                    new_z = WatchlistZone(
                        symbol=symbol,
                        tf_pair=tf_pair,
                        direction=ob.direction,
                        htf_ob_high=ob.high,
                        htf_ob_low=ob.low,
                        htf_bos_swing=bos_swing,
                        ema21_flag=ema_flag,
                        status="WATCHLIST",
                        entry_count=0,
                        htf_ob_ts_ms=ob.ob_ts_ms,
                        htf_bos_ts_ms=int(h_ts[hi]),
                        created_at=datetime.fromtimestamp(int(h_ts[hi]) / 1000.0, tz=timezone.utc).isoformat(),
                    )
                    if new_z.zone_key not in watchlist:
                        watchlist[new_z.zone_key] = new_z

        if not watchlist or li < 20 or not np.isfinite(l_atr[li]) or float(l_atr[li]) <= 0:
            continue

        cur_l = float(l_l[li])
        cur_h = float(l_h[li])
        cur_c = float(l_c[li])
        cur_o = float(l_o[li])
        cur_atr = float(l_atr[li])

        # Stage 2 & Stage 3 on active HTF OB zones
        for zkey in list(watchlist.keys()):
            z = watchlist.get(zkey)
            if z is None or z.entry_count >= max_entries:
                continue

            touched_htf = price_touches_zone(cur_l, cur_h, z.htf_ob_low, z.htf_ob_high)
            if touched_htf:
                if zkey not in zone_refined:
                    ref = refine_ltf_zone_luxalgo(
                        zone=z,
                        ltf_struct=ltf_struct,
                        ltf_highs=l_h,
                        ltf_lows=l_l,
                        ltf_ts=l_ts,
                        htf_dur_ms=htf_dur_ms,
                        current_ltf_idx=li,
                    )
                    zone_refined[zkey] = ref
                    z.refined_ob_low = ref.low
                    z.refined_ob_high = ref.high
                    z.refined_source = ref.source
                    z.refined_ltf_ob_ts_ms = ref.ltf_ob_ts_ms
                z.status = "PREPARE_FOR_ENTRY"
                ref = zone_refined[zkey]
                if price_touches_zone(cur_l, cur_h, ref.low, ref.high):
                    zone_touch_bar[zkey] = li

            if zkey not in zone_touch_bar:
                continue
            if li - zone_touch_bar[zkey] > touch_memory_bars:
                continue
            ref = zone_refined[zkey]

            if track == "A":
                ltf_ob_id = (
                    f"LUX_LTF_OB:{ref.ltf_ob_ts_ms}"
                    if ref.ltf_ob_ts_ms is not None
                    else f"MID50:{z.htf_ob_ts_ms}:{zone_touch_bar[zkey]}"
                )
                if ltf_ob_id in z.used_ltf_ob_ids:
                    continue

                conf_kind: str | None = None
                if zone_weak_engulf_bar.get(zkey) == li - 1:
                    if check_weak_engulfing_continuation(l_o, l_h, l_l, l_c, li, z.direction):
                        conf_kind = "WEAK_ENGULFING_CONFIRMED"
                    zone_weak_engulf_bar.pop(zkey, None)

                if conf_kind is None:
                    eng = check_engulfing_bar(l_o, l_h, l_l, l_c, li, z.direction)
                    if eng == "STRONG":
                        conf_kind = "STRONG_ENGULFING"
                    elif eng == "WEAK":
                        zone_weak_engulf_bar[zkey] = li
                        continue

                if conf_kind is None:
                    continue

                body = abs(cur_c - cur_o)
                is_abnormal = body > abnormal_atr_mult * cur_atr
                if is_abnormal:
                    order_type = "LIMIT"
                    entry_px = (cur_h + cur_l) / 2.0
                    ttl = limit_ttl_bars
                else:
                    order_type = "MARKET"
                    entry_px = cur_c
                    ttl = 0

                swing_ref = _luxalgo_ltf_swing_ref(
                    direction=z.direction,
                    ltf_struct=ltf_struct,
                    ltf_lows=l_l,
                    ltf_highs=l_h,
                    current_idx=li,
                    entry_price=entry_px,
                )
                setups.append(
                    SmcSetupEvent(
                        symbol=symbol,
                        tf_pair=tf_pair,
                        track="A",
                        direction=z.direction,
                        order_type=order_type,
                        entry_price=entry_px,
                        trigger_idx=li,
                        trigger_ts_ms=int(l_ts[li]),
                        ltf_ob_id=ltf_ob_id,
                        swing_ref=swing_ref,
                        atr_ltf=cur_atr,
                        ema21_flag=z.ema21_flag,
                        htf_ob_low=z.htf_ob_low,
                        htf_ob_high=z.htf_ob_high,
                        htf_bos_swing=z.htf_bos_swing,
                        htf_ob_ts_ms=z.htf_ob_ts_ms,
                        refined_low=ref.low,
                        refined_high=ref.high,
                        refined_source=ref.source,
                        is_abnormal_candle=is_abnormal,
                        confirmation_kind=conf_kind,
                        ttl_bars=ttl,
                    )
                )
                z.used_ltf_ob_ids.append(ltf_ob_id)
                z.entry_count += 1
                z.status = "SIGNAL_ENTRY"
                zone_touch_bar.pop(zkey, None)
                if z.entry_count >= max_entries:
                    watchlist.pop(zkey, None)

            else:
                # Track B: LuxAlgo LTF Internal CHoCH (size = 5) -> LuxAlgo LTF OB (+ FVG) Limit Order
                choch_ob = (
                    ltf_struct.internal_choch_bull_ob.get(li)
                    if z.direction == "BULLISH"
                    else ltf_struct.internal_choch_bear_ob.get(li)
                )
                if choch_ob is None:
                    continue

                ltf_ob_id = f"LUX_CHOCH_OB:{choch_ob.ob_ts_ms}"
                if ltf_ob_id in z.used_ltf_ob_ids:
                    continue

                entry_px = choch_ob.high if z.direction == "BULLISH" else choch_ob.low
                if z.direction == "BULLISH" and entry_px >= cur_c:
                    entry_px = (choch_ob.high + choch_ob.low) / 2.0
                    if entry_px >= cur_c:
                        continue
                if z.direction == "BEARISH" and entry_px <= cur_c:
                    entry_px = (choch_ob.high + choch_ob.low) / 2.0
                    if entry_px <= cur_c:
                        continue

                swing_ref = _luxalgo_ltf_swing_ref(
                    direction=z.direction,
                    ltf_struct=ltf_struct,
                    ltf_lows=l_l,
                    ltf_highs=l_h,
                    current_idx=li,
                    entry_price=entry_px,
                )
                setups.append(
                    SmcSetupEvent(
                        symbol=symbol,
                        tf_pair=tf_pair,
                        track="B",
                        direction=z.direction,
                        order_type="LIMIT",
                        entry_price=entry_px,
                        trigger_idx=li,
                        trigger_ts_ms=int(l_ts[li]),
                        ltf_ob_id=ltf_ob_id,
                        swing_ref=swing_ref,
                        atr_ltf=cur_atr,
                        ema21_flag=z.ema21_flag,
                        htf_ob_low=z.htf_ob_low,
                        htf_ob_high=z.htf_ob_high,
                        htf_bos_swing=z.htf_bos_swing,
                        htf_ob_ts_ms=z.htf_ob_ts_ms,
                        refined_low=choch_ob.low,
                        refined_high=choch_ob.high,
                        refined_source="LTF_OB",
                        is_abnormal_candle=False,
                        confirmation_kind="LUXALGO_CHOCH_OB",
                        ttl_bars=limit_ttl_bars,
                    )
                )
                z.used_ltf_ob_ids.append(ltf_ob_id)
                z.entry_count += 1
                z.status = "SIGNAL_ENTRY"
                zone_touch_bar.pop(zkey, None)
                if z.entry_count >= max_entries:
                    watchlist.pop(zkey, None)

    return setups
