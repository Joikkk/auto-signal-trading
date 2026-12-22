"""
3-Profile SMC Track B Live Monitor & Paper-Trade Engine.

Runs 3 winning Backtest V3 profiles in parallel alongside existing active strategies
(without modifying or disabling any existing strategy):
  1) PIVOT_50_BEP : V1_Pivot  (HTF 5 / LTF 3)   | Track B Limit | SL 0.5x ATR | BEP +1.5R ON  | TP 1:5
  2) LUX_100_OFF  : V2_LuxAlgo (Swing 50 / Int 5) | Track B Limit | SL 1.0x ATR | BEP OFF       | TP 1:5
  3) LUX_50_BEP   : V2_LuxAlgo (Swing 50 / Int 5) | Track B Limit | SL 0.5x ATR | BEP +1.5R ON  | TP 1:5

Strict Rules:
  - TF Pairs: ONLY D1_H1 (1d -> 1h) and H4_M15 (4h -> 15m). NEVER H1_M5 or M15_M1.
  - Hard Trend Filter (HTF): EMA 21 NORMAL ONLY (EMA21 > EMA50 > EMA200 for BULLISH;
    EMA21 < EMA50 < EMA200 for BEARISH). CAUTION setups are strictly skipped & pruned.
  - 3-Stage Lightweight Pipeline:
      Stage 1 (HTF close)   -> smc_watchlist (WATCHLIST, hidden from UI)
      Stage 2 (Price touch) -> LTF refinement (or 50% HTF OB fallback) -> PREPARE_FOR_ENTRY (shown in UI)
      Stage 3 (LTF CHoCH+OB)-> SIGNAL_ENTRY drafts for matching profile(s) (LUX emits BOTH LUX_100_OFF & LUX_50_BEP)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from engine.indicators.sr_detector import pivots_from_arrays
from engine.strategies.multi_strategy import SignalDraft
from engine.strategies.risk_manager import TradePlan, round_market_price
from engine.strategies.smc_ob import (
    TF_DURATION_MS,
    TF_PAIRS,
    RefinedZone,
    SmcSetupEvent,
    WatchlistZone,
    compute_sl_tp,
    detect_htf_bos_ob_at_bar,
    ensure_smc_indicators,
    evaluate_htf_ema_filter,
    find_ob_with_fvg_in_leg,
    is_htf_ob_body_invalidated,
    latest_ltf_swing_ref,
    price_touches_zone,
    refine_ltf_zone,
)
from engine.strategies.smc_ob_luxalgo import (
    _luxalgo_ltf_swing_ref,
    refine_ltf_zone_luxalgo,
    run_luxalgo_structure,
)

# Strictly 2 allowed TF pairs for 3-profile live scanner
LIVE_SMC_TF_PAIRS: tuple[str, ...] = ("D1_H1", "H4_M15")

SMC_ENGINES: tuple[str, ...] = ("V1_Pivot", "V2_LuxAlgo")


@dataclass(frozen=True)
class SmcProfileSpec:
    profile_id: str          # PIVOT_50_BEP | LUX_100_OFF | LUX_50_BEP | LUX_50_BEP_V4L | LUX_50_RR3_OFF_V4L | LUX_100_RR3_ON_V4L
    engine: str              # V1_Pivot | V2_LuxAlgo
    sl_mode: str             # SL_50_ATR | SL_100_ATR
    tp_mode: str             # TP_RR_3 | TP_RR_5
    bep_enabled: bool        # True (+1.5R -> Entry +/- 0.08%) | False
    cancel_mode: str = "ttl" # "ttl" (15 LTF bars) | "conditional" (TP_HIT / HTF_INVALIDATED)
    multi_layer: bool = False
    bep_trigger_r: float = 1.5
    bep_fee_pct: float = 0.08  # Track B Limit Open (0.02%) + Market SL/Slip (0.06%)
    tp_fee_pct: float = 0.04   # Track B Limit Open (0.02%) + Limit TP (0.02%)
    sl_fee_pct: float = 0.08
    ttl_ltf_bars: int = 15
    display_score: float = 88.0


SMC_LIVE_PROFILES: dict[str, SmcProfileSpec] = {
    # 3 Existing Live Profiles (TTL 15 bars)
    "PIVOT_50_BEP": SmcProfileSpec(
        profile_id="PIVOT_50_BEP",
        engine="V1_Pivot",
        sl_mode="SL_50_ATR",
        tp_mode="TP_RR_5",
        bep_enabled=True,
        cancel_mode="ttl",
        multi_layer=False,
    ),
    "LUX_100_OFF": SmcProfileSpec(
        profile_id="LUX_100_OFF",
        engine="V2_LuxAlgo",
        sl_mode="SL_100_ATR",
        tp_mode="TP_RR_5",
        bep_enabled=False,
        cancel_mode="ttl",
        multi_layer=False,
    ),
    "LUX_50_BEP": SmcProfileSpec(
        profile_id="LUX_50_BEP",
        engine="V2_LuxAlgo",
        sl_mode="SL_50_ATR",
        tp_mode="TP_RR_5",
        bep_enabled=True,
        cancel_mode="ttl",
        multi_layer=False,
    ),
    # 3 New V4L Profiles (Conditional Cancel TP_HIT / HTF_INVALIDATED + Multi-Layer)
    "LUX_50_BEP_V4L": SmcProfileSpec(
        profile_id="LUX_50_BEP_V4L",
        engine="V2_LuxAlgo",
        sl_mode="SL_50_ATR",
        tp_mode="TP_RR_5",
        bep_enabled=True,
        cancel_mode="conditional",
        multi_layer=True,
    ),
    "LUX_50_RR3_OFF_V4L": SmcProfileSpec(
        profile_id="LUX_50_RR3_OFF_V4L",
        engine="V2_LuxAlgo",
        sl_mode="SL_50_ATR",
        tp_mode="TP_RR_3",
        bep_enabled=False,
        cancel_mode="conditional",
        multi_layer=True,
    ),
    "LUX_100_RR3_ON_V4L": SmcProfileSpec(
        profile_id="LUX_100_RR3_ON_V4L",
        engine="V2_LuxAlgo",
        sl_mode="SL_100_ATR",
        tp_mode="TP_RR_3",
        bep_enabled=True,
        cancel_mode="conditional",
        multi_layer=True,
    ),
}

SMC_LIVE_PROFILE_IDS: frozenset[str] = frozenset(SMC_LIVE_PROFILES.keys())


@dataclass
class SmcWatchlistItem:
    symbol: str
    tf_pair: str          # D1_H1 | H4_M15
    engine: str           # V1_Pivot | V2_LuxAlgo
    direction: str        # BULLISH | BEARISH
    htf_ob_high: float
    htf_ob_low: float
    htf_bos_swing: float
    status: str = "WATCHLIST"  # WATCHLIST | PREPARE_FOR_ENTRY | SIGNAL_ENTRY
    entry_count: int = 0
    htf_ob_ts_ms: int = 0
    htf_bos_ts_ms: int = 0
    refined_ob_high: float | None = None
    refined_ob_low: float | None = None
    refined_source: str | None = None  # LTF_OB | HTF_MID_50
    refined_ltf_ob_ts_ms: int | None = None
    used_ltf_ob_ids: list[str] = field(default_factory=list)
    last_price: float | None = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def zone_key(self) -> str:
        return f"{self.engine}:{self.symbol}:{self.tf_pair}:{self.direction}:{self.htf_ob_ts_ms}"

    def to_watchlist_zone(self) -> WatchlistZone:
        return WatchlistZone(
            symbol=self.symbol,
            tf_pair=self.tf_pair,
            direction=self.direction,
            htf_ob_high=self.htf_ob_high,
            htf_ob_low=self.htf_ob_low,
            htf_bos_swing=self.htf_bos_swing,
            ema21_flag="NORMAL",
            status=self.status,
            entry_count=self.entry_count,
            htf_ob_ts_ms=self.htf_ob_ts_ms,
            htf_bos_ts_ms=self.htf_bos_ts_ms,
            refined_ob_high=self.refined_ob_high,
            refined_ob_low=self.refined_ob_low,
            refined_source=self.refined_source,
            refined_ltf_ob_ts_ms=self.refined_ltf_ob_ts_ms,
            used_ltf_ob_ids=list(self.used_ltf_ob_ids),
            last_price=self.last_price,
            created_at=self.created_at,
        )

    def to_storage_dict(self) -> dict[str, Any]:
        return {
            "zone_key": self.zone_key,
            "symbol": self.symbol,
            "tf_pair": self.tf_pair,
            "engine": self.engine,
            "direction": self.direction,
            "htf_ob_high": float(self.htf_ob_high),
            "htf_ob_low": float(self.htf_ob_low),
            "htf_bos_swing": float(self.htf_bos_swing),
            "status": self.status,
            "entry_count": int(self.entry_count),
            "htf_ob_ts_ms": int(self.htf_ob_ts_ms),
            "htf_bos_ts_ms": int(self.htf_bos_ts_ms),
            "refined_ob_high": float(self.refined_ob_high) if self.refined_ob_high is not None else None,
            "refined_ob_low": float(self.refined_ob_low) if self.refined_ob_low is not None else None,
            "refined_source": self.refined_source,
            "refined_ltf_ob_ts_ms": int(self.refined_ltf_ob_ts_ms) if self.refined_ltf_ob_ts_ms is not None else None,
            "used_ltf_ob_ids": list(self.used_ltf_ob_ids),
            "last_price": float(self.last_price) if self.last_price is not None else None,
            "created_at": self.created_at,
        }

    @classmethod
    def from_storage_dict(cls, row: dict[str, Any]) -> SmcWatchlistItem:
        return cls(
            symbol=str(row["symbol"]),
            tf_pair=str(row["tf_pair"]),
            engine=str(row["engine"]),
            direction=str(row["direction"]),
            htf_ob_high=float(row["htf_ob_high"]),
            htf_ob_low=float(row["htf_ob_low"]),
            htf_bos_swing=float(row["htf_bos_swing"]),
            status=str(row.get("status", "WATCHLIST")),
            entry_count=int(row.get("entry_count", 0)),
            htf_ob_ts_ms=int(row.get("htf_ob_ts_ms", 0)),
            htf_bos_ts_ms=int(row.get("htf_bos_ts_ms", 0)),
            refined_ob_high=float(row["refined_ob_high"]) if row.get("refined_ob_high") is not None else None,
            refined_ob_low=float(row["refined_ob_low"]) if row.get("refined_ob_low") is not None else None,
            refined_source=str(row["refined_source"]) if row.get("refined_source") else None,
            refined_ltf_ob_ts_ms=int(row["refined_ltf_ob_ts_ms"]) if row.get("refined_ltf_ob_ts_ms") is not None else None,
            used_ltf_ob_ids=list(row.get("used_ltf_ob_ids") or []),
            last_price=float(row["last_price"]) if row.get("last_price") is not None else None,
            created_at=str(row.get("created_at") or datetime.now(timezone.utc).isoformat()),
        )


def is_full_ema_aligned(ema21: float, ema50: float, ema200: float) -> str | None:
    """
    Section 3 Hard Filter (EMA 21 NORMAL ONLY):
      - BULLISH: EMA 21 > EMA 50 > EMA 200
      - BEARISH: EMA 21 < EMA 50 < EMA 200
      - Anything else (including CAUTION): None (strictly skipped)
    """
    trend_dir, flag = evaluate_htf_ema_filter(ema21, ema50, ema200)
    if trend_dir is not None and flag == "NORMAL":
        return trend_dir
    return None


def stage1_scan_htf_both_engines(
    *,
    symbol: str,
    tf_pair: str,
    htf_df: pd.DataFrame,
    existing_items: list[SmcWatchlistItem],
    cfg: dict[str, Any] | None = None,
) -> tuple[list[SmcWatchlistItem], list[str]]:
    """
    Stage 1 (runs ONLY on HTF close, reusing ONE HTF DataFrame for BOTH V1_Pivot & V2_LuxAlgo):
      - Hard filter: EMA 21 NORMAL full alignment only (CAUTION pruned/skipped).
      - Prunes zones whose HTF body close passed outer edge, EMA changed, or entry_count >= 2.
      - Detects new valid HTF OB + FVG + BOS for V1_Pivot and V2_LuxAlgo (Swing 50 / Int 5).
    """
    if tf_pair not in LIVE_SMC_TF_PAIRS:
        return list(existing_items), []
    c = cfg or {}
    max_entries = int(c.get("max_entries_per_htf_ob", 2))
    min_ema_bars = int(c.get("min_htf_ema_bars", 200))
    htf_pivot_n = int(c.get("htf_pivot_n", 5))
    max_ob_lookback = int(c.get("max_ob_lookback_bars", 15))
    lux_swing = int(c.get("luxalgo_swing_length", 50))
    lux_int = int(c.get("luxalgo_internal_length", 5))

    hdf = ensure_smc_indicators(htf_df)
    if len(hdf) < min_ema_bars + 1:
        return list(existing_items), []

    h_o = hdf["open"].to_numpy(dtype=float)
    h_h = hdf["high"].to_numpy(dtype=float)
    h_l = hdf["low"].to_numpy(dtype=float)
    h_c = hdf["close"].to_numpy(dtype=float)
    h_ts = hdf["ts_ms"].to_numpy(dtype=np.int64)
    h_e21 = hdf["ema_21"].to_numpy(dtype=float)
    h_e50 = hdf["ema_50"].to_numpy(dtype=float)
    h_e200 = hdf["ema_200"].to_numpy(dtype=float)
    last_i = len(hdf) - 1

    full_dir = is_full_ema_aligned(float(h_e21[last_i]), float(h_e50[last_i]), float(h_e200[last_i]))

    kept: dict[str, SmcWatchlistItem] = {}
    pruned_keys: list[str] = []
    for item in existing_items:
        wz = item.to_watchlist_zone()
        if item.entry_count >= max_entries or full_dir != item.direction or is_htf_ob_body_invalidated(wz, float(h_c[last_i])):
            pruned_keys.append(item.zone_key)
            continue
        if item.status == "WATCHLIST":
            if item.direction == "BULLISH" and float(h_h[last_i]) > item.htf_bos_swing:
                item.htf_bos_swing = float(h_h[last_i])
            elif item.direction == "BEARISH" and float(h_l[last_i]) < item.htf_bos_swing:
                item.htf_bos_swing = float(h_l[last_i])
        kept[item.zone_key] = item

    # If HTF is NOT EMA 21 NORMAL aligned, do not add any new watchlist zones
    if full_dir is None:
        return list(kept.values()), pruned_keys

    # Engine 1: V1_Pivot (HTF Pivot 5 + OB + FVG + BOS)
    htf_pivots = pivots_from_arrays(h_h, h_l, h_ts, htf_pivot_n)
    v1_z = detect_htf_bos_ob_at_bar(
        symbol=symbol,
        tf_pair=tf_pair,
        opens=h_o,
        highs=h_h,
        lows=h_l,
        closes=h_c,
        ts_ms=h_ts,
        ema21=h_e21,
        ema50=h_e50,
        ema200=h_e200,
        confirmed_pivots=htf_pivots,
        bar_idx=last_i,
        pivot_n=htf_pivot_n,
        max_ob_lookback=max_ob_lookback,
        min_ema_bars=min_ema_bars,
    )
    if v1_z is not None and v1_z.ema21_flag == "NORMAL" and v1_z.direction == full_dir:
        item_v1 = SmcWatchlistItem(
            symbol=symbol,
            tf_pair=tf_pair,
            engine="V1_Pivot",
            direction=v1_z.direction,
            htf_ob_high=v1_z.htf_ob_high,
            htf_ob_low=v1_z.htf_ob_low,
            htf_bos_swing=v1_z.htf_bos_swing,
            status="WATCHLIST",
            entry_count=0,
            htf_ob_ts_ms=v1_z.htf_ob_ts_ms,
            htf_bos_ts_ms=v1_z.htf_bos_ts_ms,
            created_at=v1_z.created_at,
        )
        if item_v1.zone_key not in kept:
            kept[item_v1.zone_key] = item_v1

    # Engine 2: V2_LuxAlgo (Swing 50 / Int 5 BOS + OB + FVG)
    lux_struct = run_luxalgo_structure(
        h_h, h_l, h_c, h_ts, swing_size=lux_swing, internal_size=lux_int, atr_len=200
    )
    for ob in lux_struct.obs_by_created_idx.get(last_i, ()):
        if ob.tag != "BOS" or ob.direction != full_dir or not ob.has_fvg:
            continue
        bos_swing = (
            float(np.max(h_h[ob.ob_idx : last_i + 1]))
            if ob.direction == "BULLISH"
            else float(np.min(h_l[ob.ob_idx : last_i + 1]))
        )
        item_v2 = SmcWatchlistItem(
            symbol=symbol,
            tf_pair=tf_pair,
            engine="V2_LuxAlgo",
            direction=ob.direction,
            htf_ob_high=ob.high,
            htf_ob_low=ob.low,
            htf_bos_swing=bos_swing,
            status="WATCHLIST",
            entry_count=0,
            htf_ob_ts_ms=ob.ob_ts_ms,
            htf_bos_ts_ms=int(h_ts[last_i]),
            created_at=datetime.fromtimestamp(int(h_ts[last_i]) / 1000.0, tz=timezone.utc).isoformat(),
        )
        if item_v2.zone_key not in kept:
            kept[item_v2.zone_key] = item_v2

    return list(kept.values()), pruned_keys


def _build_profile_draft(
    *,
    spec: SmcProfileSpec,
    setup: SmcSetupEvent,
    cur_c: float,
    ltf_tf: str,
    tick_size: float | None = None,
) -> SignalDraft | None:
    levels = compute_sl_tp(setup=setup, sl_mode=spec.sl_mode, tp_mode=spec.tp_mode, tick_size=tick_size)
    if levels is None:
        return None
    sl, tp_5r, rr = levels
    is_bull = setup.direction == "BULLISH"
    dir_str = "LONG" if is_bull else "SHORT"
    entry_r = round_market_price(setup.entry_price, "crypto", "up" if is_bull else "down", tick_size)
    risk = (entry_r - sl) if is_bull else (sl - entry_r)
    if risk <= 0:
        return None

    bep_trigger_px: float | None = None
    bep_sl_px: float | None = None
    if spec.bep_enabled:
        raw_trig = entry_r + spec.bep_trigger_r * risk if is_bull else entry_r - spec.bep_trigger_r * risk
        raw_bep_sl = entry_r * (1.0 + spec.bep_fee_pct / 100.0) if is_bull else entry_r * (1.0 - spec.bep_fee_pct / 100.0)
        bep_trigger_px = round_market_price(raw_trig, "crypto", "down" if is_bull else "up", tick_size)
        bep_sl_px = round_market_price(raw_bep_sl, "crypto", "up" if is_bull else "down", tick_size)

    plan = TradePlan(
        signal_close_price=cur_c,
        entry_min=entry_r,
        entry_max=entry_r,
        stop_loss=sl,
        tp1=tp_5r,
        tp2=tp_5r,
        tp3=tp_5r,
        risk_r=round(risk, 8),
        initial_rr=round(rr, 3),
        sl_distance_pct=round((risk / entry_r) * 100.0, 3),
        headroom_r=round(rr, 3),
        headroom_known=True,
    )
    tp_label = "TP 3R" if spec.tp_mode == "TP_RR_3" else "TP 5R"
    cancel_desc = (
        "Conditional Cancel (TP_HIT / HTF_INVALIDATED • Multi-Layer)"
        if spec.cancel_mode == "conditional"
        else f"TTL {spec.ttl_ltf_bars} bar {ltf_tf}"
    )
    checks = [
        {"group": "Profile", "label": f"{spec.profile_id} ({spec.engine}) • {setup.tf_pair}", "passed": True, "weight_in_combined": 0},
        {"group": "HTF Trend", "label": f"EMA 21/50/200 Full Alignment ({setup.direction})", "passed": True, "weight_in_combined": 0},
        {"group": "LTF Track B", "label": f"{setup.confirmation_kind} Limit @ {entry_r} ({cancel_desc})", "passed": True, "weight_in_combined": 0},
        {
            "group": "Risk & BEP",
            "label": (
                f"{spec.sl_mode} | {tp_label} ({tp_5r}) | BEP +1.5R @ {bep_trigger_px} -> SL {bep_sl_px}"
                if spec.bep_enabled
                else f"{spec.sl_mode} | {tp_label} ({tp_5r}) | BEP OFF"
            ),
            "passed": True,
            "weight_in_combined": 0,
        },
    ]
    ltf_minutes = {"5m": 5, "15m": 15, "1h": 60, "4h": 240}.get(ltf_tf, 15)
    # V4L conditional profiles do not expire by candle TTL (use 30d window; forward tracker handles TP_HIT/HTF_INVALIDATED)
    limit_ttl_minutes = 43200 if spec.cancel_mode == "conditional" else (spec.ttl_ltf_bars * ltf_minutes)
    layer_id = f"{spec.profile_id}:{setup.symbol}:{setup.tf_pair}:{setup.trigger_ts_ms}"
    rule_breakdown = {
        "strategy_version": spec.profile_id,
        "pipeline": "smc_3profile",
        "plan": {
            "entry_style": "zone_limit",
            "order_type": "LIMIT",
            "ttl_ltf_bars": None if spec.cancel_mode == "conditional" else spec.ttl_ltf_bars,
        },
        "smc_profile": {
            "profile_id": spec.profile_id,
            "layer_id": layer_id,
            "engine": spec.engine,
            "tf_pair": setup.tf_pair,
            "ltf_tf": ltf_tf,
            "ltf_minutes": ltf_minutes,
            "sl_mode": spec.sl_mode,
            "tp_mode": spec.tp_mode,
            "cancel_mode": spec.cancel_mode,
            "multi_layer": spec.multi_layer,
            "bep_enabled": spec.bep_enabled,
            "bep_trigger_r": spec.bep_trigger_r if spec.bep_enabled else None,
            "bep_trigger_price": bep_trigger_px,
            "bep_sl_price": bep_sl_px,
            "tp_fee_pct": spec.tp_fee_pct,
            "sl_fee_pct": spec.sl_fee_pct,
            "ttl_ltf_bars": None if spec.cancel_mode == "conditional" else spec.ttl_ltf_bars,
            "limit_ttl_bars": None if spec.cancel_mode == "conditional" else spec.ttl_ltf_bars,
            "limit_ttl_minutes": limit_ttl_minutes,
            "confirmation_kind": setup.confirmation_kind,
            "htf_ob_low": setup.htf_ob_low,
            "htf_ob_high": setup.htf_ob_high,
            "htf_ob_ts_ms": setup.htf_ob_ts_ms,
            "refined_low": setup.refined_low,
            "refined_high": setup.refined_high,
            "refined_source": setup.refined_source,
        },
        "checks": checks,
    }
    return SignalDraft(
        market="crypto",
        symbol=setup.symbol,
        strategy_type="smc_ob",
        direction=dir_str,
        timeframe=ltf_tf.upper(),
        strategy_version=spec.profile_id,
        is_delayed_beta=False,
        confidence_score=spec.display_score,
        tech_score=spec.display_score,
        context_score=50.0,
        plan=plan,
        candle_ts_ms=setup.trigger_ts_ms,
        rule_breakdown=rule_breakdown,
        chart_overlays={
            "support_zones": [{"low": setup.htf_ob_low, "high": setup.htf_ob_high, "strength": 3, "is_major": True}] if is_bull else [],
            "resistance_zones": [{"low": setup.htf_ob_low, "high": setup.htf_ob_high, "strength": 3, "is_major": True}] if not is_bull else [],
            "signal_candle_ts": setup.trigger_ts_ms,
        },
        context_available=False,
    )


def stage2_and_3_evaluate_live_item(
    *,
    item: SmcWatchlistItem,
    ltf_df: pd.DataFrame,
    params: dict[str, Any],
    tick_size: float | None = None,
) -> tuple[SmcWatchlistItem, list[SignalDraft]]:
    """
    Stage 2 + Stage 3 for one watched HTF OB item (V1_Pivot or V2_LuxAlgo):
      - Stage 2: Refines LTF OB (+ 50% HTF OB fallback) -> sets status = PREPARE_FOR_ENTRY.
      - Stage 3: Checks Track B (CHoCH + LTF OB Limit).
          * V1_Pivot   -> emits [PIVOT_50_BEP]
          * V2_LuxAlgo -> emits [LUX_100_OFF, LUX_50_BEP] simultaneously!
    """
    cfg = params.get("smc_3profile") or params.get("smc_ob") or {}
    max_entries = int(cfg.get("max_entries_per_htf_ob", 2))
    ltf_pivot_n = int(cfg.get("ltf_pivot_n", 3))
    lux_swing = int(cfg.get("luxalgo_swing_length", 50))
    lux_int = int(cfg.get("luxalgo_internal_length", 5))
    limit_ttl_bars = int(cfg.get("limit_ttl_bars", 15))

    if item.entry_count >= max_entries or ltf_df is None or len(ltf_df) < 30:
        return item, []

    htf_tf, ltf_tf = TF_PAIRS[item.tf_pair]
    htf_dur_ms = TF_DURATION_MS[htf_tf]

    ldf = ensure_smc_indicators(ltf_df)
    l_o = ldf["open"].to_numpy(dtype=float)
    l_h = ldf["high"].to_numpy(dtype=float)
    l_l = ldf["low"].to_numpy(dtype=float)
    l_c = ldf["close"].to_numpy(dtype=float)
    l_ts = ldf["ts_ms"].to_numpy(dtype=np.int64)
    l_atr = ldf["atr_14"].to_numpy(dtype=float)
    li = len(ldf) - 1

    if not np.isfinite(l_atr[li]) or float(l_atr[li]) <= 0:
        return item, []

    cur_c = float(l_c[li])
    cur_atr = float(l_atr[li])
    item.last_price = cur_c
    wz = item.to_watchlist_zone()

    lux_ltf = None
    if item.engine == "V2_LuxAlgo":
        lux_ltf = run_luxalgo_structure(l_h, l_l, l_c, l_ts, swing_size=lux_swing, internal_size=lux_int, atr_len=200)
        ref: RefinedZone = refine_ltf_zone_luxalgo(
            zone=wz,
            ltf_struct=lux_ltf,
            ltf_highs=l_h,
            ltf_lows=l_l,
            ltf_ts=l_ts,
            htf_dur_ms=htf_dur_ms,
            current_ltf_idx=li,
        )
    else:
        ref = refine_ltf_zone(
            zone=wz,
            ltf_opens=l_o,
            ltf_highs=l_h,
            ltf_lows=l_l,
            ltf_closes=l_c,
            ltf_ts=l_ts,
            htf_dur_ms=htf_dur_ms,
            current_ltf_idx=li,
        )

    item.refined_ob_low = ref.low
    item.refined_ob_high = ref.high
    item.refined_source = ref.source
    item.refined_ltf_ob_ts_ms = ref.ltf_ob_ts_ms
    item.status = "PREPARE_FOR_ENTRY"

    # Must have touched refined zone within recent window (last 12 LTF bars)
    recent_lo = max(0, li - 11)
    touched_refined = any(
        price_touches_zone(float(l_l[k]), float(l_h[k]), ref.low, ref.high) for k in range(recent_lo, li + 1)
    )
    if not touched_refined:
        return item, []

    setup: SmcSetupEvent | None = None

    if item.engine == "V1_Pivot":
        ltf_pivots = pivots_from_arrays(l_h, l_l, l_ts, ltf_pivot_n)
        confirmed_ltf = [p for p in ltf_pivots if p.index + ltf_pivot_n <= li]
        target = "HIGH" if item.direction == "BULLISH" else "LOW"
        opp = [p for p in confirmed_ltf if p.kind == target]
        if opp:
            opp_piv = opp[-1]
            prev_c = float(l_c[li - 1])
            choch_ok = (
                (cur_c > opp_piv.price and prev_c <= opp_piv.price)
                if item.direction == "BULLISH"
                else (cur_c < opp_piv.price and prev_c >= opp_piv.price)
            )
            if choch_ok:
                choch_ob_idx = find_ob_with_fvg_in_leg(
                    l_o, l_h, l_l, l_c, direction=item.direction, bos_idx=li, max_lookback=12
                )
                if choch_ob_idx is not None:
                    ltf_ob_id = f"CHOCH_OB:{int(l_ts[choch_ob_idx])}"
                    if ltf_ob_id not in item.used_ltf_ob_ids:
                        entry_px = (
                            float(l_h[choch_ob_idx]) if item.direction == "BULLISH" else float(l_l[choch_ob_idx])
                        )
                        if item.direction == "BULLISH" and entry_px >= cur_c:
                            entry_px = (float(l_h[choch_ob_idx]) + float(l_l[choch_ob_idx])) / 2.0
                        elif item.direction == "BEARISH" and entry_px <= cur_c:
                            entry_px = (float(l_h[choch_ob_idx]) + float(l_l[choch_ob_idx])) / 2.0
                        valid_pullback = (entry_px < cur_c) if item.direction == "BULLISH" else (entry_px > cur_c)
                        if valid_pullback:
                            swing_ref = latest_ltf_swing_ref(
                                direction=item.direction,
                                confirmed_ltf_pivots=confirmed_ltf,
                                ltf_lows=l_l,
                                ltf_highs=l_h,
                                current_idx=li,
                                entry_price=entry_px,
                                pivot_n=ltf_pivot_n,
                            )
                            setup = SmcSetupEvent(
                                symbol=item.symbol,
                                tf_pair=item.tf_pair,
                                track="B",
                                direction=item.direction,
                                order_type="LIMIT",
                                entry_price=entry_px,
                                trigger_idx=li,
                                trigger_ts_ms=int(l_ts[li]),
                                ltf_ob_id=ltf_ob_id,
                                swing_ref=swing_ref,
                                atr_ltf=cur_atr,
                                ema21_flag="NORMAL",
                                htf_ob_low=item.htf_ob_low,
                                htf_ob_high=item.htf_ob_high,
                                htf_bos_swing=item.htf_bos_swing,
                                htf_ob_ts_ms=item.htf_ob_ts_ms,
                                refined_low=float(l_l[choch_ob_idx]),
                                refined_high=float(l_h[choch_ob_idx]),
                                refined_source="LTF_OB",
                                is_abnormal_candle=False,
                                confirmation_kind="CHOCH_OB",
                                ttl_bars=limit_ttl_bars,
                            )
    else:
        assert lux_ltf is not None
        choch_ob = (
            lux_ltf.internal_choch_bull_ob.get(li)
            if item.direction == "BULLISH"
            else lux_ltf.internal_choch_bear_ob.get(li)
        )
        if choch_ob is not None:
            ltf_ob_id = f"LUX_CHOCH_OB:{choch_ob.ob_ts_ms}"
            if ltf_ob_id not in item.used_ltf_ob_ids:
                entry_px = choch_ob.high if item.direction == "BULLISH" else choch_ob.low
                if item.direction == "BULLISH" and entry_px >= cur_c:
                    entry_px = (choch_ob.high + choch_ob.low) / 2.0
                elif item.direction == "BEARISH" and entry_px <= cur_c:
                    entry_px = (choch_ob.high + choch_ob.low) / 2.0
                valid_pullback = (entry_px < cur_c) if item.direction == "BULLISH" else (entry_px > cur_c)
                if valid_pullback:
                    swing_ref = _luxalgo_ltf_swing_ref(
                        direction=item.direction,
                        ltf_struct=lux_ltf,
                        ltf_lows=l_l,
                        ltf_highs=l_h,
                        current_idx=li,
                        entry_price=entry_px,
                    )
                    setup = SmcSetupEvent(
                        symbol=item.symbol,
                        tf_pair=item.tf_pair,
                        track="B",
                        direction=item.direction,
                        order_type="LIMIT",
                        entry_price=entry_px,
                        trigger_idx=li,
                        trigger_ts_ms=int(l_ts[li]),
                        ltf_ob_id=ltf_ob_id,
                        swing_ref=swing_ref,
                        atr_ltf=cur_atr,
                        ema21_flag="NORMAL",
                        htf_ob_low=item.htf_ob_low,
                        htf_ob_high=item.htf_ob_high,
                        htf_bos_swing=item.htf_bos_swing,
                        htf_ob_ts_ms=item.htf_ob_ts_ms,
                        refined_low=choch_ob.low,
                        refined_high=choch_ob.high,
                        refined_source="LTF_OB",
                        is_abnormal_candle=False,
                        confirmation_kind="LUXALGO_CHOCH_OB",
                        ttl_bars=limit_ttl_bars,
                    )

    if setup is None:
        return item, []

    matching_specs = [sp for sp in SMC_LIVE_PROFILES.values() if sp.engine == item.engine]
    drafts: list[SignalDraft] = []
    for spec in matching_specs:
        d = _build_profile_draft(spec=spec, setup=setup, cur_c=cur_c, ltf_tf=ltf_tf, tick_size=tick_size)
        if d is not None:
            drafts.append(d)

    if drafts:
        item.used_ltf_ob_ids.append(setup.ltf_ob_id)
        item.entry_count += 1
        item.status = "SIGNAL_ENTRY"
    return item, drafts
