"""
"TradingView trial" (tv-0.1): SMC order blocks on the higher TF, entry confirmation on the lower TF.

Sources (user-supplied TradingView Pine scripts, studied and re-implemented in Python):
  * Smart Money Concepts [LuxAlgo] — market structure (BOS / CHoCH, internal size 5 + swing size 50)
    and internal / swing order blocks with High/Low mitigation.
    Original © LuxAlgo, licensed CC BY-NC-SA 4.0 (https://creativecommons.org/licenses/by-nc-sa/4.0/).
    This port is for personal, non-commercial research and keeps the same license terms.
  * "30 Days" strategy — Supertrend (period 15, mult 5) flip as the direction call. Here it is only
    recorded as a direction filter (`supertrend_align`), not used as the entry trigger.

Flow per coin (all causal — a bar only sees data that was closed before it):
  1. Location TF (HTF): run the SMC state machine; every BOS/CHoCH stores an order block
     (the extreme candle between the broken pivot and the break, like LuxAlgo).
  2. Timing TF (LTF): an OB becomes tradable once its HTF bar has closed. Price touching a bullish OB,
     then a bullish LTF internal BOS/CHoCH within `confirm_window_bars` = LONG (mirror for SHORT).
  3. Stop below the sweep low since the touch (+ buffer, with ATR / fee floors); targets in R.
     One trade per OB.

Deviations from the indicator (documented on purpose):
  * OB bounds are normalised to (min, max); LuxAlgo swaps them on high-volatility candles.
  * Invalidation default is a CLOSE beyond the OB (`invalidate_on: close`) so a wick sweep can still
    confirm. Rows record `ob_wicked` = 1 when a wick pierced the OB before entry — those OBs would
    already be gone on the TradingView chart (High/Low mitigation).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator

import numpy as np
import pandas as pd

BULLISH, BEARISH = 1, -1


# ---------------------------------------------------------------------------
# SMC state machine (LuxAlgo port)
# ---------------------------------------------------------------------------

@dataclass
class OrderBlock:
    created_idx: int      # bar of the BOS/CHoCH that created it (known after this bar closes)
    ob_idx: int           # the order-block candle
    top: float
    bottom: float
    bias: int             # BULLISH (demand) / BEARISH (supply)
    kind: str             # "internal" | "swing"
    tag: str              # structure break that created it: "BOS" | "CHOCH"


@dataclass
class SMCResult:
    order_blocks: list[OrderBlock]
    bull_event: list[str | None]     # per bar: "BOS"/"CHOCH" if an internal bullish break closed here
    bear_event: list[str | None]
    swing_bias: np.ndarray           # per bar: swing trend after the bar (1 / -1 / 0)
    swing_last_tag: list[str]        # per bar: tag of the latest swing break ("BOS"/"CHOCH"/"")
    internal_bias: np.ndarray        # LuxAlgo candle colour (internal trend)


@dataclass
class _Pivot:
    level: float = float("nan")
    last: float = float("nan")
    crossed: bool = False
    idx: int = -1
    prev_seen: float = float("nan")  # level as seen on the previous bar (for ta.crossover)


def wilder_atr(h: np.ndarray, l: np.ndarray, c: np.ndarray, n: int) -> np.ndarray:
    """Pine ta.atr: RMA of true range, seeded with the SMA of the first n values (NaN before)."""
    pc = np.concatenate([[np.nan], c[:-1]])
    tr = np.nanmax(np.vstack([h - l, np.abs(h - pc), np.abs(l - pc)]), axis=0)
    out = np.full(len(tr), np.nan)
    if len(tr) < n:
        return out
    out[n - 1] = tr[:n].mean()
    a = 1.0 / n
    for i in range(n, len(tr)):
        out[i] = out[i - 1] + a * (tr[i] - out[i - 1])
    return out


def _leg_starts(h: np.ndarray, l: np.ndarray, size: int) -> tuple[np.ndarray, np.ndarray]:
    """newLegHigh[i] = high[i-size] > highest(size) ; newLegLow[i] = low[i-size] < lowest(size)."""
    n = len(h)
    nh = np.zeros(n, dtype=bool)
    nl = np.zeros(n, dtype=bool)
    if n <= size:
        return nh, nl
    hmax = pd.Series(h).rolling(size).max().to_numpy()
    lmin = pd.Series(l).rolling(size).min().to_numpy()
    nh[size:] = h[:-size] > hmax[size:]
    nl[size:] = l[:-size] < lmin[size:]
    return nh, nl


def run_smc(
    h: np.ndarray, l: np.ndarray, c: np.ndarray,
    swing_size: int = 50, internal_size: int = 5, atr_len: int = 200, max_obs: int = 100,
) -> SMCResult:
    n = len(c)
    atr = wilder_atr(h, l, c, atr_len)
    with np.errstate(invalid="ignore"):
        high_vol = (h - l) >= 2.0 * atr          # NaN -> False (like Pine na comparison)
    p_high = np.where(high_vol, l, h)
    p_low = np.where(high_vol, h, l)

    legs = {}
    for name, size in (("swing", swing_size), ("internal", internal_size)):
        nh, nl = _leg_starts(h, l, size)
        legs[name] = (size, nh, nl)
    leg_state = {"swing": 0, "internal": 0}
    piv = {k: (_Pivot(), _Pivot()) for k in ("swing", "internal")}   # (high, low)
    bias = {"swing": 0, "internal": 0}
    obs: list[OrderBlock] = []
    bull_event: list[str | None] = [None] * n
    bear_event: list[str | None] = [None] * n
    swing_bias = np.zeros(n, dtype=np.int8)
    internal_bias = np.zeros(n, dtype=np.int8)
    swing_last_tag = [""] * n
    last_swing_tag = ""

    def store_ob(pv: _Pivot, i: int, b: int, kind: str, tag: str) -> None:
        if pv.idx < 0 or pv.idx >= i:
            return
        seg = slice(pv.idx, i)  # parsed arrays from the pivot up to the previous bar
        if b == BEARISH:
            k = pv.idx + int(np.argmax(p_high[seg]))
        else:
            k = pv.idx + int(np.argmin(p_low[seg]))
        top, bot = max(p_high[k], p_low[k]), min(p_high[k], p_low[k])
        obs.append(OrderBlock(created_idx=i, ob_idx=k, top=float(top), bottom=float(bot), bias=b, kind=kind, tag=tag))

    for i in range(n):
        # 1) getCurrentStructure(swing) then (internal)
        for name in ("swing", "internal"):
            size, nh, nl = legs[name]
            old = leg_state[name]
            new = old
            if nh[i]:
                new = 0          # BEARISH_LEG -> a pivot high just formed
            elif nl[i]:
                new = 1          # BULLISH_LEG -> a pivot low just formed
            if new != old:
                leg_state[name] = new
                ph, pl = piv[name]
                pv, val = (pl, l[i - size]) if new == 1 else (ph, h[i - size])
                pv.last, pv.level, pv.crossed, pv.idx = pv.level, float(val), False, i - size
        # 2) displayStructure(internal) then displayStructure(swing)
        for name in ("internal", "swing"):
            ph, pl = piv[name]
            sh, sl_ = piv["swing"]
            internal = name == "internal"
            # bullish break of the pivot high
            prev_c = c[i - 1] if i > 0 else np.nan
            crossed_up = (
                np.isfinite(ph.level) and c[i] > ph.level and np.isfinite(ph.prev_seen) and prev_c <= ph.prev_seen
            )
            extra = (ph.level != sh.level) if internal else True
            if crossed_up and not ph.crossed and extra:
                tag = "CHOCH" if bias[name] == BEARISH else "BOS"
                ph.crossed = True
                bias[name] = BULLISH
                if internal:
                    bull_event[i] = tag
                else:
                    last_swing_tag = tag
                store_ob(ph, i, BULLISH, name, tag)
            crossed_dn = (
                np.isfinite(pl.level) and c[i] < pl.level and np.isfinite(pl.prev_seen) and prev_c >= pl.prev_seen
            )
            extra = (pl.level != sl_.level) if internal else True
            if crossed_dn and not pl.crossed and extra:
                tag = "CHOCH" if bias[name] == BULLISH else "BOS"
                pl.crossed = True
                bias[name] = BEARISH
                if internal:
                    bear_event[i] = tag
                else:
                    last_swing_tag = tag
                store_ob(pl, i, BEARISH, name, tag)
        for name in ("internal", "swing"):
            ph, pl = piv[name]
            ph.prev_seen, pl.prev_seen = ph.level, pl.level
        swing_bias[i] = bias["swing"]
        internal_bias[i] = bias["internal"]
        swing_last_tag[i] = last_swing_tag
    return SMCResult(obs, bull_event, bear_event, swing_bias, swing_last_tag, internal_bias)


def supertrend_dir(h: np.ndarray, l: np.ndarray, c: np.ndarray, period: int = 15, mult: float = 5.0) -> np.ndarray:
    """Supertrend direction from the '30 Days' script (hl2 +/- mult * ATR(period)); 1 up, -1 down."""
    atr = wilder_atr(h, l, c, period)
    src = (h + l) / 2.0
    n = len(c)
    out = np.zeros(n, dtype=np.int8)
    up_prev = dn_prev = np.nan
    trend = 1
    for i in range(n):
        if not np.isfinite(atr[i]):
            continue
        up, dn = src[i] - mult * atr[i], src[i] + mult * atr[i]
        up1 = up if not np.isfinite(up_prev) else up_prev
        dn1 = dn if not np.isfinite(dn_prev) else dn_prev
        if i > 0 and c[i - 1] > up1:
            up = max(up, up1)
        if i > 0 and c[i - 1] < dn1:
            dn = min(dn, dn1)
        if trend == -1 and c[i] > dn1:
            trend = 1
        elif trend == 1 and c[i] < up1:
            trend = -1
        out[i] = trend
        up_prev, dn_prev = up, dn
    return out


def swing_state(bias: int, tag: str) -> str:
    """Maps the HTF swing trend to the structure labels used by the report (UP / UP_EARLY / ...)."""
    if bias == 0:
        return "NEUTRAL"
    base = "UP" if bias == BULLISH else "DOWN"
    return f"{base}_EARLY" if tag == "CHOCH" else base


# ---------------------------------------------------------------------------
# HTF order block -> LTF confirmation scan
# ---------------------------------------------------------------------------

@dataclass
class TVSetup:
    t_idx: int                 # LTF confirmation bar (entry at its close)
    direction: str
    entry: float
    stop: float
    ob: OrderBlock
    touch_idx: int
    touches: int
    confirm_tag: str
    ob_wicked: int
    htf_idx: int               # last closed HTF bar at entry
    htf_atr: float
    ltf_atr: float
    room_r: float
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Live:
    ob: OrderBlock
    touch_idx: int | None = None
    touches: int = 0
    in_zone: bool = False
    wicked: bool = False
    used: bool = False
    dead: bool = False


def scan_tv_setups(
    *,
    ltf: pd.DataFrame,
    ltf_tf_ms: int,
    htf: pd.DataFrame,
    htf_tf_ms: int,
    cfg: dict[str, Any],
    cooldown_bars: int = 1,
    funnel: dict[str, int] | None = None,
) -> Iterator[TVSetup]:
    """Yields setups in time order. `ltf`/`htf` need open/high/low/close/ts_ms (+ atr_14 on ltf)."""
    def bump(k: str, v: int = 1) -> None:
        if funnel is not None:
            funnel[k] = funnel.get(k, 0) + v

    hh, hl, hc = (htf[k].to_numpy(dtype=float) for k in ("high", "low", "close"))
    h_close_ms = htf["ts_ms"].to_numpy(dtype=np.int64) + htf_tf_ms
    smc_h = run_smc(hh, hl, hc, int(cfg.get("swing_size", 50)), int(cfg.get("internal_size", 5)))
    h_atr = wilder_atr(hh, hl, hc, 14)
    kinds = set(cfg.get("ob_kinds", ["internal", "swing"]))
    obs = sorted((o for o in smc_h.order_blocks if o.kind in kinds), key=lambda o: o.created_idx)
    bump("htf_obs", len(obs))

    lo_, lh, ll, lc = (ltf[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    l_open_ms = ltf["ts_ms"].to_numpy(dtype=np.int64)
    l_atr = ltf["atr_14"].to_numpy(dtype=float)
    smc_l = run_smc(lh, ll, lc, int(cfg.get("ltf_swing_size", 50)), int(cfg.get("ltf_internal_size", 5)))
    tags = set(cfg.get("confirm_tags", ["CHOCH", "BOS"]))
    window = int(cfg.get("confirm_window_bars", 48))
    max_display = cfg.get("max_display_per_kind", 5)
    close_inv = str(cfg.get("invalidate_on", "close")) == "close"
    sl_buf = float(cfg.get("sl_buffer_ltf_atr", 0.2))
    min_sl_ltf = float(cfg.get("min_sl_ltf_atr", 1.0))
    min_risk_pct = float(cfg.get("min_risk_pct", 0.0))
    max_sl_htf = float(cfg.get("max_sl_htf_atr", 2.0))
    min_room = float(cfg.get("min_room_r", 0.0))

    live: list[_Live] = []
    k_ob = 0
    next_free = 0
    for j in range(len(lc)):
        # HTF bars closed before this LTF bar opens
        while k_ob < len(obs) and h_close_ms[obs[k_ob].created_idx] <= l_open_ms[j]:
            live.append(_Live(obs[k_ob]))
            k_ob += 1
        if not live:
            continue
        # invalidation (mitigation) and touch tracking
        for s in live:
            if s.dead:
                continue
            o = s.ob
            if o.bias == BULLISH:
                if ll[j] < o.bottom:
                    s.wicked = True
                broken = (lc[j] < o.bottom) if close_inv else (ll[j] < o.bottom)
            else:
                if lh[j] > o.top:
                    s.wicked = True
                broken = (lc[j] > o.top) if close_inv else (lh[j] > o.top)
            if broken:
                s.dead = True
                if s.touch_idx is not None and not s.used:
                    bump("broken_after_touch")
                continue
            overlap = lh[j] >= o.bottom and ll[j] <= o.top
            if overlap and not s.in_zone:
                s.touches += 1
                if s.touch_idx is None or (j - s.touch_idx) > window:
                    s.touch_idx = j
                    bump("touches")
            s.in_zone = overlap
        live = [s for s in live if not s.dead and not s.used]
        if len(live) > 2 * 100:
            live = live[-200:]
        # only the newest `max_display` alive OBs per kind (what TradingView draws)
        if max_display:
            elig: list[_Live] = []
            for kind in kinds:
                elig += [s for s in live if s.ob.kind == kind][-int(max_display):]
        else:
            elig = live
        ev_bull, ev_bear = smc_l.bull_event[j], smc_l.bear_event[j]
        if (ev_bull not in tags and ev_bear not in tags) or j < next_free:
            continue
        if not np.isfinite(l_atr[j]) or l_atr[j] <= 0:
            continue
        cands = []
        for s in elig:
            if s.touch_idx is None or j - s.touch_idx > window:
                continue
            if s.ob.bias == BULLISH and ev_bull in tags:
                cands.append((s, "LONG", ev_bull))
            elif s.ob.bias == BEARISH and ev_bear in tags:
                cands.append((s, "SHORT", ev_bear))
        if not cands:
            continue
        bump("confirmations")
        # newest OB first (closest structure)
        s, d, tag = max(cands, key=lambda x: (x[0].ob.created_idx, x[0].ob.ob_idx))
        s.used = True
        entry = float(lc[j])
        a = float(l_atr[j])
        seg = slice(s.touch_idx, j + 1)
        if d == "LONG":
            stop = float(ll[seg].min()) - sl_buf * a
            floor = max(min_sl_ltf * a, entry * min_risk_pct / 100.0)
            stop = min(stop, entry - floor)
        else:
            stop = float(lh[seg].max()) + sl_buf * a
            floor = max(min_sl_ltf * a, entry * min_risk_pct / 100.0)
            stop = max(stop, entry + floor)
        risk = abs(entry - stop)
        H = int(np.searchsorted(h_close_ms, l_open_ms[j] + ltf_tf_ms, side="right")) - 1
        if H < 20 or not np.isfinite(h_atr[H]) or h_atr[H] <= 0:
            bump("skip_warmup")
            continue
        if risk > max_sl_htf * h_atr[H]:
            bump("skip_wide_sl")
            continue
        # room: nearest opposing alive OB (as of now) beyond the entry
        room = 99.0
        for o in (x.ob for x in live if not x.used):
            if d == "LONG" and o.bias == BEARISH and o.bottom > entry:
                room = min(room, (o.bottom - entry) / risk)
            elif d == "SHORT" and o.bias == BULLISH and o.top < entry:
                room = min(room, (entry - o.top) / risk)
        if room < min_room:
            bump("skip_room")
            continue
        bump("setups")
        next_free = j + max(1, cooldown_bars)
        yield TVSetup(
            t_idx=j, direction=d, entry=entry, stop=stop, ob=s.ob, touch_idx=int(s.touch_idx), touches=s.touches,
            confirm_tag=tag, ob_wicked=int(s.wicked), htf_idx=H, htf_atr=float(h_atr[H]), ltf_atr=a,
            room_r=round(room, 3),
            extra={
                "swing_state": swing_state(int(smc_h.swing_bias[H]), smc_h.swing_last_tag[H]),
                "internal_bias": int(smc_h.internal_bias[H]),
            },
        )
