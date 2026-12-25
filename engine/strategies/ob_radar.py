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
    choch_state: str = "AWAITING_CHOCH"  # AWAITING_CHOCH | CONFIRMED | REARMED_AFTER_BOS | CONFIRMED_REARMED
    first_choch: dict[str, Any] | None = None
    archived_chochs: list[dict[str, Any]] = field(default_factory=list)
    rearmed_after_bos: bool = False
    bos_in_range_count: int = 0
    choch_score: int = 0                 # 0 | 1 | 2 (HTF_SMC + LTF_ATR)
    choch_sources: list[str] = field(default_factory=list)
    htf_choch: dict[str, Any] | None = None
    ltf_choch: dict[str, Any] | None = None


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
    first_hit_ob_id: str | None = None
    htf_ob_boxes: list[dict[str, Any]] = field(default_factory=list)
    ltf_ob_boxes: list[dict[str, Any]] = field(default_factory=list)
    choch_state: str = "AWAITING_CHOCH"
    first_choch: dict[str, Any] | None = None
    archived_chochs: list[dict[str, Any]] = field(default_factory=list)
    rearmed_after_bos: bool = False
    choch_score: int = 0
    choch_sources: list[str] = field(default_factory=list)
    htf_choch: dict[str, Any] | None = None
    ltf_choch: dict[str, Any] | None = None

    def to_db_row(self) -> dict[str, Any]:
        non_merged_htf = self.htf_ob_boxes if self.htf_ob_boxes else self.htf_merged_obs
        eff_choch_score = (
            int(self.choch_score)
            if self.choch_score > 0
            else (1 if self.reaction_state == "BOUNCE_WITH_CHOCH" else 0)
        )
        choch_badge = f"{eff_choch_score}/2" if eff_choch_score > 0 else None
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
                "first_hit_ob_id": self.first_hit_ob_id or self.ob_id,
                "reaction_state": self.reaction_state,
                "is_breaker": self.is_breaker,
                "choch_state": self.choch_state,
                "choch_score": eff_choch_score,
                "choch_badge": choch_badge,
                "choch_sources": self.choch_sources,
                "htf_choch": self.htf_choch,
                "ltf_choch": self.ltf_choch,
                "first_choch": self.first_choch,
                "archived_chochs": self.archived_chochs,
                "rearmed_after_bos": self.rearmed_after_bos,
                "trend": self.trend_label,
                "ema_alignment": self.ema_alignment,
                "ichimoku_context": self.ichimoku.get("context", ""),
                "adx": self.adx,
                "plus_di": self.plus_di,
                "minus_di": self.minus_di,
                "stoch_rsi": f"K {self.stoch_rsi_k:.1f} / D {self.stoch_rsi_d:.1f} ({self.stoch_rsi_label})",
                "context_hint": self.context_hint,
                "ltf_ob": self.ltf_ob,
                "ltf_ob_boxes": self.ltf_ob_boxes,
                "htf_ob_boxes": non_merged_htf,
                "htf_merged_obs": non_merged_htf,
                "hit_merged_boxes": non_merged_htf,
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


_OB_SOURCE_SHORT: dict[str, str] = {
    OB_SOURCE_BREAKER: "OB&Brk",
    OB_SOURCE_DETECTOR: "VolOB",
    OB_SOURCE_LUXALGO: "LuxSMC",
}


def make_detected_ob_id(ob: DetectedOB, symbol: str, tf_group: str) -> str:
    """Deterministic ID for an individual non-merged OB box."""
    raw = (
        f"{symbol}|{tf_group}|{ob.source}|{ob.subtype or ''}|{ob.direction}|"
        f"{int(ob.origin_ts_ms)}|{float(ob.low):.6f}|{float(ob.high):.6f}"
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _format_ob_short_tag(ob: DetectedOB) -> str:
    base = _OB_SOURCE_SHORT.get(ob.source, ob.source)
    if ob.subtype:
        sub = "Int" if ob.subtype == "internal" else "Swg" if ob.subtype == "swing" else ob.subtype
        return f"{base}-{sub}"
    return base


def annotate_non_merged_ob_boxes(
    obs: list[DetectedOB],
    *,
    symbol: str,
    tf_group: str,
    locked_ob_id: str | None = None,
    prefix: str = "HTF",
) -> list[dict[str, Any]]:
    """
    Non-Merge OB Serializer with Explicit Overlap Annotations:
      - NEVER merges multiple OBs into a mega-box (preserves every OB's exact original coordinates).
      - Deduplicates only exact same-source identical coordinates.
      - Computes `overlaps_with` (list of overlapping OB IDs/tags) and human-readable `overlap_note`
        (e.g. `Overlap: OB&Brk + VolOB`) for every box that overlaps another box.
    """
    if not obs:
        return []

    dedup: list[DetectedOB] = []
    seen: set[tuple[str, str, int, float, float]] = set()
    for ob in sorted(obs, key=lambda o: o.origin_ts_ms, reverse=True):
        if not (np.isfinite(ob.low) and np.isfinite(ob.high) and ob.high > ob.low):
            continue
        key = (ob.source, ob.direction, int(ob.origin_ts_ms), round(float(ob.low), 6), round(float(ob.high), 6))
        if key in seen:
            continue
        seen.add(key)
        dedup.append(ob)

    ids = [make_detected_ob_id(ob, symbol, tf_group) for ob in dedup]
    tags = [_format_ob_short_tag(ob) for ob in dedup]

    boxes: list[dict[str, Any]] = []
    for i, ob in enumerate(dedup):
        ov_ids: list[str] = []
        ov_tags: list[str] = []
        ov_sources: set[str] = {ob.source}
        for j, other in enumerate(dedup):
            if i == j:
                continue
            if ob.low <= other.high and ob.high >= other.low:
                ov_ids.append(ids[j])
                if tags[j] not in ov_tags:
                    ov_tags.append(tags[j])
                if other.direction == ob.direction:
                    ov_sources.add(other.source)

        overlap_note = f"Overlap: {' + '.join(ov_tags)}" if ov_tags else ""
        ob_id = ids[i]
        boxes.append(
            {
                "ob_id": ob_id,
                "low": round(float(ob.low), 8),
                "high": round(float(ob.high), 8),
                "direction": ob.direction,
                "origin_ts_ms": int(ob.origin_ts_ms),
                "source": ob.source,
                "subtype": ob.subtype,
                "source_tag": tags[i],
                "sources_hit": [ob.source],
                "ob_score": min(3, len(ov_sources)),
                "is_breaker": bool(ob.breaker),
                "is_locked_first_hit": bool(locked_ob_id and ob_id == locked_ob_id),
                "overlaps_with": ov_ids,
                "overlap_tags": ov_tags,
                "overlap_note": overlap_note,
                "box_scope": prefix,
            }
        )
    return boxes


def _is_ob_broken_on_htf(
    ob: DetectedOB,
    htf_df: pd.DataFrame,
    htf_atr: float,
    break_atr_mult: float = 0.0,
) -> bool:
    if ob.breaker:
        return True
    if htf_df.empty:
        return False
    h_open = float(htf_df["open"].iloc[-1])
    h_close = float(htf_df["close"].iloc[-1])
    h_body_lo = min(h_open, h_close)
    h_body_hi = max(h_open, h_close)
    eff_atr = max(float(htf_atr), 1e-12)
    if ob.direction == "BULLISH":
        return h_body_lo < (ob.low - break_atr_mult * eff_atr)
    return h_body_hi > (ob.high + break_atr_mult * eff_atr)


def select_first_hit_ob_lock(
    detected: list[DetectedOB],
    *,
    symbol: str,
    tf_group: str,
    direction: str,
    htf_df: pd.DataFrame,
    ltf_df: pd.DataFrame,
    last_price: float,
    htf_atr: float,
    ltf_atr: float,
    locked_ob_id: str | None = None,
    touch_lookback_bars: int = 48,
    break_atr_mult: float = 0.0,
) -> tuple[DetectedOB | None, str | None, int, set[str], list[DetectedOB]]:
    """
    First-Hit OB Locking (No Mega-Merge):
      1. If `locked_ob_id` is provided and that OB is still valid (NOT BROKEN on HTF body close),
         keeps that exact OB locked even if newer OBs or subsequent retests appear.
      2. Otherwise, scans LTF bars chronologically within `touch_lookback_bars` to find the
         FIRST non-broken OB touched by price (`first_hit_ob_id`).
      3. Computes `sources_hit` (`X/3`, +1 per distinct indicator) from all non-broken same-direction
         OBs overlapping the locked OB's price range (WITHOUT merging their boxes!).
      Returns: `(locked_ob, locked_ob_id, first_touch_idx, sources_hit, overlapping_hit_obs)`.
    """
    same_dir = [o for o in detected if o.direction == direction and np.isfinite(o.low) and np.isfinite(o.high) and o.high > o.low]
    if not same_dir or ltf_df.empty:
        return None, None, -1, set(), []

    valid_obs = [o for o in same_dir if not _is_ob_broken_on_htf(o, htf_df, htf_atr, break_atr_mult)]
    if not valid_obs:
        return None, None, -1, set(), []

    n_ltf = len(ltf_df)
    start_idx = max(0, n_ltf - max(1, int(touch_lookback_bars)))
    l_highs = ltf_df["high"].to_numpy(dtype=float)
    l_lows = ltf_df["low"].to_numpy(dtype=float)

    def _first_touch_idx(ob: DetectedOB) -> int:
        for i in range(start_idx, n_ltf):
            if l_lows[i] <= ob.high and l_highs[i] >= ob.low:
                return i
        if ob.low <= last_price <= ob.high:
            return n_ltf - 1
        return -1

    chosen_ob: DetectedOB | None = None
    chosen_id: str | None = None
    chosen_touch_idx = -1

    # 1) Honor existing lock while OB is still unbroken
    if locked_ob_id:
        for ob in valid_obs:
            oid = make_detected_ob_id(ob, symbol, tf_group)
            if oid == locked_ob_id:
                chosen_ob = ob
                chosen_id = oid
                t_idx = _first_touch_idx(ob)
                chosen_touch_idx = t_idx if t_idx >= 0 else start_idx
                break

    # 2) Otherwise find chronological FIRST-HIT valid OB
    if chosen_ob is None:
        best_touch: tuple[int, int, DetectedOB, str] | None = None
        for ob in valid_obs:
            t_idx = _first_touch_idx(ob)
            if t_idx < 0:
                continue
            oid = make_detected_ob_id(ob, symbol, tf_group)
            # Earliest touch wins; tie-breaker: oldest OB origin (the original HTF OB)
            cand = (t_idx, int(ob.origin_ts_ms), ob, oid)
            if best_touch is None or (cand[0], cand[1]) < (best_touch[0], best_touch[1]):
                best_touch = cand
        if best_touch is not None:
            chosen_touch_idx, _, chosen_ob, chosen_id = best_touch

    if chosen_ob is None or chosen_id is None:
        return None, None, -1, set(), []

    # 3) Collect distinct sources overlapping the locked OB (strictly NO mega-merge!)
    hit_obs: list[DetectedOB] = []
    sources_hit: set[str] = set()
    for ob in valid_obs:
        if ob.low <= chosen_ob.high and ob.high >= chosen_ob.low:
            hit_obs.append(ob)
            sources_hit.add(ob.source)

    return chosen_ob, chosen_id, chosen_touch_idx, sources_hit, hit_obs


def trim_overlapping_ob(
    obs: list[DetectedOB],
    *,
    symbol: str,
    tf_group: str,
    locked_ob_id: str | None = None,
    prefix: str = "HTF",
) -> list[dict[str, Any]]:
    """
    Edge-Trimmed OB Overlap & 3/3 Clipping (Strictly NO full-union mega-box):
      - Groups ONLY same-direction OBs that directly overlap an anchor OB (no transitive chain-merge).
      - Case 1 (1 indicator / no overlap): keeps exact original `[ob.low, ob.high]`.
      - Case 2 & 3 (2 or 3 indicators overlapping in the same zone):
          * Bullish / Support   : `[min(low), min(high)]` — outer bottom to last overlap boundary.
          * Bearish / Resistance: `[max(low), max(high)]` — last overlap boundary to outer top.
      - Preserves `is_locked_first_hit` (`LOCK` label) if any OB in the group matches `locked_ob_id`,
        plus explicit `overlap_note` and `ob_score` (`1..3`).
    """
    if not obs:
        return []

    dedup: list[DetectedOB] = []
    seen: set[tuple[str, str, int, float, float]] = set()
    for ob in sorted(obs, key=lambda o: o.origin_ts_ms, reverse=True):
        if not (np.isfinite(ob.low) and np.isfinite(ob.high) and ob.high > ob.low):
            continue
        key = (ob.source, ob.direction, int(ob.origin_ts_ms), round(float(ob.low), 6), round(float(ob.high), 6))
        if key in seen:
            continue
        seen.add(key)
        dedup.append(ob)

    # Anchor locked OB first so it always leads its direct-overlap group
    if locked_ob_id:
        dedup.sort(key=lambda o: (0 if make_detected_ob_id(o, symbol, tf_group) == locked_ob_id else 1, -int(o.origin_ts_ms)))

    used = [False] * len(dedup)
    result: list[dict[str, Any]] = []

    for i, anchor in enumerate(dedup):
        if used[i]:
            continue
        used[i] = True
        grp = [anchor]
        for j in range(i + 1, len(dedup)):
            if used[j]:
                continue
            cand = dedup[j]
            if cand.direction != anchor.direction:
                continue
            # Direct overlap with anchor ONLY (prevents transitive chain-merging across distant zones)
            if cand.low <= anchor.high and cand.high >= anchor.low:
                used[j] = True
                grp.append(cand)

        grp_ids = [make_detected_ob_id(o, symbol, tf_group) for o in grp]
        grp_tags: list[str] = []
        for o in grp:
            t = _format_ob_short_tag(o)
            if t not in grp_tags:
                grp_tags.append(t)

        distinct_sources = sorted({o.source for o in grp})
        ob_score = min(3, max(1, len(distinct_sources)))
        is_locked = bool(locked_ob_id and locked_ob_id in grp_ids)
        is_breaker = any(o.breaker for o in grp)
        origin_ts_ms = min(int(o.origin_ts_ms) for o in grp)
        primary_ob_id = locked_ob_id if is_locked and locked_ob_id else grp_ids[0]

        if len(grp) == 1:
            t_low = float(anchor.low)
            t_high = float(anchor.high)
            trimmed = False
            overlap_note = ""
        else:
            lows = [float(o.low) for o in grp]
            highs = [float(o.high) for o in grp]
            if prefix == "LTF":
                # LTF OB overlap-bounded zone: outer extreme to last relevant pairwise overlap boundary
                pair_lows: list[float] = []
                pair_highs: list[float] = []
                for a_idx in range(len(grp)):
                    for b_idx in range(a_idx + 1, len(grp)):
                        lo = max(float(grp[a_idx].low), float(grp[b_idx].low))
                        hi = min(float(grp[a_idx].high), float(grp[b_idx].high))
                        if hi > lo:
                            pair_lows.append(lo)
                            pair_highs.append(hi)
                if anchor.direction == "BEARISH":
                    t_high = max(highs)
                    t_low = min(pair_lows) if pair_lows else max(lows)
                    if t_low >= t_high:
                        t_low = min(lows)
                else:
                    t_low = min(lows)
                    t_high = max(pair_highs) if pair_highs else min(highs)
                    if t_high <= t_low:
                        t_high = max(highs)
            elif anchor.direction == "BULLISH":
                # HTF Support: outer bottom min(low) up to last overlap boundary min(high)
                t_low = min(lows)
                t_high = min(highs)
                if t_high <= t_low:
                    sorted_hi = sorted(highs)
                    t_high = next((h for h in sorted_hi if h > t_low), max(highs))
            else:
                # HTF Resistance: last overlap boundary max(low) up to outer top max(high)
                t_high = max(highs)
                t_low = max(lows)
                if t_low >= t_high:
                    sorted_lo = sorted(lows, reverse=True)
                    t_low = next((lo for lo in sorted_lo if lo < t_high), min(lows))
            trimmed = True
            overlap_note = f"Overlap: {' + '.join(grp_tags)}"

        result.append(
            {
                "ob_id": primary_ob_id,
                "low": round(t_low, 8),
                "high": round(t_high, 8),
                "raw_low": round(min(float(o.low) for o in grp), 8),
                "raw_high": round(max(float(o.high) for o in grp), 8),
                "direction": anchor.direction,
                "origin_ts_ms": origin_ts_ms,
                "source": anchor.source,
                "subtype": anchor.subtype,
                "source_tag": " + ".join(grp_tags),
                "sources_hit": distinct_sources,
                "ob_score": ob_score,
                "is_breaker": is_breaker,
                "is_locked_first_hit": is_locked,
                "trimmed": trimmed,
                "overlaps_with": grp_ids[1:] if len(grp_ids) > 1 else [],
                "overlap_tags": grp_tags if len(grp_tags) > 1 else [],
                "overlap_note": overlap_note,
                "box_scope": prefix,
            }
        )

    return result


def _is_ltf_ob_fresh(ob: DetectedOB, ltf_df: pd.DataFrame) -> bool:
    """
    Returns True when an LTF OB has NOT been hit/retested by any LTF candle strictly after
    its formation impulse bar (`origin_idx + 2` onward).
    """
    if ltf_df is None or ltf_df.empty:
        return True
    ts_col = ltf_df["ts_ms"].to_numpy(dtype=np.int64)
    start_pos = int(np.searchsorted(ts_col, int(ob.origin_ts_ms), side="right")) + 1
    if start_pos >= len(ltf_df):
        return True
    if ob.direction == "BULLISH":
        sub_lows = ltf_df["low"].iloc[start_pos:].to_numpy(dtype=float)
        return bool(np.all(sub_lows > ob.high))
    sub_highs = ltf_df["high"].iloc[start_pos:].to_numpy(dtype=float)
    return bool(np.all(sub_highs < ob.low))


def detect_ltf_choch_obs(
    ltf_df: pd.DataFrame,
    *,
    direction: str,
    htf_low: float,
    htf_high: float,
    symbol: str,
    tf_group: str,
    first_touch_ts_ms: int | None = None,
    choch_ts_ms: int | None = None,
    max_boxes: int | None = None,
) -> list[dict[str, Any]]:
    """
    Detects LTF Order Blocks on the paired LTF (M15 for 2H/H4, H1 for D1):
      - When `choch_ts_ms` is confirmed: returns ALL fresh (unhit) post-CHoCH LTF OBs in the
        CHoCH direction (unlimited count, edge-trimmed when overlapping) + refinement LTF OBs.
      - Before CHoCH: returns edge-trimmed LTF refinement OBs near/overlapping the locked HTF OB.
    """
    if ltf_df is None or len(ltf_df) < 25:
        return []
    l_obs = (
        detect_ob_breaker_blocks(ltf_df, length=10, show_bull=12, show_bear=12)
        + detect_ob_volume_detector(ltf_df, length=5, bull_ext_last=12, bear_ext_last=12, mitigation="Wick")
        + detect_ob_smc_luxalgo(ltf_df, swing_size=30, internal_size=5, atr_len=100, max_per_kind=12, mitigation="Close")
    )
    same_dir = [o for o in l_obs if o.direction == direction and not o.breaker]
    if not same_dir:
        return []

    if choch_ts_ms is not None and choch_ts_ms > 0:
        # Post-CHoCH mode: keep ALL fresh (unhit) LTF OBs formed during/after CHoCH (no count cap!)
        min_ts = int(first_touch_ts_ms) if (first_touch_ts_ms is not None and first_touch_ts_ms > 0) else int(choch_ts_ms)
        fresh_post = [
            o for o in same_dir
            if int(o.origin_ts_ms) >= min_ts and _is_ltf_ob_fresh(o, ltf_df)
        ]
        # Also retain refinement LTF OBs inside the locked HTF OB if still fresh
        htf_refinement = [
            o for o in same_dir
            if (o.low <= htf_high and o.high >= htf_low) and _is_ltf_ob_fresh(o, ltf_df)
        ]
        selected = fresh_post + [o for o in htf_refinement if o not in fresh_post]
        if not selected:
            # Fallback if all were recently wicked: keep those formed at/after first touch
            selected = [o for o in same_dir if int(o.origin_ts_ms) >= min_ts] or same_dir[:3]

        trimmed_boxes = trim_overlapping_ob(
            selected,
            symbol=symbol,
            tf_group=tf_group,
            prefix="LTF",
        )
        for box in trimmed_boxes:
            box["is_post_choch_fresh"] = int(box["origin_ts_ms"]) >= int(choch_ts_ms) or bool(
                any(
                    int(o.origin_ts_ms) >= int(choch_ts_ms)
                    and o.low <= box["high"]
                    and o.high >= box["low"]
                    for o in fresh_post
                )
            )
            box["is_fresh"] = True
        return trimmed_boxes if max_boxes is None else trimmed_boxes[: max(1, int(max_boxes))]

    # Pre-CHoCH mode: prioritize LTF OBs at/after first touch or overlapping locked HTF OB
    if first_touch_ts_ms is not None and first_touch_ts_ms > 0:
        near_process = [
            o for o in same_dir
            if int(o.origin_ts_ms) >= int(first_touch_ts_ms) or (o.low <= htf_high and o.high >= htf_low)
        ]
        if near_process:
            same_dir = near_process

    trimmed_boxes = trim_overlapping_ob(
        same_dir,
        symbol=symbol,
        tf_group=tf_group,
        prefix="LTF",
    )
    cap = 6 if max_boxes is None else max(1, int(max_boxes))
    return trimmed_boxes[:cap]


def detect_htf_internal_choch(
    htf_df: pd.DataFrame,
    *,
    direction: str,
    ob_low: float,
    ob_high: float,
    htf_atr: float,
    origin_ts_ms: int | None = None,
    internal_size: int = 5,
    lookback_bars: int = 48,
) -> dict[str, Any] | None:
    """
    Belt A — HTF SMC Internal Structure CHoCH:
    Uses LuxAlgo internal structure (`size = internal_size`, close-body crossover/crossunder)
    on HTF. Scans inclusively from the locked OB's `origin_ts_ms` (capturing both the HTF
    CHoCH that created the OB before retest, as on BIO/USDT 2H, and any subsequent HTF CHoCH
    on or after the OB touch), falling back to the first OB touch within `lookback_bars`.
    """
    n = len(htf_df)
    if n < internal_size + 3:
        return None

    highs = htf_df["high"].to_numpy(dtype=float)
    lows = htf_df["low"].to_numpy(dtype=float)
    closes = htf_df["close"].to_numpy(dtype=float)
    ts_ms = htf_df["ts_ms"].to_numpy(dtype=np.int64)
    eff_atr = max(float(htf_atr), 1e-12)

    scan_start = -1
    if origin_ts_ms is not None and int(origin_ts_ms) > 0:
        origin_matches = np.where(ts_ms >= int(origin_ts_ms))[0]
        if len(origin_matches) > 0:
            origin_idx = int(origin_matches[0])
            # Only anchor to origin if it's reasonably recent (within 2x lookback_bars)
            if (n - 1 - origin_idx) <= max(96, int(lookback_bars) * 2):
                scan_start = origin_idx

    if scan_start < 0:
        start_idx = max(0, n - max(1, int(lookback_bars)))
        for i in range(start_idx, n):
            if lows[i] <= ob_high and highs[i] >= ob_low:
                scan_start = i
                break

    if scan_start < 0 or scan_start >= n:
        return None

    lux = run_luxalgo_structure(
        highs,
        lows,
        closes,
        ts_ms,
        swing_size=min(50, max(10, n // 3)),
        internal_size=internal_size,
        atr_len=min(200, max(14, n - 1)),
    )
    latest_hit: dict[str, Any] | None = None
    for idx in range(scan_start, n):
        for ob_ev in lux.obs_by_created_idx.get(idx, []):
            if ob_ev.kind == "internal" and ob_ev.tag == "CHOCH" and ob_ev.direction == direction:
                lvl = float(ob_ev.pivot_level)
                dist = (closes[idx] - lvl) if direction == "BULLISH" else (lvl - closes[idx])
                if dist > 0.0:
                    latest_hit = {
                        "level": round(lvl, 8),
                        "ts_ms": int(ts_ms[idx]),
                        "atr_dist": round(dist / eff_atr, 4),
                        "method": "htf_smc_internal",
                    }
    return latest_hit


def evaluate_ltf_choch_state_machine(
    ltf_df: pd.DataFrame,
    *,
    direction: str,
    touch_idx: int,
    ob_low: float,
    ob_high: float,
    ltf_atr: float,
    choch_min_atr: float = 0.20,
    pending_max_bars: int = 3,
    internal_size: int = 5,
    pivot_n: int = 3,
) -> ChochCheckResult:
    """
    Belt B — LTF CHoCH Retention & Re-Evaluation State Machine (with 1-3 bar Pending ATR):
      1. Starting strictly after `touch_idx`, detects causal close-body CHoCH (`>= choch_min_atr * ltf_atr`).
      2. Pending 1-3 bar confirmation: if the initial close-body break is thin (`0 < dist < min_dist`),
         holds it as `pending_break` for up to `pending_max_bars` candles; confirms if a follow-through
         close reaches `>= min_dist` without reverting across the pivot (fixes 2-candle breakout miss).
      3. Preserves `first_choch` from the initial reaction.
      4. If price later makes an opposing LTF BOS WHILE still inside / not breaking the locked HTF OB:
           - Archives the invalidated CHoCH (`RESET_BY_BOS_IN_RANGE`)
           - Keeps the locked HTF OB intact and re-arms LTF CHoCH search!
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
    max_pend = max(0, int(pending_max_bars))

    # Pre-compute LuxAlgo internal structure events (causal per bar idx)
    lux = run_luxalgo_structure(
        highs,
        lows,
        closes,
        ts_ms,
        swing_size=min(50, max(10, n // 3)),
        internal_size=internal_size,
        atr_len=min(200, max(14, n - 1)),
    )

    latest_swing_high = np.nan
    latest_swing_low = np.nan
    active_choch: dict[str, Any] | None = None
    pending_break: dict[str, Any] | None = None
    first_choch: dict[str, Any] | None = None
    archived_chochs: list[dict[str, Any]] = []
    bos_in_range_count = 0
    search_from_idx = touch_idx

    for idx in range(1, n):
        # Update causal pivot-N swings (strictly p + pivot_n <= idx)
        if idx >= 2 * pivot_n:
            p = idx - pivot_n
            left_h = highs[p - pivot_n : p]
            right_h = highs[p + 1 : p + pivot_n + 1]
            if len(left_h) == pivot_n and len(right_h) == pivot_n:
                if highs[p] >= float(np.max(left_h)) and highs[p] > float(np.max(right_h)):
                    latest_swing_high = float(highs[p])
                if lows[p] <= float(np.min(lows[p - pivot_n : p])) and lows[p] < float(np.min(lows[p + 1 : p + pivot_n + 1])):
                    latest_swing_low = float(lows[p])

        if idx <= search_from_idx:
            continue

        # A) If we currently have an active CHoCH, check for opposing LTF BOS while price stays in/above locked OB
        if active_choch is not None:
            opposing_bos = False
            bos_level: float | None = None
            in_locked_range = False
            if direction == "BULLISH":
                in_locked_range = (lows[idx] <= ob_high and closes[idx] >= ob_low)
                if np.isfinite(latest_swing_low) and closes[idx] < latest_swing_low and closes[idx - 1] >= latest_swing_low:
                    opposing_bos = True
                    bos_level = float(latest_swing_low)
                else:
                    for ob_ev in lux.obs_by_created_idx.get(idx, []):
                        if ob_ev.kind == "internal" and ob_ev.direction == "BEARISH" and ob_ev.tag in {"BOS", "CHOCH"}:
                            opposing_bos = True
                            bos_level = float(ob_ev.pivot_level)
                            break
            else:
                in_locked_range = (highs[idx] >= ob_low and closes[idx] <= ob_high)
                if np.isfinite(latest_swing_high) and closes[idx] > latest_swing_high and closes[idx - 1] <= latest_swing_high:
                    opposing_bos = True
                    bos_level = float(latest_swing_high)
                else:
                    for ob_ev in lux.obs_by_created_idx.get(idx, []):
                        if ob_ev.kind == "internal" and ob_ev.direction == "BULLISH" and ob_ev.tag in {"BOS", "CHOCH"}:
                            opposing_bos = True
                            bos_level = float(ob_ev.pivot_level)
                            break

            if opposing_bos and in_locked_range:
                archived_chochs.append(
                    {
                        **active_choch,
                        "status": "RESET_BY_BOS_IN_RANGE",
                        "bos_level": round(float(bos_level), 8) if bos_level is not None else None,
                        "bos_ts_ms": int(ts_ms[idx]),
                    }
                )
                active_choch = None
                pending_break = None
                bos_in_range_count += 1
                search_from_idx = idx
                continue

        # B) Search for valid close-body CHoCH (immediate OR 1-3 bar pending ATR follow-through)
        if active_choch is None:
            found: dict[str, Any] | None = None

            # B1) Check if an existing pending close-body break reached >= min_dist within 1-3 bars
            if pending_break is not None:
                age = idx - int(pending_break["break_idx"])
                p_lvl = float(pending_break["level"])
                p_dist = (float(closes[idx]) - p_lvl) if direction == "BULLISH" else (p_lvl - float(closes[idx]))
                if age > max_pend or p_dist <= 0.0:
                    # Expired or reverted back across pivot -> fakeout filtered
                    pending_break = None
                elif p_dist >= min_dist:
                    found = {
                        "level": round(p_lvl, 8),
                        "ts_ms": int(ts_ms[idx]),
                        "atr_dist": round(p_dist / eff_atr, 4),
                        "method": f"{pending_break['method']}_pending",
                    }
                    pending_break = None

            # B2) Check LuxAlgo internal CHoCH at current bar
            if found is None:
                for ob_ev in lux.obs_by_created_idx.get(idx, []):
                    if ob_ev.kind == "internal" and ob_ev.tag == "CHOCH" and ob_ev.direction == direction:
                        lvl = float(ob_ev.pivot_level)
                        dist = (float(closes[idx]) - lvl) if direction == "BULLISH" else (lvl - float(closes[idx]))
                        if dist >= min_dist:
                            found = {
                                "level": round(lvl, 8),
                                "ts_ms": int(ts_ms[idx]),
                                "atr_dist": round(dist / eff_atr, 4),
                                "method": "luxalgo_internal",
                            }
                            pending_break = None
                            break
                        elif dist > 0.0 and max_pend > 0:
                            pending_break = {"level": lvl, "break_idx": idx, "method": "luxalgo_internal"}

            # B3) Check causal pivot-N close-body break
            if found is None:
                if direction == "BULLISH" and np.isfinite(latest_swing_high):
                    dist = float(closes[idx]) - latest_swing_high
                    if closes[idx - 1] <= latest_swing_high:
                        if dist >= min_dist:
                            found = {
                                "level": round(latest_swing_high, 8),
                                "ts_ms": int(ts_ms[idx]),
                                "atr_dist": round(dist / eff_atr, 4),
                                "method": "pivot_close_body",
                            }
                            pending_break = None
                        elif dist > 0.0 and max_pend > 0:
                            pending_break = {"level": latest_swing_high, "break_idx": idx, "method": "pivot_close_body"}
                elif direction == "BEARISH" and np.isfinite(latest_swing_low):
                    dist = latest_swing_low - float(closes[idx])
                    if closes[idx - 1] >= latest_swing_low:
                        if dist >= min_dist:
                            found = {
                                "level": round(latest_swing_low, 8),
                                "ts_ms": int(ts_ms[idx]),
                                "atr_dist": round(dist / eff_atr, 4),
                                "method": "pivot_close_body",
                            }
                            pending_break = None
                        elif dist > 0.0 and max_pend > 0:
                            pending_break = {"level": latest_swing_low, "break_idx": idx, "method": "pivot_close_body"}

            if found is not None:
                active_choch = found
                if first_choch is None:
                    first_choch = dict(found)

    if active_choch is not None:
        return ChochCheckResult(
            confirmed=True,
            choch_level=float(active_choch["level"]),
            choch_ts_ms=int(active_choch["ts_ms"]),
            choch_atr_dist=float(active_choch["atr_dist"]),
            choch_state="CONFIRMED_REARMED" if bos_in_range_count > 0 else "CONFIRMED",
            first_choch=first_choch,
            archived_chochs=archived_chochs,
            rearmed_after_bos=bos_in_range_count > 0,
            bos_in_range_count=bos_in_range_count,
            choch_score=1,
            choch_sources=["LTF_ATR"],
            ltf_choch=dict(active_choch),
        )

    return ChochCheckResult(
        confirmed=False,
        choch_state="REARMED_AFTER_BOS" if bos_in_range_count > 0 else "AWAITING_CHOCH",
        first_choch=first_choch,
        archived_chochs=archived_chochs,
        rearmed_after_bos=bos_in_range_count > 0,
        bos_in_range_count=bos_in_range_count,
        choch_score=0,
        choch_sources=[],
    )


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

    # 2) Check LTF touch window first so we can run CHoCH retention even during IN_RANGE pullbacks
    n_ltf = len(ltf_df)
    start_idx = max(0, n_ltf - touch_lookback_bars)
    l_highs = ltf_df["high"].to_numpy(dtype=float)
    l_lows = ltf_df["low"].to_numpy(dtype=float)

    touch_idx = -1
    for i in range(start_idx, n_ltf):
        if l_lows[i] <= cluster.high and l_highs[i] >= cluster.low:
            touch_idx = i
            break

    # 3) IN_RANGE: current price or latest LTF close inside OB range
    if (cluster.low <= last_price <= cluster.high) or (cluster.low <= l_close <= cluster.high):
        choch_in_range = (
            evaluate_ltf_choch_state_machine(
                ltf_df,
                direction=cluster.direction,
                touch_idx=touch_idx,
                ob_low=cluster.low,
                ob_high=cluster.high,
                ltf_atr=eff_ltf_atr,
                choch_min_atr=choch_min_atr,
            )
            if touch_idx >= 0
            else no_choch
        )
        return "IN_RANGE", 0.0, choch_in_range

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
        ltf_res = evaluate_ltf_choch_state_machine(
            ltf_df,
            direction=cluster.direction,
            touch_idx=touch_idx,
            ob_low=cluster.low,
            ob_high=cluster.high,
            ltf_atr=eff_ltf_atr,
            choch_min_atr=choch_min_atr,
        )
        htf_res = detect_htf_internal_choch(
            htf_df,
            direction=cluster.direction,
            ob_low=cluster.low,
            ob_high=cluster.high,
            htf_atr=eff_htf_atr,
            origin_ts_ms=cluster.origin_ts_ms,
        )

        sources: list[str] = []
        if htf_res is not None:
            sources.append("HTF_SMC")
        if ltf_res.confirmed:
            sources.append("LTF_ATR")

        choch_score = len(sources)
        if choch_score >= 1:
            # Show whichever confirmed first/primary: LTF_ATR if present, else HTF_SMC
            prim_lvl = ltf_res.choch_level if ltf_res.confirmed else float(htf_res["level"])  # type: ignore[index]
            prim_ts = ltf_res.choch_ts_ms if ltf_res.confirmed else int(htf_res["ts_ms"])     # type: ignore[index]
            prim_atr = ltf_res.choch_atr_dist if ltf_res.confirmed else float(htf_res["atr_dist"])  # type: ignore[index]
            combined = ChochCheckResult(
                confirmed=True,
                choch_level=prim_lvl,
                choch_ts_ms=prim_ts,
                choch_atr_dist=prim_atr,
                choch_state=ltf_res.choch_state if ltf_res.confirmed else "CONFIRMED_HTF",
                first_choch=ltf_res.first_choch or htf_res,
                archived_chochs=ltf_res.archived_chochs,
                rearmed_after_bos=ltf_res.rearmed_after_bos,
                bos_in_range_count=ltf_res.bos_in_range_count,
                choch_score=choch_score,
                choch_sources=sources,
                htf_choch=htf_res,
                ltf_choch=ltf_res.ltf_choch,
            )
            return "BOUNCE_WITH_CHOCH", atr_dist, combined
        return "BOUNCE", atr_dist, ltf_res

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
    locked_ob_ids_by_dir: dict[str, str] | None = None,
) -> list[ObRadarItem]:
    """
    Runs all 3 OB indicators + native indicators on `(htf_df, ltf_df)` for a single
    timeframe group (`2H`, `H4`, or `D1`) using:
      - First-Hit OB Locking (keeps the first touched valid HTF OB locked until BROKEN)
      - Non-Merged HTF & LTF OB rendering with explicit overlap annotations (anti-mega-box)
      - LTF CHoCH Retention & Re-Evaluation State Machine (BOS inside locked OB range re-arms CHoCH search)
    """
    if tf_group not in RADAR_TF_GROUPS:
        raise ValueError(f"Unsupported tf_group={tf_group}; expected one of {tuple(RADAR_TF_GROUPS)}")
    if htf_df is None or ltf_df is None or len(htf_df) < 30 or len(ltf_df) < 20:
        return []

    htf, ltf = RADAR_TF_GROUPS[tf_group]
    cfg = cfg or {}
    locked_map = locked_ob_ids_by_dir or {}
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
    all_detected = obs_1 + obs_2 + obs_3
    if not all_detected:
        return []

    now_iso = datetime.now(timezone.utc).isoformat()
    touch_lb = int(cfg.get("touch_lookback_bars", 48))
    bounce_min_atr = float(cfg.get("bounce_min_atr", 0.25))
    choch_min_atr = float(cfg.get("choch_min_atr", 0.20))
    break_atr_mult = float(cfg.get("break_atr_mult", 0.0))

    # Compute native context indicators once per symbol/HTF
    ema_snap = compute_ema_stack(htf_df["close"])
    ichi_snap = compute_ichimoku(htf_df)
    adx_snap = compute_adx_di(htf_df, period=14)
    stoch_snap = compute_stoch_rsi(htf_df["close"])

    items: list[ObRadarItem] = []

    for direction in ("BULLISH", "BEARISH"):
        locked_ob, locked_id, first_touch_idx, sources_hit, hit_obs = select_first_hit_ob_lock(
            all_detected,
            symbol=symbol,
            tf_group=tf_group,
            direction=direction,
            htf_df=htf_df,
            ltf_df=ltf_df,
            last_price=cur_px,
            htf_atr=htf_atr_v,
            ltf_atr=ltf_atr_v,
            locked_ob_id=locked_map.get(direction),
            touch_lookback_bars=touch_lb,
            break_atr_mult=break_atr_mult,
        )

        # Fallback: check if a BROKEN/Breaker OB exists near price for separate BROKEN display
        if locked_ob is None or locked_id is None:
            broken_candidates = [
                o for o in all_detected
                if o.direction == direction and _is_ob_broken_on_htf(o, htf_df, htf_atr_v, break_atr_mult)
            ]
            if not broken_candidates:
                continue
            b_ob = sorted(broken_candidates, key=lambda o: o.origin_ts_ms, reverse=True)[0]
            b_cl = ObCluster(
                direction=b_ob.direction,
                low=b_ob.low,
                high=b_ob.high,
                origin_ts_ms=b_ob.origin_ts_ms,
                sources={b_ob.source},
                is_breaker=b_ob.breaker,
                break_ts_ms=b_ob.break_ts_ms,
            )
            st_b, _, _ = classify_ob_reaction(
                b_cl,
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
            if st_b != "BROKEN":
                continue
            b_id = make_detected_ob_id(b_ob, symbol, tf_group)
            b_boxes = annotate_non_merged_ob_boxes([b_ob], symbol=symbol, tf_group=tf_group, locked_ob_id=b_id, prefix="HTF")
            ctx_obs = [o for o in all_detected if make_detected_ob_id(o, symbol, tf_group) != b_id]
            ctx_boxes = annotate_non_merged_ob_boxes(ctx_obs, symbol=symbol, tf_group=tf_group, prefix="CONTEXT")
            trend_lbl, hint = synthesize_trend_and_hint(
                direction=b_ob.direction,
                reaction_state="BROKEN",
                is_breaker=b_ob.breaker,
                ob_score=1,
                ema_snap=ema_snap,
                ichi=ichi_snap,
                adx_snap=adx_snap,
                stoch=stoch_snap,
            )
            items.append(
                ObRadarItem(
                    radar_key=f"{symbol}:{tf_group}:{direction}",
                    ob_id=b_id,
                    symbol=symbol,
                    tf_group=tf_group,
                    htf=htf,
                    ltf=ltf,
                    direction=direction,
                    ob_score=1,
                    sources_hit=[b_ob.source],
                    reaction_state="BROKEN",
                    is_breaker=b_ob.breaker,
                    ob_low=b_ob.low,
                    ob_high=b_ob.high,
                    origin_ts_ms=b_ob.origin_ts_ms,
                    last_price=cur_px,
                    htf_atr=htf_atr_v,
                    ltf_atr=ltf_atr_v,
                    bounce_atr_dist=None,
                    choch_level=None,
                    choch_ts_ms=None,
                    choch_atr_dist=None,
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
                    first_hit_ob_id=b_id,
                    htf_ob_boxes=b_boxes,
                    htf_merged_obs=b_boxes,
                    context_ob_boxes=ctx_boxes,
                )
            )
            continue

        # Classify locked First-Hit OB (exact original locked OB boundaries — NO mega-merge!)
        locked_cl = ObCluster(
            direction=locked_ob.direction,
            low=locked_ob.low,
            high=locked_ob.high,
            origin_ts_ms=locked_ob.origin_ts_ms,
            sources=set(sources_hit) or {locked_ob.source},
            is_breaker=locked_ob.breaker,
            break_ts_ms=locked_ob.break_ts_ms,
        )
        state, bounce_dist, choch = classify_ob_reaction(
            locked_cl,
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

        ob_score = min(3, max(1, len(sources_hit)))
        hit_ids = {make_detected_ob_id(o, symbol, tf_group) for o in hit_obs}
        trimmed_hit_boxes = trim_overlapping_ob(
            hit_obs,
            symbol=symbol,
            tf_group=tf_group,
            locked_ob_id=locked_id,
            prefix="HTF",
        )
        context_obs = [o for o in all_detected if make_detected_ob_id(o, symbol, tf_group) not in hit_ids]
        trimmed_ctx_boxes = trim_overlapping_ob(
            context_obs,
            symbol=symbol,
            tf_group=tf_group,
            prefix="CONTEXT",
        )

        first_touch_ts_ms = (
            int(ltf_df["ts_ms"].iloc[first_touch_idx])
            if 0 <= first_touch_idx < len(ltf_df)
            else None
        )
        ltf_ob_boxes = detect_ltf_choch_obs(
            ltf_df,
            direction=direction,
            htf_low=locked_ob.low,
            htf_high=locked_ob.high,
            symbol=symbol,
            tf_group=tf_group,
            first_touch_ts_ms=first_touch_ts_ms,
            choch_ts_ms=choch.choch_ts_ms if choch.confirmed else None,
            max_boxes=None,
        )
        primary_ltf_ob = ltf_ob_boxes[0] if ltf_ob_boxes else None

        trend_lbl, hint = synthesize_trend_and_hint(
            direction=direction,
            reaction_state=state,
            is_breaker=locked_ob.breaker,
            ob_score=ob_score,
            ema_snap=ema_snap,
            ichi=ichi_snap,
            adx_snap=adx_snap,
            stoch=stoch_snap,
        )
        if choch.rearmed_after_bos and not choch.confirmed:
            hint = f"{hint} • BOS di dalam range OB: kunci OB & skor {ob_score}/3 dipertahankan, menunggu CHoCH LTF berikutnya."

        items.append(
            ObRadarItem(
                radar_key=f"{symbol}:{tf_group}:{direction}",
                ob_id=locked_id,
                symbol=symbol,
                tf_group=tf_group,
                htf=htf,
                ltf=ltf,
                direction=direction,
                ob_score=ob_score,
                sources_hit=sorted(sources_hit),
                reaction_state=state,
                is_breaker=locked_ob.breaker,
                ob_low=locked_ob.low,
                ob_high=locked_ob.high,
                origin_ts_ms=locked_ob.origin_ts_ms,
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
                ltf_ob=primary_ltf_ob,
                ltf_ob_boxes=ltf_ob_boxes,
                first_hit_ob_id=locked_id,
                htf_ob_boxes=trimmed_hit_boxes,
                htf_merged_obs=trimmed_hit_boxes,
                context_ob_boxes=trimmed_ctx_boxes,
                choch_state=choch.choch_state,
                first_choch=choch.first_choch,
                archived_chochs=choch.archived_chochs,
                rearmed_after_bos=choch.rearmed_after_bos,
                choch_score=choch.choch_score,
                choch_sources=choch.choch_sources,
                htf_choch=choch.htf_choch,
                ltf_choch=choch.ltf_choch,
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


def select_top_n_liquid_symbols(
    candidates: list[Any],
    top_n: int | None,
) -> set[str] | None:
    """
    Returns the set of top-N most liquid symbols ranked by 24h quote volume (`avg_daily_value` desc).
    Returns `None` when `top_n` is None or <= 0 (meaning no Telegram liquidity cap).
    """
    if top_n is None or int(top_n) <= 0:
        return None
    ranked = sorted(
        candidates,
        key=lambda a: (float(getattr(a, "avg_daily_value", 0.0) or 0.0), str(getattr(a, "symbol", ""))),
        reverse=True,
    )
    return {str(getattr(a, "symbol", "")) for a in ranked[: int(top_n)] if getattr(a, "symbol", None)}


def should_emit_radar_alert(
    *,
    prev_state: str | None,
    new_state: str,
    last_sent_ts: float | None,
    now_ts: float,
    cooldown_minutes: int = 240,
    symbol: str | None = None,
    allowed_symbols: set[str] | None = None,
) -> bool:
    """
    Allows Telegram alerts ONLY on transitions into `BOUNCE` or `BOUNCE_WITH_CHOCH`,
    enforcing per-(symbol, tf_group, ob_id, stage) cooldown/dedup and optional
    top-N liquidity allowlist (`allowed_symbols`).
    """
    if allowed_symbols is not None and (symbol is None or symbol not in allowed_symbols):
        return False
    if new_state not in ALERTABLE_STATES:
        return False
    if prev_state == new_state:
        return False
    if last_sent_ts is not None and (now_ts - float(last_sent_ts)) < float(cooldown_minutes) * 60.0:
        return False
    return True
