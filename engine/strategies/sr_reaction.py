"""
S/R Reaction engine (research only for now).

Three timeframes, one job each:
  BIAS TF      -> direction (EMA20/EMA50 trend) + strong HTF S/R levels (for counter-trend trades)
  LOCATION TF  -> zones: S/R pivot clusters, Fair Value Gaps, Order Blocks, Fib golden zone,
                  and (breakout mode) broken S/R levels that flipped role
  TIMING TF    -> price touches a zone, then a reaction candle (engulfing / pin bar / micro break)

Entry is at the reaction close ("market") or at the zone's near edge ("limit"); the stop goes beyond
the location zone (not the timing candle), so fees stay a small fraction of R.

Anti look-ahead: at a timing bar that closes at time T, only location/bias candles that closed at or
before T are used; zone pivots are confirmed inside that window; FVG/OB mitigation is checked only on
bars that already closed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator

import numpy as np
import pandas as pd

from engine.indicators.mtf_analyzer import get_tf_trend_status
from engine.indicators.sr_detector import build_sr_zones, pivots_from_arrays

DEMAND = "DEMAND"
SUPPLY = "SUPPLY"


@dataclass(frozen=True)
class Zone:
    side: str  # DEMAND (LONG entries) | SUPPLY (SHORT entries)
    low: float
    high: float
    source: str  # sr | fvg | ob | fib | flip
    touches: int  # S/R cluster size (pivots); 0 for other sources
    created_idx: int  # location-bar index at which the zone became known
    fresh: bool  # not revisited since it formed


@dataclass
class ZoneInfo:
    zone: Zone
    sources: tuple[str, ...]  # own source + overlapping zones of other sources (same side)
    sr_touches: int


@dataclass
class Setup:
    """A reaction entry found on the timing TF (before simulation)."""

    t_idx: int  # timing bar index of the reaction candle (entry decided at its close)
    direction: str
    zone: ZoneInfo
    pattern: str
    bars_since_touch: int
    trend: str
    alignment: str  # EMA trend: with | neutral | counter
    htf_zone: bool
    loc_atr: float
    entry: float
    stop: float
    room_r: float
    extra: dict[str, Any] = field(default_factory=dict)
    struct_trend: str = "NEUTRAL"
    struct_alignment: str = "neutral"  # with | early | neutral | counter


# ---------------------------------------------------------------------------
# Market structure trend (bias TF): HH+HL = UP, LH+LL = DOWN, first break against it = *_EARLY (ChoCH)
# ---------------------------------------------------------------------------

def structure_state(h: np.ndarray, l: np.ndarray, c: np.ndarray, ts: np.ndarray, n: int) -> str:
    """
    Uses only confirmed pivots inside the window.
      UP          : last swing high > previous swing high AND last swing low > previous swing low
      DOWN        : lower high AND lower low
      UP_EARLY    : structure was DOWN, but the last close broke above the last swing high (ChoCH up)
      DOWN_EARLY  : structure was UP, but the last close broke below the last swing low (ChoCH down)
      NEUTRAL     : anything else (mixed / not enough swings)
    """
    piv = pivots_from_arrays(h, l, ts, n)
    highs = [p.price for p in piv if p.kind == "HIGH"]
    lows = [p.price for p in piv if p.kind == "LOW"]
    if len(highs) < 2 or len(lows) < 2:
        return "NEUTRAL"
    last_c = float(c[-1])
    up = highs[-1] > highs[-2] and lows[-1] > lows[-2]
    down = highs[-1] < highs[-2] and lows[-1] < lows[-2]
    if down:
        return "UP_EARLY" if last_c > highs[-1] else "DOWN"
    if up:
        return "DOWN_EARLY" if last_c < lows[-1] else "UP"
    if last_c > highs[-1]:
        return "UP_EARLY"
    if last_c < lows[-1]:
        return "DOWN_EARLY"
    return "NEUTRAL"


def ema_alignment(direction: str, trend: str) -> str:
    if (direction == "LONG" and trend == "UP") or (direction == "SHORT" and trend == "DOWN"):
        return "with"
    return "neutral" if trend == "NEUTRAL" else "counter"


def struct_alignment(direction: str, state: str) -> str:
    if state == "NEUTRAL":
        return "neutral"
    up = state.startswith("UP")
    same = (direction == "LONG") == up
    if not same:
        return "counter"
    return "early" if state.endswith("EARLY") else "with"


def passes_trend_gate(gate: str, ema_al: str, st_al: str) -> bool:
    """gate: none | ema | structure | both | either (counter on the chosen definition is rejected)."""
    if gate == "none":
        return True
    if gate == "ema":
        return ema_al != "counter"
    if gate == "structure":
        return st_al != "counter"
    if gate == "both":
        return ema_al != "counter" and st_al != "counter"
    if gate == "either":
        return ema_al != "counter" or st_al != "counter"
    raise ValueError(f"unknown trend_gate {gate!r}")


@dataclass
class LocArrays:
    ts: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    atr: np.ndarray
    df: pd.DataFrame


def loc_arrays(df: pd.DataFrame) -> LocArrays:
    return LocArrays(
        ts=df["ts_ms"].to_numpy(dtype=np.int64),
        o=df["open"].to_numpy(dtype=float),
        h=df["high"].to_numpy(dtype=float),
        l=df["low"].to_numpy(dtype=float),
        c=df["close"].to_numpy(dtype=float),
        atr=df["atr_14"].to_numpy(dtype=float),
        df=df,
    )


# ---------------------------------------------------------------------------
# Location-TF zones (window = bars [L - lookback, L), all closed)
# ---------------------------------------------------------------------------

def _fvg_zones(a: LocArrays, s: int, L: int, cfg: dict[str, Any]) -> list[Zone]:
    out_d: list[Zone] = []
    out_s: list[Zone] = []
    start = max(s + 2, L - int(cfg["fvg_max_age_bars"]))
    min_atr = float(cfg["fvg_min_atr"])
    for i in range(L - 1, start - 1, -1):  # newest first
        atr_i = a.atr[i]
        if not np.isfinite(atr_i) or atr_i <= 0:
            continue
        after_l = a.l[i + 1 : L]
        after_h = a.h[i + 1 : L]
        # Bullish gap: low[i] above high[i-2]
        if a.l[i] > a.h[i - 2] and (a.l[i] - a.h[i - 2]) >= min_atr * atr_i and len(out_d) < int(cfg["fvg_max_per_side"]):
            lo, hi = a.h[i - 2], a.l[i]
            if not (after_l.size and after_l.min() <= lo):  # fully filled -> gone
                fresh = not (after_l.size and after_l.min() <= hi)
                out_d.append(Zone(DEMAND, float(lo), float(hi), "fvg", 0, i, fresh))
        # Bearish gap: high[i] below low[i-2]
        if a.h[i] < a.l[i - 2] and (a.l[i - 2] - a.h[i]) >= min_atr * atr_i and len(out_s) < int(cfg["fvg_max_per_side"]):
            lo, hi = a.h[i], a.l[i - 2]
            if not (after_h.size and after_h.max() >= hi):
                fresh = not (after_h.size and after_h.max() >= lo)
                out_s.append(Zone(SUPPLY, float(lo), float(hi), "fvg", 0, i, fresh))
    return out_d + out_s


def _ob_zones(a: LocArrays, s: int, L: int, cfg: dict[str, Any]) -> list[Zone]:
    out_d: list[Zone] = []
    out_s: list[Zone] = []
    disp = float(cfg["ob_displacement_atr"])
    max_w = float(cfg["sr_max_width_atr"])
    start = max(s, L - int(cfg["ob_lookback_bars"]))
    for j in range(L - 4, start - 1, -1):  # needs 3 bars after the OB candle
        atr_j = a.atr[j]
        if not np.isfinite(atr_j) or atr_j <= 0:
            continue
        nxt_c = a.c[j + 1 : j + 4]
        later_c = a.c[j + 4 : L]
        later_l = a.l[j + 4 : L]
        later_h = a.h[j + 4 : L]
        if a.c[j] < a.o[j] and len(out_d) < int(cfg["ob_max_per_side"]):
            if nxt_c.max() > a.h[j] and (nxt_c.max() - a.l[j]) >= disp * atr_j:
                lo, hi = a.l[j], a.h[j]
                if hi - lo > max_w * atr_j:
                    hi = max(a.o[j], a.c[j])
                if not (later_c.size and later_c.min() < lo):  # closed through -> mitigated
                    fresh = not (later_l.size and later_l.min() <= hi)
                    out_d.append(Zone(DEMAND, float(lo), float(hi), "ob", 0, j + 3, fresh))
        if a.c[j] > a.o[j] and len(out_s) < int(cfg["ob_max_per_side"]):
            if nxt_c.min() < a.l[j] and (a.h[j] - nxt_c.min()) >= disp * atr_j:
                lo, hi = a.l[j], a.h[j]
                if hi - lo > max_w * atr_j:
                    lo = min(a.o[j], a.c[j])
                if not (later_c.size and later_c.max() > hi):
                    fresh = not (later_h.size and later_h.max() >= lo)
                    out_s.append(Zone(SUPPLY, float(lo), float(hi), "ob", 0, j + 3, fresh))
    return out_d + out_s


def _fib_zones(a: LocArrays, s: int, L: int, cfg: dict[str, Any]) -> list[Zone]:
    n = int(cfg["pivot_n"])
    piv = pivots_from_arrays(a.h[s:L], a.l[s:L], a.ts[s:L], n)
    highs = [p for p in piv if p.kind == "HIGH"]
    lows = [p for p in piv if p.kind == "LOW"]
    if not highs or not lows:
        return []
    hp, lp = highs[-1], lows[-1]
    atr_last = a.atr[L - 1]
    if not np.isfinite(atr_last) or atr_last <= 0:
        return []
    leg = hp.price - lp.price
    if leg < float(cfg["fib_min_leg_atr"]) * atr_last:
        return []
    closes_after = a.c[s + max(hp.index, lp.index) + 1 : L]
    if hp.index > lp.index:  # up leg -> demand golden zone
        lo, hi = hp.price - 0.618 * leg, hp.price - 0.5 * leg
        if closes_after.size and closes_after.min() < hp.price - 0.786 * leg:
            return []
        fresh = not (a.l[s + hp.index + 1 : L].size and a.l[s + hp.index + 1 : L].min() <= hi)
        return [Zone(DEMAND, float(lo), float(hi), "fib", 0, s + hp.index + n, fresh)]
    lo, hi = lp.price + 0.5 * leg, lp.price + 0.618 * leg
    if closes_after.size and closes_after.max() > lp.price + 0.786 * leg:
        return []
    fresh = not (a.h[s + lp.index + 1 : L].size and a.h[s + lp.index + 1 : L].max() >= lo)
    return [Zone(SUPPLY, float(lo), float(hi), "fib", 0, s + lp.index + n, fresh)]


def _sr_zones(a: LocArrays, s: int, L: int, cfg: dict[str, Any]) -> list[Zone]:
    win = a.df.iloc[s:L]
    out: list[Zone] = []
    for z in build_sr_zones(
        win,
        int(cfg["pivot_n"]),
        float(cfg["sr_merge_atr"]),
        3,
        is_higher_tf=False,
        max_zone_width_atr=float(cfg["sr_max_width_atr"]),
    ):
        side = DEMAND if z.kind == "SUPPORT" else SUPPLY
        out.append(Zone(side, float(z.low), float(z.high), "sr", int(z.touches), s + int(z.last_touch_idx), z.touches <= 1))
    return out


def build_location_zones(a: LocArrays, L: int, cfg: dict[str, Any]) -> list[ZoneInfo]:
    """All zones known after location bar L-1 closed, with cross-source confluence."""
    if L < 30:
        return []
    s = max(0, L - int(cfg["zone_lookback_bars"]))
    zones = _sr_zones(a, s, L, cfg) + _fvg_zones(a, s, L, cfg) + _ob_zones(a, s, L, cfg) + _fib_zones(a, s, L, cfg)
    return with_confluence(zones, float(a.atr[L - 1]), float(cfg["overlap_tol_atr"]))


def with_confluence(zones: list[Zone], atr: float, tol_atr: float) -> list[ZoneInfo]:
    tol = (atr if np.isfinite(atr) else 0.0) * tol_atr
    infos: list[ZoneInfo] = []
    for z in zones:
        srcs = {z.source}
        sr_t = z.touches if z.source == "sr" else 0
        for o in zones:
            if o is z or o.side != z.side:
                continue
            if o.low <= z.high + tol and o.high >= z.low - tol:
                srcs.add(o.source)
                if o.source == "sr":
                    sr_t = max(sr_t, o.touches)
        infos.append(ZoneInfo(z, tuple(sorted(srcs)), sr_t))
    return infos


# ---------------------------------------------------------------------------
# Timing-TF reaction patterns (bar t closed)
# ---------------------------------------------------------------------------

def reaction_pattern(o: np.ndarray, h: np.ndarray, l: np.ndarray, c: np.ndarray, t: int, direction: str, allowed: list[str]) -> str | None:
    if t < 3:
        return None
    rng = h[t] - l[t]
    if rng <= 0:
        return None
    body = abs(c[t] - o[t])
    if direction == "LONG":
        if "engulfing" in allowed and c[t] > o[t] and c[t - 1] < o[t - 1] and c[t] >= o[t - 1] and o[t] <= c[t - 1] and body >= (o[t - 1] - c[t - 1]):
            return "engulfing"
        lower = min(o[t], c[t]) - l[t]
        if "pin_bar" in allowed and lower >= 2.0 * body and lower >= 0.55 * rng and (c[t] - l[t]) >= 0.6 * rng:
            return "pin_bar"
        if "micro_break" in allowed and c[t] > o[t] and c[t] > h[t - 3 : t].max():
            return "micro_break"
        return None
    if "engulfing" in allowed and c[t] < o[t] and c[t - 1] > o[t - 1] and c[t] <= o[t - 1] and o[t] >= c[t - 1] and body >= (c[t - 1] - o[t - 1]):
        return "engulfing"
    upper = h[t] - max(o[t], c[t])
    if "pin_bar" in allowed and upper >= 2.0 * body and upper >= 0.55 * rng and (h[t] - c[t]) >= 0.6 * rng:
        return "pin_bar"
    if "micro_break" in allowed and c[t] < o[t] and c[t] < l[t - 3 : t].min():
        return "micro_break"
    return None


# ---------------------------------------------------------------------------
# Bar-by-bar scan
# ---------------------------------------------------------------------------

def _overlaps(lo1: float, hi1: float, lo2: float, hi2: float) -> bool:
    return lo1 <= hi2 and hi1 >= lo2


def scan_setups(
    *,
    timing_df: pd.DataFrame,
    timing_tf_ms: int,
    loc_df: pd.DataFrame,
    loc_tf_ms: int,
    bias_df: pd.DataFrame,
    bias_tf_ms: int,
    mode: str,
    cfg: dict[str, Any],
    cooldown_bars: int,
    funnel: dict[str, int] | None = None,
) -> Iterator[Setup]:
    """
    Yields reaction setups in time order. `*_df` must carry core indicators (atr_14, ema_20, ema_50).
    mode: "bounce" (all zones) | "breakout" (only levels that were broken and flipped role).
    """
    f = funnel if funnel is not None else {}

    def bump(k: str) -> None:
        f[k] = f.get(k, 0) + 1

    to, th, tl, tc = (timing_df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    tts = timing_df["ts_ms"].to_numpy(dtype=np.int64)
    la = loc_arrays(loc_df)
    loc_close = la.ts + loc_tf_ms
    b_close = bias_df["ts_ms"].to_numpy(dtype=np.int64) + bias_tf_ms
    patterns = list(cfg["patterns"])
    rwin = int(cfg["reaction_window_bars"])
    brk = float(cfg["break_close_buffer_atr"])
    sl_buf = float(cfg["sl_buffer_atr"])
    min_sl, max_sl = float(cfg["min_sl_atr"]), float(cfg["max_sl_atr"])
    min_risk_pct = float(cfg.get("min_risk_pct", 0.0))
    min_room = float(cfg["min_room_r"])
    allow_counter = bool(cfg["allow_counter_trend"])
    body_ratio = float(cfg["breakout_body_ratio"])
    retest_max = int(cfg["breakout_retest_max_loc_bars"])

    cur_L = -1
    zones: list[ZoneInfo] = []
    flips: list[tuple[ZoneInfo, int]] = []  # (zone, expiry location index)
    cur_B = -1
    trend = "NEUTRAL"
    st_state = "NEUTRAL"
    gate = str(cfg.get("trend_gate", "legacy"))
    st_n = int(cfg.get("struct_pivot_n", 3))
    bias_zones: list[tuple[float, float]] = []
    pending: list[dict[str, Any]] = []
    blocked: list[tuple[str, float, float, int]] = []  # side, lo, hi, until timing idx
    next_allowed = {"LONG": 0, "SHORT": 0}

    for t in range(4, len(tc)):
        t_close = int(tts[t]) + timing_tf_ms
        L = int(np.searchsorted(loc_close, t_close, side="right"))
        B = int(np.searchsorted(b_close, t_close, side="right"))
        if L < 60 or B < 55:
            continue
        if L != cur_L:
            prev_zones = zones
            zones = build_location_zones(la, L, cfg)
            if mode == "breakout" and cur_L > 0:
                # Location bars that closed since the last update: did one break a prior S/R level?
                for k in range(max(cur_L, L - 3), L):
                    atr_k = la.atr[k]
                    rng_k = la.h[k] - la.l[k]
                    if not np.isfinite(atr_k) or atr_k <= 0 or rng_k <= 0:
                        continue
                    strong = abs(la.c[k] - la.o[k]) >= body_ratio * rng_k
                    for zi in prev_zones:
                        z = zi.zone
                        if z.source != "sr" or not strong:
                            continue
                        if z.side == SUPPLY and la.c[k] > z.high + brk * atr_k and la.c[k] > la.o[k]:
                            nz = Zone(DEMAND, z.low, z.high, "flip", z.touches, k, True)
                            flips.append((ZoneInfo(nz, ("flip",), z.touches), k + retest_max))
                            bump("breaks")
                        elif z.side == DEMAND and la.c[k] < z.low - brk * atr_k and la.c[k] < la.o[k]:
                            nz = Zone(SUPPLY, z.low, z.high, "flip", z.touches, k, True)
                            flips.append((ZoneInfo(nz, ("flip",), z.touches), k + retest_max))
                            bump("breaks")
            flips = [(zi, exp) for zi, exp in flips if exp >= L - 1]
            cur_L = L
        if B != cur_B:
            bwin = bias_df.iloc[max(0, B - 300) : B]
            trend = get_tf_trend_status(bwin)
            st_state = structure_state(
                bwin["high"].to_numpy(dtype=float), bwin["low"].to_numpy(dtype=float),
                bwin["close"].to_numpy(dtype=float), bwin["ts_ms"].to_numpy(dtype=np.int64), st_n,
            )
            bias_zones = [
                (float(z.low), float(z.high))
                for z in build_sr_zones(bwin, int(cfg["pivot_n"]), float(cfg["sr_merge_atr"]), 3, is_higher_tf=True,
                                        max_zone_width_atr=float(cfg["sr_max_width_atr"]))
            ]
            cur_B = B
        loc_atr = float(la.atr[L - 1])
        if not np.isfinite(loc_atr) or loc_atr <= 0:
            continue

        # --- 1. advance pending touches: broken / reacted / expired
        still: list[dict[str, Any]] = []
        for p in pending:
            z = p["zi"].zone
            d = p["dir"]
            if (d == "LONG" and tc[t] < z.low - brk * loc_atr) or (d == "SHORT" and tc[t] > z.high + brk * loc_atr):
                bump("zone_broken")
                blocked.append((z.side, z.low, z.high, t + rwin * 4))
                continue
            pat = reaction_pattern(to, th, tl, tc, t, d, patterns)
            if pat and t >= next_allowed[d]:
                setup = _make_setup(p, t, pat, tc[t], loc_atr, zones, sl_buf, min_sl, max_sl, min_room, f, min_risk_pct)
                blocked.append((z.side, z.low, z.high, t + rwin * 4))
                if setup is not None:
                    next_allowed[d] = t + cooldown_bars
                    setup.extra["L"] = L
                    yield setup
                continue
            if t >= p["expiry"]:
                bump("no_reaction")
                continue
            still.append(p)
        pending = still

        # --- 2. new touches on this bar
        active = [zi for zi, _ in flips] if mode == "breakout" else zones
        cands = sorted(active, key=lambda zi: (len(zi.sources), -zi.zone.created_idx), reverse=True)
        for zi in cands:
            z = zi.zone
            d = "LONG" if z.side == DEMAND else "SHORT"
            if d == "LONG":
                touched = tl[t] <= z.high and tc[t - 1] > z.high and tc[t] >= z.low - brk * loc_atr
            else:
                touched = th[t] >= z.low and tc[t - 1] < z.low and tc[t] <= z.high + brk * loc_atr
            if not touched:
                continue
            if any(p["dir"] == d and _overlaps(p["zi"].zone.low, p["zi"].zone.high, z.low, z.high) for p in pending):
                continue
            if any(bs == z.side and until >= t and _overlaps(bl, bh, z.low, z.high) for bs, bl, bh, until in blocked):
                continue
            bump("touches")
            htf = any(_overlaps(bl, bh, z.low, z.high) for bl, bh in bias_zones)
            align = ema_alignment(d, trend)
            st_al = struct_alignment(d, st_state)
            if gate == "legacy":  # sr-0.1 rule: counter-trend (EMA) only at a bias-TF S/R zone
                ok = align != "counter" or (allow_counter and htf)
            else:
                ok = passes_trend_gate(gate, align, st_al)
            if not ok:
                bump("counter_trend_skipped")
                continue
            p = {"zi": zi, "dir": d, "t0": t, "expiry": t + rwin - 1, "trend": trend, "align": align, "htf": htf,
                 "st_state": st_state, "st_al": st_al}
            # the touch bar itself may already be the reaction (e.g. a pin bar)
            pat = reaction_pattern(to, th, tl, tc, t, d, patterns)
            if pat and t >= next_allowed[d]:
                setup = _make_setup(p, t, pat, tc[t], loc_atr, zones, sl_buf, min_sl, max_sl, min_room, f, min_risk_pct)
                blocked.append((z.side, z.low, z.high, t + rwin * 4))
                if setup is not None:
                    next_allowed[d] = t + cooldown_bars
                    setup.extra["L"] = L
                    yield setup
                continue
            pending.append(p)
        blocked = [b for b in blocked if b[3] >= t]


def _make_setup(
    p: dict[str, Any],
    t: int,
    pattern: str,
    close: float,
    loc_atr: float,
    zones: list[ZoneInfo],
    sl_buf: float,
    min_sl: float,
    max_sl: float,
    min_room: float,
    f: dict[str, int],
    min_risk_pct: float = 0.0,
) -> Setup | None:
    zi: ZoneInfo = p["zi"]
    z = zi.zone
    d = p["dir"]
    f["reactions"] = f.get("reactions", 0) + 1
    entry = float(close)
    floor = max(min_sl * loc_atr, entry * min_risk_pct / 100.0)
    # Obstacles for the target = opposing S/R levels (FVG/OB/Fib are entry areas, not walls)
    if d == "LONG":
        stop = min(z.low - sl_buf * loc_atr, entry - floor)
        risk = entry - stop
        opp = [o.zone.low for o in zones if o.zone.side == SUPPLY and o.zone.source == "sr" and o.zone.low > entry]
        room = (min(opp) - entry) / risk if opp and risk > 0 else 99.0
    else:
        stop = max(z.high + sl_buf * loc_atr, entry + floor)
        risk = stop - entry
        opp = [o.zone.high for o in zones if o.zone.side == DEMAND and o.zone.source == "sr" and o.zone.high < entry]
        room = (entry - max(opp)) / risk if opp and risk > 0 else 99.0
    if risk <= 0 or risk > max_sl * loc_atr:
        f["skip_sl_too_wide"] = f.get("skip_sl_too_wide", 0) + 1
        return None
    if room < min_room:
        f["skip_no_room"] = f.get("skip_no_room", 0) + 1
        return None
    f["setups"] = f.get("setups", 0) + 1
    return Setup(
        t_idx=t,
        direction=d,
        zone=zi,
        pattern=pattern,
        bars_since_touch=t - p["t0"],
        trend=p["trend"],
        alignment=p["align"],
        htf_zone=p["htf"],
        loc_atr=loc_atr,
        entry=entry,
        stop=float(stop),
        room_r=round(float(room), 3),
        struct_trend=p.get("st_state", "NEUTRAL"),
        struct_alignment=p.get("st_al", "neutral"),
    )


def stop_with_floor(entry: float, stop: float, direction: str, loc_atr: float, cfg: dict[str, Any]) -> float:
    """Applies the same minimum stop distance (ATR and fee-driven %) to a different entry price."""
    floor = max(float(cfg["min_sl_atr"]) * loc_atr, entry * float(cfg.get("min_risk_pct", 0.0)) / 100.0)
    return min(stop, entry - floor) if direction == "LONG" else max(stop, entry + floor)


def plan_targets(entry: float, stop: float, direction: str, room_r: float, cfg: dict[str, Any]) -> tuple[float, float, float]:
    """TP1/TP2 at fixed R; TP3 at the next opposing zone (>= TP2 + 0.5R, capped)."""
    r = abs(entry - stop)
    t1, t2, t3 = (float(x) for x in cfg["tp_r"])
    t3_eff = max(t2 + 0.5, min(max(room_r, t3), float(cfg["tp3_cap_r"])))
    sgn = 1.0 if direction == "LONG" else -1.0
    return entry + sgn * t1 * r, entry + sgn * t2 * r, entry + sgn * t3_eff * r
