"""
SMC Order Block + Engulfing (Track A) / CHoCH + LTF OB (Track B) Strategy Module.

100% deterministic, zero look-ahead, crypto-only module that coexists alongside
existing v1.1, v1.0 intraday, and trend-0.1 strategies without modifying them.

3-Stage Live Pipeline:
  Stage 1 (HTF close)  : Scan HTF (1d/4h/1h) for valid OB + FVG + BOS aligned with EMA 50/200 -> WATCHLIST
  Stage 2 (Price touch): When price enters HTF OB -> LTF refinement (or 50% HTF OB fallback) -> PREPARE_FOR_ENTRY
  Stage 3 (LTF trigger): Track A (Engulfing + abnormal-candle Fib 50% limit) or Track B (CHoCH + LTF OB limit) -> SIGNAL_ENTRY
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from engine.evaluation.simulator import compute_round_trip_fees_r
from engine.indicators.sr_detector import PivotPoint, pivots_from_arrays
from engine.indicators.ta_core import add_core_indicators
from engine.providers.base import Candle
from engine.strategies.multi_strategy import SignalDraft
from engine.strategies.risk_manager import TradePlan, round_market_price

# Strictly 3 allowed Cross-TF pairs (never M15 -> M1)
TF_PAIRS: dict[str, tuple[str, str]] = {
    "D1_H1": ("1d", "1h"),
    "H4_M15": ("4h", "15m"),
    "H1_M5": ("1h", "5m"),
}

TF_DURATION_MS: dict[str, int] = {
    "5m": 5 * 60 * 1000,
    "15m": 15 * 60 * 1000,
    "1h": 60 * 60 * 1000,
    "4h": 4 * 60 * 60 * 1000,
    "1d": 24 * 60 * 60 * 1000,
}

TRACKS: tuple[str, ...] = ("A", "B")
SL_MODES: tuple[str, ...] = ("SL_50_ATR", "SL_100_ATR")
TP_MODES: tuple[str, ...] = ("TP_RR_2", "TP_RR_3", "TP_RR_5", "TP_FIBO_786")

SMC_MATRIX_COMBOS: list[tuple[str, str, str]] = [
    (track, sl_mode, tp_mode)
    for track in TRACKS
    for sl_mode in SL_MODES
    for tp_mode in TP_MODES
]


@dataclass
class WatchlistZone:
    symbol: str
    tf_pair: str  # D1_H1 | H4_M15 | H1_M5
    direction: str  # BULLISH | BEARISH
    htf_ob_high: float
    htf_ob_low: float
    htf_bos_swing: float
    ema21_flag: str  # NORMAL | CAUTION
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
        return f"{self.symbol}:{self.tf_pair}:{self.direction}:{self.htf_ob_ts_ms}"

    def to_storage_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "tf_pair": self.tf_pair,
            "direction": self.direction,
            "htf_ob_high": float(self.htf_ob_high),
            "htf_ob_low": float(self.htf_ob_low),
            "htf_bos_swing": float(self.htf_bos_swing),
            "ema21_flag": self.ema21_flag,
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
    def from_storage_dict(cls, row: dict[str, Any]) -> WatchlistZone:
        return cls(
            symbol=str(row["symbol"]),
            tf_pair=str(row["tf_pair"]),
            direction=str(row["direction"]),
            htf_ob_high=float(row["htf_ob_high"]),
            htf_ob_low=float(row["htf_ob_low"]),
            htf_bos_swing=float(row["htf_bos_swing"]),
            ema21_flag=str(row.get("ema21_flag", "NORMAL")),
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


@dataclass(frozen=True)
class RefinedZone:
    low: float
    high: float
    mid: float
    source: str  # LTF_OB | HTF_MID_50
    ltf_ob_ts_ms: int | None


@dataclass(frozen=True)
class SmcSetupEvent:
    symbol: str
    tf_pair: str
    track: str  # A | B
    direction: str  # BULLISH | BEARISH
    order_type: str  # MARKET | LIMIT
    entry_price: float
    trigger_idx: int
    trigger_ts_ms: int
    ltf_ob_id: str
    swing_ref: float
    atr_ltf: float
    ema21_flag: str  # NORMAL | CAUTION
    htf_ob_low: float
    htf_ob_high: float
    htf_bos_swing: float
    htf_ob_ts_ms: int
    refined_low: float
    refined_high: float
    refined_source: str
    is_abnormal_candle: bool
    confirmation_kind: str  # STRONG_ENGULFING | WEAK_ENGULFING_CONFIRMED | CHOCH_OB
    ttl_bars: int


@dataclass(frozen=True)
class SmcTradeResult:
    symbol: str
    tf_pair: str
    track: str
    sl_mode: str
    tp_mode: str
    direction: str
    order_type: str
    ema21_flag: str
    confirmation_kind: str
    is_abnormal_candle: bool
    trigger_ts_ms: int
    entry_price: float
    fill_price: float | None
    stop_loss: float
    take_profit: float
    planned_rr: float
    outcome: str  # TP | SL | CANCELED | OPEN
    gross_r: float
    fees_r: float
    realized_r: float
    bars_held: int
    exit_ts_ms: int | None


def ensure_smc_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Adds EMA 21/50/200 and ATR 14 on closed candles without look-ahead."""
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if "atr_14" not in out.columns or "ema_50" not in out.columns or "ema_200" not in out.columns:
        out = add_core_indicators(out)
    if "ema_21" not in out.columns:
        out["ema_21"] = out["close"].astype(float).ewm(span=21, adjust=False).mean()
    return out


def evaluate_htf_ema_filter(
    ema21: float, ema50: float, ema200: float
) -> tuple[str | None, str]:
    """
    Section 3B:
      Hard filter: EMA 50 > EMA 200 -> BULLISH; EMA 50 < EMA 200 -> BEARISH.
      Early warning (EMA 21):
        - NORMAL  : EMA 21 > EMA 50 > EMA 200 (BULLISH) or EMA 21 < EMA 50 < EMA 200 (BEARISH)
        - CAUTION : EMA 50 > EMA 200 but EMA 21 <= EMA 50 (or mirror for BEARISH)
    """
    if not (np.isfinite(ema21) and np.isfinite(ema50) and np.isfinite(ema200)):
        return None, "CAUTION"
    if ema50 > ema200:
        flag = "NORMAL" if ema21 > ema50 else "CAUTION"
        return "BULLISH", flag
    if ema50 < ema200:
        flag = "NORMAL" if ema21 < ema50 else "CAUTION"
        return "BEARISH", flag
    return None, "CAUTION"


def has_fvg_at(highs: np.ndarray, lows: np.ndarray, idx: int, direction: str) -> bool:
    """3-candle Fair Value Gap (Imbalance) completed at bar `idx` (wick[idx-2] does not touch wick[idx])."""
    if idx < 2 or idx >= len(highs):
        return False
    if direction == "BULLISH":
        return float(lows[idx]) > float(highs[idx - 2])
    return float(highs[idx]) < float(lows[idx - 2])


def fvg_gap_bounds(highs: np.ndarray, lows: np.ndarray, idx: int, direction: str) -> tuple[float, float] | None:
    if not has_fvg_at(highs, lows, idx, direction):
        return None
    if direction == "BULLISH":
        return float(highs[idx - 2]), float(lows[idx])
    return float(highs[idx]), float(lows[idx - 2])


def find_ob_with_fvg_in_leg(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    *,
    direction: str,
    bos_idx: int,
    max_lookback: int = 15,
) -> int | None:
    """
    Finds the last opposing candle before the impulsive move ending at `bos_idx`
    that is MANDATORILY followed by a same-direction FVG (imbalance) on or before `bos_idx`.
    Returns the OB candle index or None.
    """
    lo_bound = max(0, bos_idx - max_lookback)
    fvg_indices = [
        k for k in range(max(2, lo_bound + 2), bos_idx + 1) if has_fvg_at(highs, lows, k, direction)
    ]
    if not fvg_indices:
        return None

    # Walk backwards from the earliest/strongest FVG origin inside the impulse leg
    # Looking for the last opposing candle immediately preceding an FVG in this BOS leg.
    for ob_idx in range(bos_idx - 1, lo_bound - 1, -1):
        is_opposing = (
            float(closes[ob_idx]) < float(opens[ob_idx])
            if direction == "BULLISH"
            else float(closes[ob_idx]) > float(opens[ob_idx])
        )
        if not is_opposing:
            continue
        # Must be followed by an FVG starting at or after ob_idx (candle1 >= ob_idx)
        if any((k - 2) >= ob_idx for k in fvg_indices):
            return ob_idx
    return None


def is_htf_ob_body_invalidated(zone: WatchlistZone, htf_close: float) -> bool:
    """
    Section 2 / 3D: HTF OB is invalidated ONLY when HTF candle BODY CLOSE passes the outer edge.
    Long wicks piercing the OB do NOT invalidate the zone.
    """
    if zone.direction == "BULLISH":
        return htf_close < zone.htf_ob_low
    return htf_close > zone.htf_ob_high


def should_prune_watchlist_zone(
    zone: WatchlistZone,
    *,
    htf_close: float,
    htf_trend_dir: str | None,
    max_entries: int = 2,
) -> tuple[bool, str | None]:
    """Checks all 3 mandatory pruning rules for Stage 1 WATCHLIST."""
    if zone.entry_count >= max_entries:
        return True, "max_entries_reached"
    if htf_trend_dir != zone.direction:
        return True, "ema_trend_flipped"
    if is_htf_ob_body_invalidated(zone, htf_close):
        return True, "htf_body_close_invalidated"
    return False, None


def detect_htf_bos_ob_at_bar(
    *,
    symbol: str,
    tf_pair: str,
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    ts_ms: np.ndarray,
    ema21: np.ndarray,
    ema50: np.ndarray,
    ema200: np.ndarray,
    confirmed_pivots: list[PivotPoint],
    bar_idx: int,
    pivot_n: int = 5,
    max_ob_lookback: int = 15,
    min_ema_bars: int = 200,
) -> WatchlistZone | None:
    """
    Strictly causal check at closed HTF bar `bar_idx`:
      1. EMA 50/200 hard trend filter + EMA 21 NORMAL/CAUTION flag.
      2. Close breaks latest confirmed HTF Pivot-5 swing (p.index + pivot_n <= bar_idx)
         AND previous bar had NOT already closed past that same pivot (fresh BOS).
      3. Impulsive leg contains last opposing candle (OB) + mandatory FVG.
    """
    if bar_idx < min_ema_bars or bar_idx < 2 * pivot_n + 2:
        return None
    direction, ema21_flag = evaluate_htf_ema_filter(
        float(ema21[bar_idx]), float(ema50[bar_idx]), float(ema200[bar_idx])
    )
    if direction is None:
        return None

    target_kind = "HIGH" if direction == "BULLISH" else "LOW"
    eligible = [p for p in confirmed_pivots if p.kind == target_kind and p.index + pivot_n <= bar_idx]
    if not eligible:
        return None
    last_pivot = eligible[-1]

    c_now = float(closes[bar_idx])
    c_prev = float(closes[bar_idx - 1])
    if direction == "BULLISH":
        if not (c_now > last_pivot.price and c_prev <= last_pivot.price):
            return None
    else:
        if not (c_now < last_pivot.price and c_prev >= last_pivot.price):
            return None

    ob_idx = find_ob_with_fvg_in_leg(
        opens, highs, lows, closes, direction=direction, bos_idx=bar_idx, max_lookback=max_ob_lookback
    )
    if ob_idx is None:
        return None

    ob_high = float(highs[ob_idx])
    ob_low = float(lows[ob_idx])
    if ob_high <= ob_low:
        return None

    bos_swing = (
        float(np.max(highs[ob_idx : bar_idx + 1]))
        if direction == "BULLISH"
        else float(np.min(lows[ob_idx : bar_idx + 1]))
    )
    return WatchlistZone(
        symbol=symbol,
        tf_pair=tf_pair,
        direction=direction,
        htf_ob_high=ob_high,
        htf_ob_low=ob_low,
        htf_bos_swing=bos_swing,
        ema21_flag=ema21_flag,
        status="WATCHLIST",
        entry_count=0,
        htf_ob_ts_ms=int(ts_ms[ob_idx]),
        htf_bos_ts_ms=int(ts_ms[bar_idx]),
        created_at=datetime.fromtimestamp(int(ts_ms[bar_idx]) / 1000.0, tz=timezone.utc).isoformat(),
    )


def refine_ltf_zone(
    *,
    zone: WatchlistZone,
    ltf_opens: np.ndarray,
    ltf_highs: np.ndarray,
    ltf_lows: np.ndarray,
    ltf_closes: np.ndarray,
    ltf_ts: np.ndarray,
    htf_dur_ms: int,
    current_ltf_idx: int,
) -> RefinedZone:
    """
    Section 3C (LTF Refinement):
      Zooms into LTF candles inside the HTF OB creation window (up to BOS) that lie within
      [htf_ob_low, htf_ob_high], finds LTF OB candles followed by an FVG/Imbalance still
      open/unmitigated before `current_ltf_idx`, prioritizing the most extreme open imbalance.
      Fallback: if no valid LTF OB or LTF OB wider than HTF OB -> 50% level of HTF OB.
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
    if i1 - i0 < 3:
        return fallback

    candidates: list[tuple[float, float, float, int]] = []  # (extreme_sort_key, low, high, ts)
    for k in range(i0, i1 - 2):
        is_opposing = (
            float(ltf_closes[k]) < float(ltf_opens[k])
            if zone.direction == "BULLISH"
            else float(ltf_closes[k]) > float(ltf_opens[k])
        )
        if not is_opposing:
            continue
        ob_lo = float(ltf_lows[k])
        ob_hi = float(ltf_highs[k])
        if ob_hi <= ob_lo:
            continue
        # Must lie within HTF OB range and not be wider than HTF OB
        if ob_lo < zone.htf_ob_low - 1e-12 or ob_hi > zone.htf_ob_high + 1e-12:
            continue
        if (ob_hi - ob_lo) > htf_width + 1e-12:
            continue

        # Must be followed immediately by an LTF FVG (k, k+1, k+2) or (k+1, k+2, k+3)
        fvg_k = None
        for fk in (k + 2, k + 3):
            if fk < i1 and has_fvg_at(ltf_highs, ltf_lows, fk, zone.direction):
                fvg_k = fk
                break
        if fvg_k is None:
            continue

        # Check if the FVG / OB remained unmitigated before the current arrival window
        # (bars strictly between fvg_k+1 and current_ltf_idx-1)
        gap = fvg_gap_bounds(ltf_highs, ltf_lows, fvg_k, zone.direction)
        if gap is None:
            continue
        gap_lo, gap_hi = gap
        mitigated = False
        check_end = max(fvg_k + 1, current_ltf_idx - 1)
        if check_end > fvg_k + 1:
            if zone.direction == "BULLISH":
                if float(np.min(ltf_lows[fvg_k + 1 : check_end])) <= gap_lo:
                    mitigated = True
            else:
                if float(np.max(ltf_highs[fvg_k + 1 : check_end])) >= gap_hi:
                    mitigated = True
        if mitigated:
            continue

        # Prioritize most extreme open imbalance (lowest for BULLISH, highest for BEARISH)
        sort_key = ob_lo if zone.direction == "BULLISH" else -ob_hi
        candidates.append((sort_key, ob_lo, ob_hi, int(ltf_ts[k])))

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


def price_touches_zone(low: float, high: float, zone_low: float, zone_high: float) -> bool:
    return high >= zone_low and low <= zone_high


def check_engulfing_bar(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    idx: int,
    direction: str,
) -> str | None:
    """
    Section 3E (Track A):
      - STRONG: opposing candle at idx-1, current candle closes past prior WICK
                (Close > High[1] for BULLISH; Close < Low[1] for BEARISH)
      - WEAK  : opposing candle at idx-1, current candle closes past prior BODY
                but NOT past wick (Close > Open[1] and Close <= High[1] for BULLISH; mirror for BEARISH)
    """
    if idx < 1:
        return None
    o0, c0 = float(opens[idx]), float(closes[idx])
    o1, h1, l1, c1 = float(opens[idx - 1]), float(highs[idx - 1]), float(lows[idx - 1]), float(closes[idx - 1])
    if direction == "BULLISH":
        if not (c1 < o1 and c0 > o0):
            return None
        if c0 > h1:
            return "STRONG"
        if c0 > o1 and c0 <= h1:
            return "WEAK"
        return None
    else:
        if not (c1 > o1 and c0 < o0):
            return None
        if c0 < l1:
            return "STRONG"
        if c0 < o1 and c0 >= l1:
            return "WEAK"
        return None


def check_weak_engulfing_continuation(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    idx: int,
    direction: str,
) -> bool:
    """Checks 1 continuation candle immediately after a Weak Engulfing (idx-1)."""
    if idx < 1:
        return False
    o0, c0 = float(opens[idx]), float(closes[idx])
    if direction == "BULLISH":
        return c0 > o0 and c0 > float(highs[idx - 1])
    return c0 < o0 and c0 < float(lows[idx - 1])


def latest_ltf_swing_ref(
    *,
    direction: str,
    confirmed_ltf_pivots: list[PivotPoint],
    ltf_lows: np.ndarray,
    ltf_highs: np.ndarray,
    current_idx: int,
    entry_price: float,
    pivot_n: int = 3,
    fallback_bars: int = 12,
) -> float:
    """
    Returns latest confirmed LTF Pivot-3 swing low (BULLISH) / high (BEARISH) for SL.
    Falls back to recent local sweep extreme if no confirmed pivot sits on the protective side of entry.
    """
    target = "LOW" if direction == "BULLISH" else "HIGH"
    for p in reversed(confirmed_ltf_pivots):
        if p.kind != target or p.index + pivot_n > current_idx:
            continue
        if direction == "BULLISH" and p.price < entry_price:
            return p.price
        if direction == "BEARISH" and p.price > entry_price:
            return p.price
    lo_i = max(0, current_idx - fallback_bars)
    if direction == "BULLISH":
        return float(np.min(ltf_lows[lo_i : current_idx + 1]))
    return float(np.max(ltf_highs[lo_i : current_idx + 1]))


def compute_sl_tp(
    *,
    setup: SmcSetupEvent,
    sl_mode: str,
    tp_mode: str,
    tick_size: float | None = None,
) -> tuple[float, float, float] | None:
    """
    Section 3F:
      - Spread = 0 (not added to Entry or SL)
      - SL_50_ATR  : LTF swing +/- 0.5 * ATR_ltf
      - SL_100_ATR : LTF swing +/- 1.0 * ATR_ltf
      - TP_RR_2 / TP_RR_3 / TP_RR_5 : fixed 1:2, 1:3, 1:5
      - TP_FIBO_786: Fibo 78.6% from HTF OB extreme toward HTF BOS swing
    Returns (stop_loss, take_profit, planned_rr) or None if geometrically invalid.
    """
    if setup.atr_ltf <= 0 or setup.entry_price <= 0:
        return None
    atr_mult = 0.5 if sl_mode == "SL_50_ATR" else 1.0
    is_bull = setup.direction == "BULLISH"

    raw_sl = (
        setup.swing_ref - atr_mult * setup.atr_ltf
        if is_bull
        else setup.swing_ref + atr_mult * setup.atr_ltf
    )
    if raw_sl <= 0:
        return None
    sl = round_market_price(raw_sl, "crypto", "down" if is_bull else "up", tick_size)
    entry = round_market_price(setup.entry_price, "crypto", "up" if is_bull else "down", tick_size)

    risk = (entry - sl) if is_bull else (sl - entry)
    if risk <= 0:
        return None

    if tp_mode == "TP_RR_2":
        raw_tp = entry + 2.0 * risk if is_bull else entry - 2.0 * risk
    elif tp_mode == "TP_RR_3":
        raw_tp = entry + 3.0 * risk if is_bull else entry - 3.0 * risk
    elif tp_mode == "TP_RR_5":
        raw_tp = entry + 5.0 * risk if is_bull else entry - 5.0 * risk
    elif tp_mode == "TP_FIBO_786":
        if is_bull:
            span = setup.htf_bos_swing - setup.htf_ob_low
            if span <= 0:
                return None
            raw_tp = setup.htf_ob_low + 0.786 * span
        else:
            span = setup.htf_ob_high - setup.htf_bos_swing
            if span <= 0:
                return None
            raw_tp = setup.htf_ob_high - 0.786 * span
    else:
        raise ValueError(f"Unknown tp_mode: {tp_mode!r}")

    if raw_tp <= 0:
        return None
    tp = round_market_price(raw_tp, "crypto", "down" if is_bull else "up", tick_size)
    reward = (tp - entry) if is_bull else (entry - tp)
    if reward <= 0:
        return None
    rr = reward / risk
    return sl, tp, rr


def simulate_smc_trade(
    *,
    setup: SmcSetupEvent,
    sl_mode: str,
    tp_mode: str,
    future_candles: list[Candle],
    fees_cfg: dict[str, Any] | None = None,
    tick_size: float | None = None,
) -> SmcTradeResult | None:
    """
    Simulates a single SMC OB setup on subsequent closed LTF candles:
      - MARKET: fills at open of first future bar (spread = 0).
      - LIMIT : waits up to setup.ttl_bars (15) LTF bars; if not hit -> CANCELED.
      - Exit  : single TP or SL, conservative SL-first on same-candle hit, standard crypto fees deducted.
    """
    levels = compute_sl_tp(setup=setup, sl_mode=sl_mode, tp_mode=tp_mode, tick_size=tick_size)
    if levels is None or not future_candles:
        return None
    sl, tp, planned_rr = levels
    is_bull = setup.direction == "BULLISH"

    fill_idx: int | None = None
    fill_price: float | None = None

    if setup.order_type == "MARKET":
        fill_idx = 0
        fill_price = float(future_candles[0].open)
        # If open already gapped past SL on market order, still mark filled -> stops out on bar 0
    else:
        ttl = max(1, int(setup.ttl_bars))
        for j, c in enumerate(future_candles[:ttl]):
            if is_bull:
                if c.low <= setup.entry_price:
                    fill_idx = j
                    fill_price = min(float(c.open), setup.entry_price)
                    break
            else:
                if c.high >= setup.entry_price:
                    fill_idx = j
                    fill_price = max(float(c.open), setup.entry_price)
                    break
        if fill_idx is None or fill_price is None:
            return SmcTradeResult(
                symbol=setup.symbol,
                tf_pair=setup.tf_pair,
                track=setup.track,
                sl_mode=sl_mode,
                tp_mode=tp_mode,
                direction=setup.direction,
                order_type=setup.order_type,
                ema21_flag=setup.ema21_flag,
                confirmation_kind=setup.confirmation_kind,
                is_abnormal_candle=setup.is_abnormal_candle,
                trigger_ts_ms=setup.trigger_ts_ms,
                entry_price=setup.entry_price,
                fill_price=None,
                stop_loss=sl,
                take_profit=tp,
                planned_rr=round(planned_rr, 3),
                outcome="CANCELED",
                gross_r=0.0,
                fees_r=0.0,
                realized_r=0.0,
                bars_held=0,
                exit_ts_ms=None,
            )

    r_plan = (setup.entry_price - sl) if is_bull else (sl - setup.entry_price)
    if r_plan <= 0:
        return None
    fees_r = compute_round_trip_fees_r(
        market="crypto",
        fill_price=fill_price,
        r_unit=r_plan,
        fees_cfg=fees_cfg,
    )

    for k in range(fill_idx, len(future_candles)):
        c = future_candles[k]
        sl_hit = (c.low <= sl) if is_bull else (c.high >= sl)
        tp_hit = (c.high >= tp) if is_bull else (c.low <= tp)

        if sl_hit:
            # Conservative: SL wins if both hit on same bar
            exit_px = min(float(c.open), sl) if (is_bull and float(c.open) < sl) else (
                max(float(c.open), sl) if ((not is_bull) and float(c.open) > sl) else sl
            )
            gross_r = ((exit_px - fill_price) / r_plan) if is_bull else ((fill_price - exit_px) / r_plan)
            return SmcTradeResult(
                symbol=setup.symbol,
                tf_pair=setup.tf_pair,
                track=setup.track,
                sl_mode=sl_mode,
                tp_mode=tp_mode,
                direction=setup.direction,
                order_type=setup.order_type,
                ema21_flag=setup.ema21_flag,
                confirmation_kind=setup.confirmation_kind,
                is_abnormal_candle=setup.is_abnormal_candle,
                trigger_ts_ms=setup.trigger_ts_ms,
                entry_price=setup.entry_price,
                fill_price=fill_price,
                stop_loss=sl,
                take_profit=tp,
                planned_rr=round(planned_rr, 3),
                outcome="SL",
                gross_r=round(gross_r, 4),
                fees_r=fees_r,
                realized_r=round(gross_r - fees_r, 4),
                bars_held=k - fill_idx + 1,
                exit_ts_ms=c.ts_ms,
            )

        if tp_hit:
            gross_r = ((tp - fill_price) / r_plan) if is_bull else ((fill_price - tp) / r_plan)
            return SmcTradeResult(
                symbol=setup.symbol,
                tf_pair=setup.tf_pair,
                track=setup.track,
                sl_mode=sl_mode,
                tp_mode=tp_mode,
                direction=setup.direction,
                order_type=setup.order_type,
                ema21_flag=setup.ema21_flag,
                confirmation_kind=setup.confirmation_kind,
                is_abnormal_candle=setup.is_abnormal_candle,
                trigger_ts_ms=setup.trigger_ts_ms,
                entry_price=setup.entry_price,
                fill_price=fill_price,
                stop_loss=sl,
                take_profit=tp,
                planned_rr=round(planned_rr, 3),
                outcome="TP",
                gross_r=round(gross_r, 4),
                fees_r=fees_r,
                realized_r=round(gross_r - fees_r, 4),
                bars_held=k - fill_idx + 1,
                exit_ts_ms=c.ts_ms,
            )

    return SmcTradeResult(
        symbol=setup.symbol,
        tf_pair=setup.tf_pair,
        track=setup.track,
        sl_mode=sl_mode,
        tp_mode=tp_mode,
        direction=setup.direction,
        order_type=setup.order_type,
        ema21_flag=setup.ema21_flag,
        confirmation_kind=setup.confirmation_kind,
        is_abnormal_candle=setup.is_abnormal_candle,
        trigger_ts_ms=setup.trigger_ts_ms,
        entry_price=setup.entry_price,
        fill_price=fill_price,
        stop_loss=sl,
        take_profit=tp,
        planned_rr=round(planned_rr, 3),
        outcome="OPEN",
        gross_r=0.0,
        fees_r=fees_r,
        realized_r=0.0,
        bars_held=len(future_candles) - fill_idx,
        exit_ts_ms=None,
    )


def scan_symbol_smc_setups(
    *,
    symbol: str,
    tf_pair: str,
    htf_df: pd.DataFrame,
    ltf_df: pd.DataFrame,
    track: str,
    cfg: dict[str, Any] | None = None,
) -> list[SmcSetupEvent]:
    """
    Full strictly-causal historical scanner for one (symbol, tf_pair, track).
    Produces SmcSetupEvent list that can then be evaluated across all 2 SL x 4 TP = 8 combinations.
    """
    if tf_pair not in TF_PAIRS:
        raise ValueError(f"Invalid tf_pair {tf_pair!r}; allowed: {list(TF_PAIRS)}")
    if track not in TRACKS:
        raise ValueError(f"Invalid track {track!r}; allowed: {TRACKS}")
    if htf_df is None or ltf_df is None or len(htf_df) < 215 or len(ltf_df) < 50:
        return []

    c = cfg or {}
    htf_pivot_n = int(c.get("htf_pivot_n", 5))
    ltf_pivot_n = int(c.get("ltf_pivot_n", 3))
    max_ob_lookback = int(c.get("max_ob_lookback_bars", 15))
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

    h_o = hdf["open"].to_numpy(dtype=float)
    h_h = hdf["high"].to_numpy(dtype=float)
    h_l = hdf["low"].to_numpy(dtype=float)
    h_c = hdf["close"].to_numpy(dtype=float)
    h_ts = hdf["ts_ms"].to_numpy(dtype=np.int64)
    h_close_ts = h_ts + htf_dur_ms
    h_e21 = hdf["ema_21"].to_numpy(dtype=float)
    h_e50 = hdf["ema_50"].to_numpy(dtype=float)
    h_e200 = hdf["ema_200"].to_numpy(dtype=float)
    htf_pivots = pivots_from_arrays(h_h, h_l, h_ts, htf_pivot_n)

    l_o = ldf["open"].to_numpy(dtype=float)
    l_h = ldf["high"].to_numpy(dtype=float)
    l_l = ldf["low"].to_numpy(dtype=float)
    l_c = ldf["close"].to_numpy(dtype=float)
    l_ts = ldf["ts_ms"].to_numpy(dtype=np.int64)
    l_close_ts = l_ts + ltf_dur_ms
    l_atr = ldf["atr_14"].to_numpy(dtype=float)
    ltf_pivots = pivots_from_arrays(l_h, l_l, l_ts, ltf_pivot_n)

    # Index LTF pivots by confirmation bar (index + ltf_pivot_n) for O(1) causal streaming
    ltf_piv_by_confirm: dict[int, list[PivotPoint]] = {}
    for p in ltf_pivots:
        ltf_piv_by_confirm.setdefault(p.index + ltf_pivot_n, []).append(p)
    confirmed_ltf_pivots: list[PivotPoint] = []
    last_ltf_piv_high: PivotPoint | None = None
    last_ltf_piv_low: PivotPoint | None = None

    # Active HTF watchlist zones keyed by zone_key
    watchlist: dict[str, WatchlistZone] = {}
    # Per-zone LTF runtime tracking
    zone_touch_bar: dict[str, int] = {}
    zone_weak_engulf_bar: dict[str, int] = {}
    zone_last_choch_piv_idx: dict[str, int] = {}
    zone_refined: dict[str, RefinedZone] = {}

    setups: list[SmcSetupEvent] = []
    htf_ptr = 0
    n_htf = len(h_ts)

    for li in range(len(l_ts)):
        t_now = int(l_close_ts[li])

        # Advance newly confirmed LTF pivots up to `li` (strictly causal: p.index + 3 <= li)
        if li in ltf_piv_by_confirm:
            for p in ltf_piv_by_confirm[li]:
                confirmed_ltf_pivots.append(p)
                if p.kind == "HIGH":
                    last_ltf_piv_high = p
                else:
                    last_ltf_piv_low = p

        # Stage 1: Advance all HTF bars that closed on or before `t_now`
        while htf_ptr < n_htf and int(h_close_ts[htf_ptr]) <= t_now:
            hi = htf_ptr
            htf_ptr += 1
            trend_dir, ema_flag = evaluate_htf_ema_filter(
                float(h_e21[hi]), float(h_e50[hi]), float(h_e200[hi])
            )

            # Update existing watchlist zones & prune invalidated ones
            to_remove: list[str] = []
            for zkey, z in watchlist.items():
                z.ema21_flag = ema_flag
                # Update htf_bos_swing causally if impulse extends before pullback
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
                zone_last_choch_piv_idx.pop(zkey, None)
                zone_refined.pop(zkey, None)

            # Detect new valid HTF OB + FVG + BOS at closed HTF bar `hi`
            new_z = detect_htf_bos_ob_at_bar(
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
                bar_idx=hi,
                pivot_n=htf_pivot_n,
                max_ob_lookback=max_ob_lookback,
                min_ema_bars=min_ema_bars,
            )
            if new_z is not None and new_z.zone_key not in watchlist:
                watchlist[new_z.zone_key] = new_z

        if not watchlist or li < 20 or not np.isfinite(l_atr[li]) or float(l_atr[li]) <= 0:
            continue

        cur_l = float(l_l[li])
        cur_h = float(l_h[li])
        cur_c = float(l_c[li])
        cur_o = float(l_o[li])
        cur_atr = float(l_atr[li])

        # Stage 2 & Stage 3 on currently watched HTF OB zones
        for zkey in list(watchlist.keys()):
            z = watchlist.get(zkey)
            if z is None or z.entry_count >= max_entries:
                continue

            # Stage 2: Check if price entered HTF OB -> refine LTF zone & promote to PREPARE_FOR_ENTRY
            touched_htf = price_touches_zone(cur_l, cur_h, z.htf_ob_low, z.htf_ob_high)
            if touched_htf:
                if zkey not in zone_refined:
                    ref = refine_ltf_zone(
                        zone=z,
                        ltf_opens=l_o,
                        ltf_highs=l_h,
                        ltf_lows=l_l,
                        ltf_closes=l_c,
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

            # Stage 3: Track A (Engulfing + Abnormal-candle Fib 50% Limit)
            if track == "A":
                ltf_ob_id = (
                    f"LTF_OB:{ref.ltf_ob_ts_ms}"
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

                swing_ref = latest_ltf_swing_ref(
                    direction=z.direction,
                    confirmed_ltf_pivots=confirmed_ltf_pivots,
                    ltf_lows=l_l,
                    ltf_highs=l_h,
                    current_idx=li,
                    entry_price=entry_px,
                    pivot_n=ltf_pivot_n,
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

            # Stage 3: Track B (LTF CHoCH + Valid LTF OB & FVG -> Limit Order, TTL 15)
            else:
                opp_piv = last_ltf_piv_high if z.direction == "BULLISH" else last_ltf_piv_low
                if opp_piv is None or opp_piv.index == zone_last_choch_piv_idx.get(zkey):
                    continue
                # Fresh close break of opposing LTF Pivot-3 swing
                prev_c = float(l_c[li - 1])
                choch_ok = (
                    (cur_c > opp_piv.price and prev_c <= opp_piv.price)
                    if z.direction == "BULLISH"
                    else (cur_c < opp_piv.price and prev_c >= opp_piv.price)
                )
                if not choch_ok:
                    continue

                choch_ob_idx = find_ob_with_fvg_in_leg(
                    l_o, l_h, l_l, l_c, direction=z.direction, bos_idx=li, max_lookback=12
                )
                if choch_ob_idx is None:
                    continue

                ltf_ob_id = f"CHOCH_OB:{int(l_ts[choch_ob_idx])}"
                if ltf_ob_id in z.used_ltf_ob_ids:
                    continue

                # Limit order at near edge of the new LTF OB
                entry_px = float(l_h[choch_ob_idx]) if z.direction == "BULLISH" else float(l_l[choch_ob_idx])
                # Ensure limit price sits on pullback side of current close
                if z.direction == "BULLISH" and entry_px >= cur_c:
                    entry_px = (float(l_h[choch_ob_idx]) + float(l_l[choch_ob_idx])) / 2.0
                    if entry_px >= cur_c:
                        continue
                if z.direction == "BEARISH" and entry_px <= cur_c:
                    entry_px = (float(l_h[choch_ob_idx]) + float(l_l[choch_ob_idx])) / 2.0
                    if entry_px <= cur_c:
                        continue

                swing_ref = latest_ltf_swing_ref(
                    direction=z.direction,
                    confirmed_ltf_pivots=confirmed_ltf_pivots,
                    ltf_lows=l_l,
                    ltf_highs=l_h,
                    current_idx=li,
                    entry_price=entry_px,
                    pivot_n=ltf_pivot_n,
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
                        refined_low=float(l_l[choch_ob_idx]),
                        refined_high=float(l_h[choch_ob_idx]),
                        refined_source="LTF_OB",
                        is_abnormal_candle=False,
                        confirmation_kind="CHOCH_OB",
                        ttl_bars=limit_ttl_bars,
                    )
                )
                zone_last_choch_piv_idx[zkey] = opp_piv.index
                z.used_ltf_ob_ids.append(ltf_ob_id)
                z.entry_count += 1
                z.status = "SIGNAL_ENTRY"
                zone_touch_bar.pop(zkey, None)
                if z.entry_count >= max_entries:
                    watchlist.pop(zkey, None)

    return setups


def stage1_update_htf_watchlist(
    *,
    symbol: str,
    tf_pair: str,
    htf_df: pd.DataFrame,
    existing_zones: list[WatchlistZone],
    cfg: dict[str, Any] | None = None,
) -> tuple[list[WatchlistZone], list[str]]:
    """
    Live Stage 1 (called ONLY when a new HTF candle closes):
      - Evaluates pruning rules on existing zones for (symbol, tf_pair).
      - Detects any newly formed valid HTF OB + FVG + BOS on the latest closed HTF bar.
    Returns (active_zones, pruned_zone_keys).
    """
    c = cfg or {}
    htf_pivot_n = int(c.get("htf_pivot_n", 5))
    max_ob_lookback = int(c.get("max_ob_lookback_bars", 15))
    max_entries = int(c.get("max_entries_per_htf_ob", 2))
    min_ema_bars = int(c.get("min_htf_ema_bars", 200))

    hdf = ensure_smc_indicators(htf_df)
    if len(hdf) < min_ema_bars + 1:
        return list(existing_zones), []

    h_o = hdf["open"].to_numpy(dtype=float)
    h_h = hdf["high"].to_numpy(dtype=float)
    h_l = hdf["low"].to_numpy(dtype=float)
    h_c = hdf["close"].to_numpy(dtype=float)
    h_ts = hdf["ts_ms"].to_numpy(dtype=np.int64)
    h_e21 = hdf["ema_21"].to_numpy(dtype=float)
    h_e50 = hdf["ema_50"].to_numpy(dtype=float)
    h_e200 = hdf["ema_200"].to_numpy(dtype=float)
    last_i = len(hdf) - 1

    trend_dir, ema_flag = evaluate_htf_ema_filter(
        float(h_e21[last_i]), float(h_e50[last_i]), float(h_e200[last_i])
    )

    kept: dict[str, WatchlistZone] = {}
    pruned_keys: list[str] = []
    for z in existing_zones:
        z.ema21_flag = ema_flag
        if z.status == "WATCHLIST":
            if z.direction == "BULLISH" and float(h_h[last_i]) > z.htf_bos_swing:
                z.htf_bos_swing = float(h_h[last_i])
            elif z.direction == "BEARISH" and float(h_l[last_i]) < z.htf_bos_swing:
                z.htf_bos_swing = float(h_l[last_i])
        prune, _ = should_prune_watchlist_zone(
            z, htf_close=float(h_c[last_i]), htf_trend_dir=trend_dir, max_entries=max_entries
        )
        if prune:
            pruned_keys.append(z.zone_key)
        else:
            kept[z.zone_key] = z

    htf_pivots = pivots_from_arrays(h_h, h_l, h_ts, htf_pivot_n)
    new_z = detect_htf_bos_ob_at_bar(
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
    if new_z is not None and new_z.zone_key not in kept:
        kept[new_z.zone_key] = new_z

    return list(kept.values()), pruned_keys


def stage2_and_3_evaluate_zone_live(
    *,
    zone: WatchlistZone,
    ltf_df: pd.DataFrame,
    params: dict[str, Any],
    tick_size: float | None = None,
) -> tuple[WatchlistZone, SignalDraft | None]:
    """
    Live Stage 2 + Stage 3 (called ONLY when price touches/approaches a WATCHLIST HTF OB):
      - Stage 2: Refines LTF OB (or 50% HTF OB fallback) and sets status = PREPARE_FOR_ENTRY.
      - Stage 3: Checks latest closed LTF candle for Track A or Track B confirmation -> SignalDraft.
    """
    cfg = params.get("smc_ob") or {}
    ltf_pivot_n = int(cfg.get("ltf_pivot_n", 3))
    abnormal_atr_mult = float(cfg.get("abnormal_candle_atr_mult", 2.0))
    limit_ttl_bars = int(cfg.get("limit_ttl_bars", 15))
    max_entries = int(cfg.get("max_entries_per_htf_ob", 2))
    live_track = str(cfg.get("live_track", "A")).upper()
    live_sl_mode = str(cfg.get("live_sl_mode", "SL_50_ATR"))
    live_tp_mode = str(cfg.get("live_tp_mode", "TP_RR_2"))
    version = str(cfg.get("version", "smc-ob-0.1"))

    if zone.entry_count >= max_entries or ltf_df is None or len(ltf_df) < 25:
        return zone, None

    htf_tf, ltf_tf = TF_PAIRS[zone.tf_pair]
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
        return zone, None

    zone.last_price = float(l_c[li])
    ref = refine_ltf_zone(
        zone=zone,
        ltf_opens=l_o,
        ltf_highs=l_h,
        ltf_lows=l_l,
        ltf_closes=l_c,
        ltf_ts=l_ts,
        htf_dur_ms=htf_dur_ms,
        current_ltf_idx=li,
    )
    zone.refined_ob_low = ref.low
    zone.refined_ob_high = ref.high
    zone.refined_source = ref.source
    zone.refined_ltf_ob_ts_ms = ref.ltf_ob_ts_ms
    zone.status = "PREPARE_FOR_ENTRY"

    # Must have touched refined zone in recent window (last 6 LTF bars)
    recent_lo = max(0, li - 5)
    touched_refined = any(
        price_touches_zone(float(l_l[k]), float(l_h[k]), ref.low, ref.high) for k in range(recent_lo, li + 1)
    )
    if not touched_refined:
        return zone, None

    ltf_pivots = pivots_from_arrays(l_h, l_l, l_ts, ltf_pivot_n)
    confirmed_ltf = [p for p in ltf_pivots if p.index + ltf_pivot_n <= li]

    setup: SmcSetupEvent | None = None
    cur_o, cur_h, cur_l, cur_c, cur_atr = (
        float(l_o[li]), float(l_h[li]), float(l_l[li]), float(l_c[li]), float(l_atr[li])
    )

    if live_track == "A":
        ltf_ob_id = (
            f"LTF_OB:{ref.ltf_ob_ts_ms}"
            if ref.ltf_ob_ts_ms is not None
            else f"MID50:{zone.htf_ob_ts_ms}:{int(l_ts[li])}"
        )
        if ltf_ob_id in zone.used_ltf_ob_ids:
            return zone, None

        conf_kind: str | None = None
        eng_now = check_engulfing_bar(l_o, l_h, l_l, l_c, li, zone.direction)
        if eng_now == "STRONG":
            conf_kind = "STRONG_ENGULFING"
        else:
            eng_prev = check_engulfing_bar(l_o, l_h, l_l, l_c, li - 1, zone.direction)
            if eng_prev == "WEAK" and check_weak_engulfing_continuation(l_o, l_h, l_l, l_c, li, zone.direction):
                conf_kind = "WEAK_ENGULFING_CONFIRMED"

        if conf_kind:
            is_abnormal = abs(cur_c - cur_o) > abnormal_atr_mult * cur_atr
            order_type = "LIMIT" if is_abnormal else "MARKET"
            entry_px = ((cur_h + cur_l) / 2.0) if is_abnormal else cur_c
            swing_ref = latest_ltf_swing_ref(
                direction=zone.direction,
                confirmed_ltf_pivots=confirmed_ltf,
                ltf_lows=l_l,
                ltf_highs=l_h,
                current_idx=li,
                entry_price=entry_px,
                pivot_n=ltf_pivot_n,
            )
            setup = SmcSetupEvent(
                symbol=zone.symbol,
                tf_pair=zone.tf_pair,
                track="A",
                direction=zone.direction,
                order_type=order_type,
                entry_price=entry_px,
                trigger_idx=li,
                trigger_ts_ms=int(l_ts[li]),
                ltf_ob_id=ltf_ob_id,
                swing_ref=swing_ref,
                atr_ltf=cur_atr,
                ema21_flag=zone.ema21_flag,
                htf_ob_low=zone.htf_ob_low,
                htf_ob_high=zone.htf_ob_high,
                htf_bos_swing=zone.htf_bos_swing,
                htf_ob_ts_ms=zone.htf_ob_ts_ms,
                refined_low=ref.low,
                refined_high=ref.high,
                refined_source=ref.source,
                is_abnormal_candle=is_abnormal,
                confirmation_kind=conf_kind,
                ttl_bars=limit_ttl_bars if is_abnormal else 0,
            )
    else:
        target = "HIGH" if zone.direction == "BULLISH" else "LOW"
        opp = [p for p in confirmed_ltf if p.kind == target]
        if opp:
            opp_piv = opp[-1]
            prev_c = float(l_c[li - 1])
            choch_ok = (
                (cur_c > opp_piv.price and prev_c <= opp_piv.price)
                if zone.direction == "BULLISH"
                else (cur_c < opp_piv.price and prev_c >= opp_piv.price)
            )
            if choch_ok:
                choch_ob_idx = find_ob_with_fvg_in_leg(
                    l_o, l_h, l_l, l_c, direction=zone.direction, bos_idx=li, max_lookback=12
                )
                if choch_ob_idx is not None:
                    ltf_ob_id = f"CHOCH_OB:{int(l_ts[choch_ob_idx])}"
                    if ltf_ob_id not in zone.used_ltf_ob_ids:
                        entry_px = (
                            float(l_h[choch_ob_idx]) if zone.direction == "BULLISH" else float(l_l[choch_ob_idx])
                        )
                        swing_ref = latest_ltf_swing_ref(
                            direction=zone.direction,
                            confirmed_ltf_pivots=confirmed_ltf,
                            ltf_lows=l_l,
                            ltf_highs=l_h,
                            current_idx=li,
                            entry_price=entry_px,
                            pivot_n=ltf_pivot_n,
                        )
                        setup = SmcSetupEvent(
                            symbol=zone.symbol,
                            tf_pair=zone.tf_pair,
                            track="B",
                            direction=zone.direction,
                            order_type="LIMIT",
                            entry_price=entry_px,
                            trigger_idx=li,
                            trigger_ts_ms=int(l_ts[li]),
                            ltf_ob_id=ltf_ob_id,
                            swing_ref=swing_ref,
                            atr_ltf=cur_atr,
                            ema21_flag=zone.ema21_flag,
                            htf_ob_low=zone.htf_ob_low,
                            htf_ob_high=zone.htf_ob_high,
                            htf_bos_swing=zone.htf_bos_swing,
                            htf_ob_ts_ms=zone.htf_ob_ts_ms,
                            refined_low=float(l_l[choch_ob_idx]),
                            refined_high=float(l_h[choch_ob_idx]),
                            refined_source="LTF_OB",
                            is_abnormal_candle=False,
                            confirmation_kind="CHOCH_OB",
                            ttl_bars=limit_ttl_bars,
                        )

    if setup is None:
        return zone, None

    levels = compute_sl_tp(setup=setup, sl_mode=live_sl_mode, tp_mode=live_tp_mode, tick_size=tick_size)
    if levels is None:
        return zone, None
    sl, tp, rr = levels
    is_bull = setup.direction == "BULLISH"
    direction_str = "LONG" if is_bull else "SHORT"
    entry_r = round_market_price(setup.entry_price, "crypto", "up" if is_bull else "down", tick_size)
    risk = abs(entry_r - sl)
    sgn = 1.0 if is_bull else -1.0
    tp2 = round_market_price(entry_r + sgn * max(rr + 1.0, 3.0) * risk, "crypto", "down" if is_bull else "up", tick_size)
    tp3 = round_market_price(entry_r + sgn * max(rr + 2.0, 5.0) * risk, "crypto", "down" if is_bull else "up", tick_size)

    score = float(cfg.get("score_normal", 85.0)) if setup.ema21_flag == "NORMAL" else float(cfg.get("score_caution", 70.0))
    plan = TradePlan(
        signal_close_price=cur_c,
        entry_min=entry_r,
        entry_max=entry_r,
        stop_loss=sl,
        tp1=tp,
        tp2=tp2,
        tp3=tp3,
        risk_r=round(risk, 8),
        initial_rr=round(rr, 3),
        sl_distance_pct=round((risk / entry_r) * 100.0, 3),
        headroom_r=round(rr, 3),
        headroom_known=True,
    )
    rule_breakdown = {
        "strategy_version": version,
        "pipeline": "smc_ob",
        "plan": {
            "entry_style": "zone_limit" if setup.order_type == "LIMIT" else "market_confirm",
            "order_type": setup.order_type,
            "ttl_ltf_bars": setup.ttl_bars,
        },
        "smc_ob": {
            "tf_pair": setup.tf_pair,
            "track": setup.track,
            "sl_mode": live_sl_mode,
            "tp_mode": live_tp_mode,
            "ema21_flag": setup.ema21_flag,
            "confirmation_kind": setup.confirmation_kind,
            "is_abnormal_candle": setup.is_abnormal_candle,
            "refined_source": setup.refined_source,
            "htf_ob_low": setup.htf_ob_low,
            "htf_ob_high": setup.htf_ob_high,
            "htf_bos_swing": setup.htf_bos_swing,
        },
        "checks": [
            {"group": "HTF Trend", "label": f"EMA 50/200 {setup.direction} • EMA21={setup.ema21_flag}", "passed": setup.ema21_flag == "NORMAL", "weight_in_combined": 0},
            {"group": "HTF OB", "label": f"{setup.tf_pair} OB+FVG+BOS [{setup.htf_ob_low} - {setup.htf_ob_high}]", "passed": True, "weight_in_combined": 0},
            {"group": "LTF Confirm", "label": f"Track {setup.track} {setup.confirmation_kind} ({setup.order_type})", "passed": True, "weight_in_combined": 0},
            {"group": "Risk Plan", "label": f"{live_sl_mode} / {live_tp_mode} (R:R 1:{round(rr, 2)})", "passed": True, "weight_in_combined": 0},
        ],
    }
    draft = SignalDraft(
        market="crypto",
        symbol=zone.symbol,
        strategy_type="smc_ob",
        direction=direction_str,
        timeframe=ltf_tf.upper(),
        strategy_version=version,
        is_delayed_beta=False,
        confidence_score=score,
        tech_score=score,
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
    zone.used_ltf_ob_ids.append(setup.ltf_ob_id)
    zone.entry_count += 1
    zone.status = "SIGNAL_ENTRY"
    return zone, draft
