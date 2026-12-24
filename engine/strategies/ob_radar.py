"""
Deterministic OB Radar & Screener Engine (No Auto-Trade / No Calls).

Evaluates 3 independent timeframe groups:
  - Group `2H`: 2h (HTF/OB) <-> 15m (LTF/CHoCH)
  - Group `H4`: 4h (HTF/OB) <-> 15m (LTF/CHoCH)
  - Group `D1`: 1d (HTF/OB) <-> 1h  (LTF/CHoCH)

Combines 3 OB sources (max 3/3, +1 per distinct indicator):
  1. `OB_BREAKER`  — Order Blocks & Breaker Blocks [LuxAlgo]
  2. `OB_DETECTOR` — Order Block Detector [LuxAlgo Volume Pivot]
  3. `SMC_LUXALGO` — Smart Money Concepts [LuxAlgo]

Two-stage reaction state machine (Close Body + ATR):
  - `IN_RANGE`          : Price currently inside OB range
  - `BOUNCE`            : Exited OB in bounce direction by >= bounce_min_atr * LTF_ATR (close body), awaiting LTF CHoCH
  - `BOUNCE_WITH_CHOCH` : Bounce + confirmed LTF CHoCH (close body) with >= choch_min_atr * LTF_ATR clearance
  - `BROKEN`            : HTF body close invalidated OB (with `is_breaker` flag if Breaker Block formed)
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from engine.indicators.ob_radar_indicators import (
    OB_SOURCE_BREAKER,
    OB_SOURCE_DETECTOR,
    OB_SOURCE_LUXALGO,
    DetectedOB,
    compute_adx_di,
    compute_ema_stack,
    compute_ichimoku,
    compute_stoch_rsi,
    detect_ob_breaker_blocks,
    detect_ob_smc_luxalgo,
    detect_ob_volume_detector,
    synthesize_trend_and_hint,
)
from engine.indicators.ta_core import atr
from engine.strategies.smc_ob_luxalgo import run_luxalgo_structure

# Strictly 3 independent timeframe groups (NO H1/M5 added)
RADAR_TF_GROUPS: dict[str, tuple[str, str]] = {
    "2H": ("2h", "15m"),
    "H4": ("4h", "15m"),
    "D1": ("1d", "1h"),
}

REACTION_PIN_RANK: dict[str, int] = {
    "BOUNCE_WITH_CHOCH": 0,  # Pinned #1
    "BOUNCE": 1,             # Pinned #2
    "IN_RANGE": 2,           # Main List
    "BROKEN": 3,             # Separate invalidation section
}

ALERTABLE_STATES = frozenset({"BOUNCE", "BOUNCE_WITH_CHOCH"})


@dataclass
class ObCluster:
    direction: str
    low: float
    high: float
    origin_ts_ms: int
    sources: set[str] = field(default_factory=set)
    subtypes: set[str] = field(default_factory=set)
    is_breaker: bool = False
    break_ts_ms: int | None = None

    @property
    def ob_score(self) -> int:
        return min(3, len(self.sources))

    def make_ob_id(self, symbol: str, tf_group: str) -> str:
        raw = f"{symbol}|{tf_group}|{self.direction}|{self.origin_ts_ms}|{self.low:.6f}|{self.high:.6f}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    def to_box_dict(self) -> dict[str, Any]:
        return {
            "low": round(float(self.low), 8),
            "high": round(float(self.high), 8),
            "direction": self.direction,
            "origin_ts_ms": int(self.origin_ts_ms),
            "ob_score": int(self.ob_score),
            "sources_hit": sorted(self.sources),
            "subtypes": sorted(self.subtypes),
            "is_breaker": bool(self.is_breaker),
        }


@dataclass(frozen=True)
class ChochCheckResult:
    confirmed: bool
    choch_level: float | None = None
    choch_ts_ms: int | None = None
    choch_atr_dist: float | None = None


@dataclass(frozen=True)
class ObRadarItem:
    radar_key: str
    ob_id: str
    symbol: str
    tf_group: str          # 2H | H4 | D1
    htf: str               # 2h | 4h | 1d
    ltf: str               # 15m | 1h
    direction: str         # BULLISH | BEARISH
    ob_score: int          # 1 | 2 | 3 (STRICTLY active-hit sources only)
    sources_hit: list[str]
    reaction_state: str    # IN_RANGE | BOUNCE | BOUNCE_WITH_CHOCH | BROKEN
    is_breaker: bool
    ob_low: float
    ob_high: float
    origin_ts_ms: int
    last_price: float
    htf_atr: float
    ltf_atr: float
    bounce_atr_dist: float | None
    choch_level: float | None
    choch_ts_ms: int | None
    choch_atr_dist: float | None
    trend_label: str       # UP | DOWN | SIDEWAYS
    ema_21: float
    ema_50: float
    ema_200: float
    ema_alignment: str
    adx: float
    plus_di: float
    minus_di: float
    adx_regime: str
    ichimoku: dict[str, Any]
    stoch_rsi_k: float
    stoch_rsi_d: float
    stoch_rsi_label: str   # OVERSOLD | OVERBOUGHT | NEUTRAL
    context_hint: str
    updated_at: str
    ltf_ob: dict[str, Any] | None = None
    htf_merged_obs: list[dict[str, Any]] = field(default_factory=list)
    context_ob_boxes: list[dict[str, Any]] = field(default_factory=list)

    def to_db_row(self) -> dict[str, Any]:
        return {
            "radar_key": self.radar_key,
            "ob_id": self.ob_id,
            "symbol": self.symbol,
            "tf_group": self.tf_group,
            "htf": self.htf,
            "ltf": self.ltf,
            "direction": self.direction,
            "ob_score": self.ob_score,
            "sources_hit": self.sources_hit,
            "reaction_state": self.reaction_state,
            "is_breaker": self.is_breaker,
            "ob_low": round(self.ob_low, 8),
            "ob_high": round(self.ob_high, 8),
            "origin_ts_ms": self.origin_ts_ms,
            "last_price": round(self.last_price, 8),
            "htf_atr": round(self.htf_atr, 8),
            "ltf_atr": round(self.ltf_atr, 8),
            "bounce_atr_dist": round(self.bounce_atr_dist, 4) if self.bounce_atr_dist is not None else None,
            "choch_level": round(self.choch_level, 8) if self.choch_level is not None else None,
            "choch_ts_ms": self.choch_ts_ms,
            "choch_atr_dist": round(self.choch_atr_dist, 4) if self.choch_atr_dist is not None else None,
            "trend_label": self.trend_label,
            "ema_21": round(self.ema_21, 8),
            "ema_50": round(self.ema_50, 8),
            "ema_200": round(self.ema_200, 8),
            "ema_alignment": self.ema_alignment,
            "adx": self.adx,
            "plus_di": self.plus_di,
            "minus_di": self.minus_di,
            "adx_regime": self.adx_regime,
            "ichimoku_json": self.ichimoku,
            "stoch_rsi_k": self.stoch_rsi_k,
            "stoch_rsi_d": self.stoch_rsi_d,
            "stoch_rsi_label": self.stoch_rsi_label,
            "context_hint": self.context_hint,
            "checklist_json": {
                "tf_group": self.tf_group,
                "tf_pair": f"{self.htf.upper()} ↔ {self.ltf.upper()}",
                "ob_score": f"{self.ob_score}/3",
                "sources_hit": self.sources_hit,
                "hit_sources": self.sources_hit,
                "reaction_state": self.reaction_state,
                "is_breaker": self.is_breaker,
                "trend": self.trend_label,
                "ema_alignment": self.ema_alignment,
                "ichimoku_context": self.ichimoku.get("context", ""),
                "adx": self.adx,
                "plus_di": self.plus_di,
                "minus_di": self.minus_di,
                "stoch_rsi": f"K {self.stoch_rsi_k:.1f} / D {self.stoch_rsi_d:.1f} ({self.stoch_rsi_label})",
                "context_hint": self.context_hint,
                "ltf_ob": self.ltf_ob,
                "htf_merged_obs": self.htf_merged_obs,
                "hit_merged_boxes": self.htf_merged_obs,
                "context_ob_boxes": self.context_ob_boxes,
            },
            "updated_at": self.updated_at,
        }


# ---------------------------------------------------------------------------
# 1. OB Zone Clustering & X/3 Scoring (+1 per distinct indicator)
# ---------------------------------------------------------------------------
def cluster_ob_zones(
    detected: list[DetectedOB],
    *,
    htf_atr: float,
    merge_tol_atr: float = 0.5,
) -> list[ObCluster]:
    """
    Merges overlapping or nearby (within `merge_tol_atr * htf_atr`) same-direction OBs
    into unified clusters, counting at most +1 per distinct OB indicator (max 3/3).
    """
    if not detected:
        return []
    tol = max(0.0, float(htf_atr) * float(merge_tol_atr))
    # Sort newest first so the most recent origin anchors the cluster
    ordered = sorted(detected, key=lambda o: o.origin_ts_ms, reverse=True)
    clusters: list[ObCluster] = []

    for ob in ordered:
        matched: ObCluster | None = None
        for cl in clusters:
            if cl.direction != ob.direction:
                continue
            # Overlap or within ATR tolerance
            if ob.low <= cl.high + tol and ob.high >= cl.low - tol:
                matched = cl
                break
        if matched is not None:
            matched.sources.add(ob.source)
            if ob.subtype:
                matched.subtypes.add(f"{ob.source}:{ob.subtype}")
            matched.low = min(matched.low, ob.low)
            matched.high = max(matched.high, ob.high)
            if ob.breaker:
                matched.is_breaker = True
                if ob.break_ts_ms is not None:
                    matched.break_ts_ms = ob.break_ts_ms
        else:
            subtypes = {f"{ob.source}:{ob.subtype}"} if ob.subtype else set()
            clusters.append(
                ObCluster(
                    direction=ob.direction,
                    low=ob.low,
                    high=ob.high,
                    origin_ts_ms=ob.origin_ts_ms,
                    sources={ob.source},
                    subtypes=subtypes,
                    is_breaker=ob.breaker,
                    break_ts_ms=ob.break_ts_ms,
                )
            )
    return clusters


def split_active_hit_and_context_obs(
    detected: list[DetectedOB],
    *,
    htf_df: pd.DataFrame,
    ltf_df: pd.DataFrame,
    last_price: float,
    htf_atr: float,
    ltf_atr: float,
    touch_lookback_bars: int = 16,
    bounce_min_atr: float = 0.25,
    choch_min_atr: float = 0.20,
    break_atr_mult: float = 0.0,
    hit_merge_tol_atr: float = 0.15,
) -> tuple[list[ObCluster], list[ObCluster]]:
    """
    Active-Hit X/3 Scoring & Selective OB Merge (fixes TRUMP/USDT 4H mega-box bug):
      1. Evaluates EACH individual DetectedOB against current price / recent LTF touch window.
      2. Only OBs that are genuinely hit (`IN_RANGE`, `BOUNCE`, `BOUNCE_WITH_CHOCH`, or `BROKEN`)
         enter `hit_obs` and contribute +1 per distinct indicator to `ob_score` (max 3/3).
      3. Non-hit OBs (e.g. distant upper/lower zones) are kept separate in `context_clusters`
         so they NEVER merge into the active radar box and NEVER inflate `ob_score`.
    """
    if not detected:
        return [], []

    hit_obs: list[DetectedOB] = []
    context_obs: list[DetectedOB] = []

    for ob in detected:
        single = ObCluster(
            direction=ob.direction,
            low=ob.low,
            high=ob.high,
            origin_ts_ms=ob.origin_ts_ms,
            sources={ob.source},
            subtypes={f"{ob.source}:{ob.subtype}"} if ob.subtype else set(),
            is_breaker=ob.breaker,
            break_ts_ms=ob.break_ts_ms,
        )
        st, _, _ = classify_ob_reaction(
            single,
            htf_df=htf_df,
            ltf_df=ltf_df,
            last_price=last_price,
            htf_atr=htf_atr,
            ltf_atr=ltf_atr,
            touch_lookback_bars=touch_lookback_bars,
            bounce_min_atr=bounce_min_atr,
            choch_min_atr=choch_min_atr,
            break_atr_mult=break_atr_mult,
        )
        if st is not None:
            hit_obs.append(ob)
        else:
            context_obs.append(ob)

    hit_clusters = cluster_ob_zones(
        hit_obs,
        htf_atr=htf_atr,
        merge_tol_atr=hit_merge_tol_atr,
    )
    context_clusters = cluster_ob_zones(
        context_obs,
        htf_atr=htf_atr,
        merge_tol_atr=0.05,
    )
    return hit_clusters, context_clusters


def select_representative_ltf_ob(
    ltf_df: pd.DataFrame,
    *,
    direction: str,
    htf_low: float,
    htf_high: float,
    ltf_atr: float,
    merge_tol_atr: float = 0.5,
) -> dict[str, Any] | None:
    """
    Detects and merges LTF Order Blocks in the paired lower timeframe (M15 for 2H/H4, H1 for D1),
    returning 1 representative unified LTF OB box for chart overlay.
    Prioritizes same-direction LTF OBs overlapping the HTF OB zone; otherwise selects the
    nearest active same-direction LTF OB (within 4 * LTF ATR of the HTF zone).
    """
    if ltf_df is None or len(ltf_df) < 25:
        return None
    l_obs = (
        detect_ob_breaker_blocks(ltf_df, length=10, show_bull=3, show_bear=3)
        + detect_ob_volume_detector(ltf_df, length=5, bull_ext_last=3, bear_ext_last=3, mitigation="Wick")
        + detect_ob_smc_luxalgo(ltf_df, swing_size=30, internal_size=5, atr_len=100, max_per_kind=3, mitigation="Close")
    )
    same_dir = [o for o in l_obs if o.direction == direction and not o.breaker]
    if not same_dir:
        return None

    l_clusters = cluster_ob_zones(same_dir, htf_atr=max(ltf_atr, 1e-12), merge_tol_atr=merge_tol_atr)
    if not l_clusters:
        return None

    overlapping = [c for c in l_clusters if c.low <= htf_high and c.high >= htf_low]
    chosen: ObCluster | None = None
    if overlapping:
        # Prefer highest confluence score, then newest origin
        overlapping.sort(key=lambda c: (-c.ob_score, -c.origin_ts_ms))
        chosen = overlapping[0]
    else:
        htf_mid = (htf_low + htf_high) * 0.5
        l_clusters.sort(key=lambda c: (abs(((c.low + c.high) * 0.5) - htf_mid), -c.ob_score))
        chosen = l_clusters[0]

    return {
        "low": round(float(chosen.low), 8),
        "high": round(float(chosen.high), 8),
        "direction": chosen.direction,
        "origin_ts_ms": int(chosen.origin_ts_ms),
        "ob_score": int(chosen.ob_score),
        "sources_hit": sorted(chosen.sources),
    }


# ---------------------------------------------------------------------------
# 2. LTF CHoCH Confirmation (Close Body + ATR Clearance)
# ---------------------------------------------------------------------------
def detect_ltf_choch_close_body(
    ltf_df: pd.DataFrame,
    *,
    direction: str,
    touch_idx: int,
    ltf_atr: float,
    choch_min_atr: float = 0.20,
    internal_size: int = 5,
    pivot_n: int = 3,
) -> ChochCheckResult:
    """
    Detects a causal CHoCH on the paired LTF strictly AFTER `touch_idx` using:
      - LuxAlgo internal CHoCH (`size = internal_size`, close body crossover/crossunder), OR
      - Causal pivot-`pivot_n` opposing swing break on `close` body.
    Requires `(close - choch_level) >= choch_min_atr * ltf_atr` (Bullish) or
    `(choch_level - close) >= choch_min_atr * ltf_atr` (Bearish) so thin wicks / noise fail.
    """
    n = len(ltf_df)
    if n < max(internal_size + 3, 2 * pivot_n + 2) or touch_idx < 0 or touch_idx >= n - 1:
        return ChochCheckResult(confirmed=False)

    highs = ltf_df["high"].to_numpy(dtype=float)
    lows = ltf_df["low"].to_numpy(dtype=float)
    closes = ltf_df["close"].to_numpy(dtype=float)
    ts_ms = ltf_df["ts_ms"].to_numpy(dtype=np.int64)
    eff_atr = max(float(ltf_atr), 1e-12)
    min_dist = max(0.0, float(choch_min_atr)) * eff_atr

    # Method A: LuxAlgo internal CHoCH (close body crossover/crossunder)
    lux = run_luxalgo_structure(
        highs,
        lows,
        closes,
        ts_ms,
        swing_size=min(50, max(10, n // 3)),
        internal_size=internal_size,
        atr_len=min(200, max(14, n - 1)),
    )
    for idx in range(touch_idx + 1, n):
        for ob in lux.obs_by_created_idx.get(idx, []):
            if ob.kind == "internal" and ob.tag == "CHOCH" and ob.direction == direction:
                lvl = float(ob.pivot_level)
                dist = (closes[idx] - lvl) if direction == "BULLISH" else (lvl - closes[idx])
                if dist >= min_dist:
                    return ChochCheckResult(
                        confirmed=True,
                        choch_level=lvl,
                        choch_ts_ms=int(ts_ms[idx]),
                        choch_atr_dist=dist / eff_atr,
                    )

    # Method B: Causal pivot-N opposing swing break on close body
    # Confirmed pivot at bar p requires p + pivot_n <= idx (strictly no look-ahead)
    latest_swing_high = np.nan
    latest_swing_low = np.nan
    for idx in range(2 * pivot_n, n):
        p = idx - pivot_n
        left_h = highs[p - pivot_n : p]
        right_h = highs[p + 1 : p + pivot_n + 1]
        if len(left_h) == pivot_n and len(right_h) == pivot_n:
            if highs[p] >= float(np.max(left_h)) and highs[p] > float(np.max(right_h)):
                latest_swing_high = float(highs[p])
            if lows[p] <= float(np.min(lows[p - pivot_n : p])) and lows[p] < float(np.min(lows[p + 1 : p + pivot_n + 1])):
                latest_swing_low = float(lows[p])

        if idx <= touch_idx:
            continue
        if direction == "BULLISH" and np.isfinite(latest_swing_high):
            dist = float(closes[idx]) - latest_swing_high
            if dist >= min_dist and closes[idx - 1] <= latest_swing_high:
                return ChochCheckResult(
                    confirmed=True,
                    choch_level=latest_swing_high,
                    choch_ts_ms=int(ts_ms[idx]),
                    choch_atr_dist=dist / eff_atr,
                )
        elif direction == "BEARISH" and np.isfinite(latest_swing_low):
            dist = latest_swing_low - float(closes[idx])
            if dist >= min_dist and closes[idx - 1] >= latest_swing_low:
                return ChochCheckResult(
                    confirmed=True,
                    choch_level=latest_swing_low,
                    choch_ts_ms=int(ts_ms[idx]),
                    choch_atr_dist=dist / eff_atr,
                )

    return ChochCheckResult(confirmed=False)


# ---------------------------------------------------------------------------
# 3. Two-Stage Bounce vs IN_RANGE vs BROKEN Classifier
# ---------------------------------------------------------------------------
def classify_ob_reaction(
    cluster: ObCluster,
    *,
    htf_df: pd.DataFrame,
    ltf_df: pd.DataFrame,
    last_price: float,
    htf_atr: float,
    ltf_atr: float,
    touch_lookback_bars: int = 16,
    bounce_min_atr: float = 0.25,
    choch_min_atr: float = 0.20,
    break_atr_mult: float = 0.0,
) -> tuple[str | None, float | None, ChochCheckResult]:
    """
    Classifies a single OB cluster into:
      - `BROKEN`            : HTF body close broke outer OB edge (or `cluster.is_breaker`)
      - `IN_RANGE`          : Price / latest LTF close currently inside `[ob_low, ob_high]`
      - `BOUNCE_WITH_CHOCH` : Touched OB recently, LTF close body exited in bounce direction >= bounce_min_atr * LTF_ATR,
                              AND confirmed LTF CHoCH close body >= choch_min_atr * LTF_ATR
      - `BOUNCE`            : Touched OB recently, LTF close body exited in bounce direction >= bounce_min_atr * LTF_ATR,
                              awaiting LTF CHoCH
      - `None`              : Untouched / far away (filtered out of display)
    """
    no_choch = ChochCheckResult(confirmed=False)
    if htf_df.empty or ltf_df.empty:
        return None, None, no_choch

    h_open = float(htf_df["open"].iloc[-1])
    h_close = float(htf_df["close"].iloc[-1])
    h_body_lo = min(h_open, h_close)
    h_body_hi = max(h_open, h_close)
    eff_htf_atr = max(float(htf_atr), 1e-12)
    eff_ltf_atr = max(float(ltf_atr), 1e-12)

    # 1) BROKEN / Invalidation (HTF body close or Breaker flag)
    if cluster.direction == "BULLISH":
        htf_broken = h_body_lo < (cluster.low - break_atr_mult * eff_htf_atr)
    else:
        htf_broken = h_body_hi > (cluster.high + break_atr_mult * eff_htf_atr)

    if cluster.is_breaker or htf_broken:
        # Only display BROKEN if price is still reasonably near (within 3 HTF ATR) or just broke
        dist_from_zone = (
            max(0.0, cluster.low - last_price)
            if cluster.direction == "BULLISH"
            else max(0.0, last_price - cluster.high)
        )
        if cluster.is_breaker or dist_from_zone <= 3.0 * eff_htf_atr:
            return "BROKEN", None, no_choch
        return None, None, no_choch

    l_close = float(ltf_df["close"].iloc[-1])
    l_open = float(ltf_df["open"].iloc[-1])
    l_body_hi = max(l_open, l_close)
    l_body_lo = min(l_open, l_close)

    # 2) IN_RANGE: current price or latest LTF close inside OB range
    if (cluster.low <= last_price <= cluster.high) or (cluster.low <= l_close <= cluster.high):
        return "IN_RANGE", 0.0, no_choch

    # 3) Check if LTF touched the OB within recent lookback window
    n_ltf = len(ltf_df)
    start_idx = max(0, n_ltf - touch_lookback_bars)
    l_highs = ltf_df["high"].to_numpy(dtype=float)
    l_lows = ltf_df["low"].to_numpy(dtype=float)

    touch_idx = -1
    for i in range(start_idx, n_ltf):
        if l_lows[i] <= cluster.high and l_highs[i] >= cluster.low:
            touch_idx = i
            break

    if touch_idx < 0:
        return None, None, no_choch

    # 4) Bounce exit check (strictly close body + ATR clearance, not wick-only)
    if cluster.direction == "BULLISH":
        exit_dist = l_close - cluster.high
        body_exited = l_close > cluster.high and l_body_hi > cluster.high
    else:
        exit_dist = cluster.low - l_close
        body_exited = l_close < cluster.low and l_body_lo < cluster.low

    atr_dist = exit_dist / eff_ltf_atr
    if body_exited and atr_dist >= float(bounce_min_atr):
        choch = detect_ltf_choch_close_body(
            ltf_df,
            direction=cluster.direction,
            touch_idx=touch_idx,
            ltf_atr=eff_ltf_atr,
            choch_min_atr=choch_min_atr,
        )
        if choch.confirmed:
            return "BOUNCE_WITH_CHOCH", atr_dist, choch
        return "BOUNCE", atr_dist, no_choch

    # Touched recently and hovering right at the boundary (close body didn't clear ATR yet) -> treat as IN_RANGE if within 0.25 ATR
    if body_exited and atr_dist >= 0.0:
        return "IN_RANGE", atr_dist, no_choch

    return None, None, no_choch


# ---------------------------------------------------------------------------
# 4. Per-Symbol Evaluation Across a Timeframe Group
# ---------------------------------------------------------------------------
def evaluate_ob_radar_group(
    *,
    symbol: str,
    tf_group: str,
    htf_df: pd.DataFrame,
    ltf_df: pd.DataFrame,
    last_price: float | None = None,
    cfg: dict[str, Any] | None = None,
) -> list[ObRadarItem]:
    """
    Runs all 3 OB indicators + native indicators on `(htf_df, ltf_df)` for a single
    timeframe group (`2H`, `H4`, or `D1`) and returns active radar items meeting the
    display filter (`>= 1/3 IN_RANGE`, `BOUNCE`, `BOUNCE_WITH_CHOCH`, or `BROKEN`).
    """
    if tf_group not in RADAR_TF_GROUPS:
        raise ValueError(f"Unsupported tf_group={tf_group}; expected one of {tuple(RADAR_TF_GROUPS)}")
    if htf_df is None or ltf_df is None or len(htf_df) < 30 or len(ltf_df) < 20:
        return []

    htf, ltf = RADAR_TF_GROUPS[tf_group]
    cfg = cfg or {}
    cur_px = float(last_price) if last_price is not None else float(ltf_df["close"].iloc[-1])

    htf_atr_s = atr(htf_df, 14)
    ltf_atr_s = atr(ltf_df, 14)
    htf_atr_v = float(htf_atr_s.iloc[-1]) if np.isfinite(htf_atr_s.iloc[-1]) else float(htf_df["high"].iloc[-1] - htf_df["low"].iloc[-1])
    ltf_atr_v = float(ltf_atr_s.iloc[-1]) if np.isfinite(ltf_atr_s.iloc[-1]) else float(ltf_df["high"].iloc[-1] - ltf_df["low"].iloc[-1])

    # Run all 3 OB sources on HTF
    obs_1 = detect_ob_breaker_blocks(
        htf_df,
        length=int(cfg.get("ob_breaker_length", 10)),
        show_bull=int(cfg.get("ob_breaker_show", 3)),
        show_bear=int(cfg.get("ob_breaker_show", 3)),
        use_body=bool(cfg.get("ob_breaker_use_body", False)),
    )
    obs_2 = detect_ob_volume_detector(
        htf_df,
        length=int(cfg.get("ob_detector_length", 5)),
        bull_ext_last=int(cfg.get("ob_detector_show", 3)),
        bear_ext_last=int(cfg.get("ob_detector_show", 3)),
        mitigation=str(cfg.get("ob_detector_mitigation", "Wick")),
    )
    obs_3 = detect_ob_smc_luxalgo(
        htf_df,
        swing_size=int(cfg.get("smc_swing_size", 50)),
        internal_size=int(cfg.get("smc_internal_size", 5)),
        atr_len=int(cfg.get("smc_atr_len", 200)),
        max_per_kind=int(cfg.get("smc_max_per_kind", 5)),
        mitigation=str(cfg.get("smc_mitigation", "Close")),
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    touch_lb = int(cfg.get("touch_lookback_bars", 16))
    bounce_min_atr = float(cfg.get("bounce_min_atr", 0.25))
    choch_min_atr = float(cfg.get("choch_min_atr", 0.20))
    break_atr_mult = float(cfg.get("break_atr_mult", 0.0))
    hit_merge_tol_atr = float(cfg.get("hit_merge_tol_atr", 0.15))

    hit_clusters, context_clusters = split_active_hit_and_context_obs(
        obs_1 + obs_2 + obs_3,
        htf_df=htf_df,
        ltf_df=ltf_df,
        last_price=cur_px,
        htf_atr=htf_atr_v,
        ltf_atr=ltf_atr_v,
        touch_lookback_bars=touch_lb,
        bounce_min_atr=bounce_min_atr,
        choch_min_atr=choch_min_atr,
        break_atr_mult=break_atr_mult,
        hit_merge_tol_atr=hit_merge_tol_atr,
    )
    if not hit_clusters:
        return []

    # Compute native context indicators once per symbol/HTF
    ema_snap = compute_ema_stack(htf_df["close"])
    ichi_snap = compute_ichimoku(htf_df)
    adx_snap = compute_adx_di(htf_df, period=14)
    stoch_snap = compute_stoch_rsi(htf_df["close"])

    context_payload = [c.to_box_dict() for c in context_clusters if c.ob_score >= 1]
    hit_payload = [c.to_box_dict() for c in hit_clusters if c.ob_score >= 1]

    items: list[ObRadarItem] = []
    for cl in hit_clusters:
        if cl.ob_score < 1:
            continue
        state, bounce_dist, choch = classify_ob_reaction(
            cl,
            htf_df=htf_df,
            ltf_df=ltf_df,
            last_price=cur_px,
            htf_atr=htf_atr_v,
            ltf_atr=ltf_atr_v,
            touch_lookback_bars=touch_lb,
            bounce_min_atr=bounce_min_atr,
            choch_min_atr=choch_min_atr,
            break_atr_mult=break_atr_mult,
        )
        if state is None:
            continue

        trend_lbl, hint = synthesize_trend_and_hint(
            direction=cl.direction,
            reaction_state=state,
            is_breaker=cl.is_breaker,
            ob_score=cl.ob_score,
            ema_snap=ema_snap,
            ichi=ichi_snap,
            adx_snap=adx_snap,
            stoch=stoch_snap,
        )
        ob_id = cl.make_ob_id(symbol, tf_group)
        radar_key = f"{symbol}:{tf_group}:{cl.direction}"
        ltf_ob_dict = select_representative_ltf_ob(
            ltf_df,
            direction=cl.direction,
            htf_low=cl.low,
            htf_high=cl.high,
            ltf_atr=ltf_atr_v,
            merge_tol_atr=hit_merge_tol_atr,
        )
        items.append(
            ObRadarItem(
                radar_key=radar_key,
                ob_id=ob_id,
                symbol=symbol,
                tf_group=tf_group,
                htf=htf,
                ltf=ltf,
                direction=cl.direction,
                ob_score=cl.ob_score,
                sources_hit=sorted(cl.sources),
                reaction_state=state,
                is_breaker=cl.is_breaker,
                ob_low=cl.low,
                ob_high=cl.high,
                origin_ts_ms=cl.origin_ts_ms,
                last_price=cur_px,
                htf_atr=htf_atr_v,
                ltf_atr=ltf_atr_v,
                bounce_atr_dist=bounce_dist,
                choch_level=choch.choch_level,
                choch_ts_ms=choch.choch_ts_ms,
                choch_atr_dist=choch.choch_atr_dist,
                trend_label=trend_lbl,
                ema_21=ema_snap.ema_21,
                ema_50=ema_snap.ema_50,
                ema_200=ema_snap.ema_200,
                ema_alignment=ema_snap.alignment,
                adx=adx_snap.adx,
                plus_di=adx_snap.plus_di,
                minus_di=adx_snap.minus_di,
                adx_regime=adx_snap.regime,
                ichimoku=ichi_snap.to_dict(),
                stoch_rsi_k=stoch_snap.k,
                stoch_rsi_d=stoch_snap.d,
                stoch_rsi_label=stoch_snap.label,
                context_hint=hint,
                updated_at=now_iso,
                ltf_ob=ltf_ob_dict,
                htf_merged_obs=hit_payload,
                context_ob_boxes=context_payload,
            )
        )

    # Keep the highest-priority item per (symbol, tf_group, direction)
    best_by_key: dict[str, ObRadarItem] = {}
    for it in sort_radar_items_for_group(items):
        if it.radar_key not in best_by_key:
            best_by_key[it.radar_key] = it
    return list(best_by_key.values())


# ---------------------------------------------------------------------------
# 5. Per-Timeframe Independent Grouping, Sorting & Pinning
# ---------------------------------------------------------------------------
def sort_radar_items_for_group(items: list[ObRadarItem]) -> list[ObRadarItem]:
    """
    Internal sort & pinning order within a single timeframe group (`2H`, `H4`, or `D1`):
      1. Pinned #1: BOUNCE_WITH_CHOCH (3/3 -> 1/3)
      2. Pinned #2: BOUNCE            (3/3 -> 1/3)
      3. Main List: IN_RANGE          (3/3 -> 2/3 -> 1/3)
      4. Separate : BROKEN            (3/3 -> 1/3)
    """
    return sorted(
        items,
        key=lambda it: (
            REACTION_PIN_RANK.get(it.reaction_state, 99),
            -int(it.ob_score),
            it.symbol,
        ),
    )


def group_radar_items_by_tf(items: list[ObRadarItem]) -> dict[str, list[ObRadarItem]]:
    """Groups items independently into `2H`, `H4`, and `D1`, each internally sorted & pinned."""
    grouped: dict[str, list[ObRadarItem]] = {g: [] for g in RADAR_TF_GROUPS}
    for it in items:
        if it.tf_group in grouped:
            grouped[it.tf_group].append(it)
    return {g: sort_radar_items_for_group(lst) for g, lst in grouped.items()}


def filter_radar_items(
    items: list[ObRadarItem],
    *,
    tf_group: str | None = None,
    ob_scores: set[int] | list[int] | None = None,
    ob_direction: str = "ALL",
    trend_direction: str = "ALL",
) -> list[ObRadarItem]:
    """
    Strict multi-faceted filter matching `web/src/lib/ob-radar-filters.ts`:
      - AND across dimensions (`tf_group` x `ob_scores` x `ob_direction` x `trend_direction`)
      - OR inside `ob_scores` (exact match: `{1}` returns ONLY 1/3, never 2/3 or 3/3)
      - Strict exclusion of `SIDEWAYS` when `trend_direction` is `"UP"` or `"DOWN"`
      - Pinning/sorting (`BOUNCE_WITH_CHOCH` -> `BOUNCE` -> `IN_RANGE` -> `BROKEN`) runs AFTER filtering
    """
    allowed_scores = {int(s) for s in ob_scores} if ob_scores else None
    dir_f = ob_direction.upper()
    trend_f = trend_direction.upper()

    matched: list[ObRadarItem] = []
    for it in items:
        if tf_group and it.tf_group != tf_group:
            continue
        if allowed_scores is not None and int(it.ob_score) not in allowed_scores:
            continue
        if dir_f != "ALL" and it.direction != dir_f:
            continue
        if trend_f == "UP" and it.trend_label != "UP":
            continue
        if trend_f == "DOWN" and it.trend_label != "DOWN":
            continue
        matched.append(it)
    return sort_radar_items_for_group(matched)


# ---------------------------------------------------------------------------
# 6. Telegram Transition & Anti-Spam Dedup Helper
# ---------------------------------------------------------------------------
def build_radar_alert_dedup_key(symbol: str, tf_group: str, ob_id: str, stage: str) -> str:
    return f"ob_radar_alert:{symbol}:{tf_group}:{ob_id}:{stage}"


def should_emit_radar_alert(
    *,
    prev_state: str | None,
    new_state: str,
    last_sent_ts: float | None,
    now_ts: float,
    cooldown_minutes: int = 240,
) -> bool:
    """
    Allows Telegram alerts ONLY on transitions into `BOUNCE` or `BOUNCE_WITH_CHOCH`,
    enforcing per-(symbol, tf_group, ob_id, stage) cooldown/dedup.
    """
    if new_state not in ALERTABLE_STATES:
        return False
    if prev_state == new_state:
        return False
    if last_sent_ts is not None and (now_ts - float(last_sent_ts)) < float(cooldown_minutes) * 60.0:
        return False
    return True
