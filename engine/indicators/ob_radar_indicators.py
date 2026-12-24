"""
Deterministic OB Radar Indicators (100% causal, zero look-ahead bias).

Ports 4 TradingView Pine Script indicators + 3 native technical indicators:
  1. OB Source #1: Order Blocks & Breaker Blocks [LuxAlgo] (`Order_Blocks_&_Breaker_Blocks.txt`)
  2. OB Source #2: Order Block Detector [LuxAlgo Volume Pivot] (`Order_Block_Detector.txt`)
  3. OB Source #3: Smart Money Concepts [LuxAlgo] (`SMC_Lux_Algo.txt`) -> max +1 point per indicator
  4. Stoch RSI (`Stoch_RSI.txt`): %K / %D + OVERSOLD / OVERBOUGHT / NEUTRAL
  5. Native Ichimoku Cloud (9/26/52): Kumo, Kumo Twist, TK cross, non-call context
  6. Native ADX (+DI / -DI): Wilder(14) trend strength & sideways/choppy filter
  7. Native EMA 21, EMA 50, EMA 200: multi-level trend alignment
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from engine.indicators.ta_core import atr, ema, rsi
from engine.strategies.smc_ob_luxalgo import run_luxalgo_structure

OB_SOURCE_BREAKER = "OB_BREAKER"
OB_SOURCE_DETECTOR = "OB_DETECTOR"
OB_SOURCE_LUXALGO = "SMC_LUXALGO"


@dataclass(frozen=True)
class DetectedOB:
    source: str            # OB_BREAKER | OB_DETECTOR | SMC_LUXALGO
    direction: str         # BULLISH | BEARISH
    low: float
    high: float
    origin_ts_ms: int
    origin_idx: int
    breaker: bool = False
    break_ts_ms: int | None = None
    subtype: str = ""      # e.g., "swing" | "internal" | "volume_pivot" | "breaker"


@dataclass(frozen=True)
class StochRsiSnapshot:
    k: float
    d: float
    label: str             # OVERSOLD | OVERBOUGHT | NEUTRAL


@dataclass(frozen=True)
class IchimokuSnapshot:
    tenkan: float
    kijun: float
    senkou_a: float
    senkou_b: float
    future_a: float
    future_b: float
    price_vs_kumo: str     # ABOVE_KUMO | INSIDE_KUMO | BELOW_KUMO
    kumo_bias: str         # BULLISH | BEARISH
    kumo_twist: str        # BULLISH_TWIST | BEARISH_TWIST | NONE
    tk_cross: str          # BULL | BEAR | FLAT
    context: str           # non-call descriptive summary

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenkan": round(self.tenkan, 6),
            "kijun": round(self.kijun, 6),
            "senkou_a": round(self.senkou_a, 6),
            "senkou_b": round(self.senkou_b, 6),
            "future_a": round(self.future_a, 6),
            "future_b": round(self.future_b, 6),
            "price_vs_kumo": self.price_vs_kumo,
            "kumo_bias": self.kumo_bias,
            "kumo_twist": self.kumo_twist,
            "tk_cross": self.tk_cross,
            "context": self.context,
        }


@dataclass(frozen=True)
class AdxDiSnapshot:
    adx: float
    plus_di: float
    minus_di: float
    regime: str            # STRONG_TREND | WEAK_TREND | SIDEWAYS


@dataclass(frozen=True)
class EmaStackSnapshot:
    ema_21: float
    ema_50: float
    ema_200: float
    alignment: str         # BULL_FULL | BULL_CAUTION | BEAR_FULL | BEAR_CAUTION | MIXED


# ---------------------------------------------------------------------------
# 1. OB Source #1 — Order Blocks & Breaker Blocks [LuxAlgo]
# ---------------------------------------------------------------------------
def detect_ob_breaker_blocks(
    df: pd.DataFrame,
    *,
    length: int = 10,
    show_bull: int = 3,
    show_bear: int = 3,
    use_body: bool = False,
) -> list[DetectedOB]:
    """
    Causal port of `Order Blocks & Breaker Blocks.txt` (LuxAlgo).
    Preserves `breaker=True` on zones whose body close broke the outer edge so the
    caller can flag `BROKEN` + Breaker polarity flip without losing the zone.
    """
    n = len(df)
    if n < length + 5:
        return []

    opens = df["open"].to_numpy(dtype=float)
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    ts_ms = df["ts_ms"].to_numpy(dtype=np.int64)

    max_arr = np.maximum(closes, opens) if use_body else highs
    min_arr = np.minimum(closes, opens) if use_body else lows

    os_val = 0
    top_y = np.nan
    top_x = -1
    top_crossed = False
    btm_y = np.nan
    btm_x = -1
    btm_crossed = False

    bullish_obs: list[dict[str, Any]] = []
    bearish_obs: list[dict[str, Any]] = []

    for i in range(length, n):
        # ta.highest(length) / ta.lowest(length) over [i-length+1 .. i]
        upper = float(np.max(highs[i - length + 1 : i + 1]))
        lower = float(np.min(lows[i - length + 1 : i + 1]))
        prev_os = os_val
        if highs[i - length] > upper:
            os_val = 0
        elif lows[i - length] < lower:
            os_val = 1

        if os_val == 0 and prev_os != 0:
            top_y = float(highs[i - length])
            top_x = i - length
            top_crossed = False
        if os_val == 1 and prev_os != 1:
            btm_y = float(lows[i - length])
            btm_x = i - length
            btm_crossed = False

        # Bullish OB formation on close > top.y
        if np.isfinite(top_y) and closes[i] > top_y and not top_crossed:
            top_crossed = True
            span = i - top_x
            if span >= 2:
                # Pine: for j = 1 to (n - top.x) - 1  => bar index k = i - j
                minima = float(max_arr[i - 1])
                maxima = float(min_arr[i - 1])
                loc_idx = i - 1
                for j in range(1, span):
                    k = i - j
                    if min_arr[k] <= minima:
                        minima = float(min_arr[k])
                        maxima = float(max_arr[k])
                        loc_idx = k
                if maxima > minima:
                    bullish_obs.insert(
                        0,
                        {
                            "top": maxima,
                            "btm": minima,
                            "idx": loc_idx,
                            "ts_ms": int(ts_ms[loc_idx]),
                            "breaker": False,
                            "break_ts_ms": None,
                        },
                    )

        # Bullish OB breaker & removal
        if bullish_obs:
            body_lo = float(min(closes[i], opens[i]))
            for idx in range(len(bullish_obs) - 1, -1, -1):
                el = bullish_obs[idx]
                if not el["breaker"]:
                    if body_lo < el["btm"]:
                        el["breaker"] = True
                        el["break_ts_ms"] = int(ts_ms[i])
                else:
                    if closes[i] > el["top"]:
                        bullish_obs.pop(idx)

        # Bearish OB formation on close < btm.y
        if np.isfinite(btm_y) and closes[i] < btm_y and not btm_crossed:
            btm_crossed = True
            span = i - btm_x
            if span >= 2:
                minima = float(min_arr[i - 1])
                maxima = float(max_arr[i - 1])
                loc_idx = i - 1
                for j in range(1, span):
                    k = i - j
                    if max_arr[k] >= maxima:
                        maxima = float(max_arr[k])
                        minima = float(min_arr[k])
                        loc_idx = k
                if maxima > minima:
                    bearish_obs.insert(
                        0,
                        {
                            "top": maxima,
                            "btm": minima,
                            "idx": loc_idx,
                            "ts_ms": int(ts_ms[loc_idx]),
                            "breaker": False,
                            "break_ts_ms": None,
                        },
                    )

        # Bearish OB breaker & removal
        if bearish_obs:
            body_hi = float(max(closes[i], opens[i]))
            for idx in range(len(bearish_obs) - 1, -1, -1):
                el = bearish_obs[idx]
                if not el["breaker"]:
                    if body_hi > el["top"]:
                        el["breaker"] = True
                        el["break_ts_ms"] = int(ts_ms[i])
                else:
                    if closes[i] < el["btm"]:
                        bearish_obs.pop(idx)

    out: list[DetectedOB] = []
    for el in bullish_obs[:show_bull]:
        out.append(
            DetectedOB(
                source=OB_SOURCE_BREAKER,
                direction="BULLISH",
                low=float(el["btm"]),
                high=float(el["top"]),
                origin_ts_ms=int(el["ts_ms"]),
                origin_idx=int(el["idx"]),
                breaker=bool(el["breaker"]),
                break_ts_ms=el["break_ts_ms"],
                subtype="breaker" if el["breaker"] else "ob",
            )
        )
    for el in bearish_obs[:show_bear]:
        out.append(
            DetectedOB(
                source=OB_SOURCE_BREAKER,
                direction="BEARISH",
                low=float(el["btm"]),
                high=float(el["top"]),
                origin_ts_ms=int(el["ts_ms"]),
                origin_idx=int(el["idx"]),
                breaker=bool(el["breaker"]),
                break_ts_ms=el["break_ts_ms"],
                subtype="breaker" if el["breaker"] else "ob",
            )
        )
    return out


# ---------------------------------------------------------------------------
# 2. OB Source #2 — Order Block Detector [LuxAlgo Volume Pivot]
# ---------------------------------------------------------------------------
def detect_ob_volume_detector(
    df: pd.DataFrame,
    *,
    length: int = 5,
    bull_ext_last: int = 3,
    bear_ext_last: int = 3,
    mitigation: str = "Wick",
) -> list[DetectedOB]:
    """
    Causal port of `Order Block Detector.txt` (LuxAlgo).
    Detects volume pivot highs (`ta.pivothigh(volume, length, length)`) paired with
    swing oscillator `os` (`1` = Bullish OB `[low, hl2]`, `0` = Bearish OB `[hl2, high]`),
    mitigated via Wick (`ta.lowest(length)` / `ta.highest(length)`) or Close.
    """
    n = len(df)
    if n < 2 * length + 2:
        return []

    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    vols = df["volume"].to_numpy(dtype=float)
    hl2 = (highs + lows) * 0.5
    ts_ms = df["ts_ms"].to_numpy(dtype=np.int64)

    os_val = 0
    bull_obs: list[dict[str, Any]] = []
    bear_obs: list[dict[str, Any]] = []
    use_close = mitigation.lower() == "close"

    for i in range(2 * length, n):
        upper = float(np.max(highs[i - length + 1 : i + 1]))
        lower = float(np.min(lows[i - length + 1 : i + 1]))
        target_bull = float(np.min(closes[i - length + 1 : i + 1])) if use_close else lower
        target_bear = float(np.max(closes[i - length + 1 : i + 1])) if use_close else upper

        if highs[i - length] > upper:
            os_val = 0
        elif lows[i - length] < lower:
            os_val = 1

        # Strict causal ta.pivothigh(volume, length, length) centered at p = i - length
        p = i - length
        v_p = vols[p]
        left_ok = bool(np.all(v_p >= vols[p - length : p]))
        right_ok = bool(np.all(v_p > vols[p + 1 : p + length + 1]))
        phv = left_ok and right_ok and v_p > 0.0

        if phv and os_val == 1:
            top = float(hl2[p])
            btm = float(lows[p])
            if top > btm:
                bull_obs.insert(0, {"top": top, "btm": btm, "idx": p, "ts_ms": int(ts_ms[p])})
        elif phv and os_val == 0:
            top = float(highs[p])
            btm = float(hl2[p])
            if top > btm:
                bear_obs.insert(0, {"top": top, "btm": btm, "idx": p, "ts_ms": int(ts_ms[p])})

        # Remove mitigated order blocks
        bull_obs = [el for el in bull_obs if not (target_bull < el["btm"])]
        bear_obs = [el for el in bear_obs if not (target_bear > el["top"])]

    out: list[DetectedOB] = []
    for el in bull_obs[:bull_ext_last]:
        out.append(
            DetectedOB(
                source=OB_SOURCE_DETECTOR,
                direction="BULLISH",
                low=float(el["btm"]),
                high=float(el["top"]),
                origin_ts_ms=int(el["ts_ms"]),
                origin_idx=int(el["idx"]),
                subtype="volume_pivot",
            )
        )
    for el in bear_obs[:bear_ext_last]:
        out.append(
            DetectedOB(
                source=OB_SOURCE_DETECTOR,
                direction="BEARISH",
                low=float(el["btm"]),
                high=float(el["top"]),
                origin_ts_ms=int(el["ts_ms"]),
                origin_idx=int(el["idx"]),
                subtype="volume_pivot",
            )
        )
    return out


# ---------------------------------------------------------------------------
# 3. OB Source #3 — Smart Money Concepts [LuxAlgo]
# ---------------------------------------------------------------------------
def detect_ob_smc_luxalgo(
    df: pd.DataFrame,
    *,
    swing_size: int = 50,
    internal_size: int = 5,
    atr_len: int = 200,
    max_per_kind: int = 5,
    mitigation: str = "Close",
) -> list[DetectedOB]:
    """
    Causal port of `SMC Lux Algo.txt` order blocks (both internal & swing).
    When scored in OB Radar, multiple LuxAlgo OBs overlapping the same zone count as
    at most 1 point (`SMC_LUXALGO` source).
    """
    n = len(df)
    if n < max(internal_size + 5, 25):
        return []

    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    ts_ms = df["ts_ms"].to_numpy(dtype=np.int64)

    eff_swing = min(swing_size, max(10, n // 3))
    struct = run_luxalgo_structure(
        highs,
        lows,
        closes,
        ts_ms,
        swing_size=eff_swing,
        internal_size=internal_size,
        atr_len=min(atr_len, max(14, n - 1)),
    )

    use_close = mitigation.lower() == "close"
    active_by_kind: dict[str, list[DetectedOB]] = {"internal": [], "swing": []}

    for i in range(n):
        # Add newly created OBs at bar i
        for ob in struct.obs_by_created_idx.get(i, []):
            active_by_kind[ob.kind].insert(
                0,
                DetectedOB(
                    source=OB_SOURCE_LUXALGO,
                    direction=ob.direction,
                    low=float(ob.low),
                    high=float(ob.high),
                    origin_ts_ms=int(ob.ob_ts_ms),
                    origin_idx=int(ob.ob_idx),
                    subtype=ob.kind,
                ),
            )
            if len(active_by_kind[ob.kind]) > 100:
                active_by_kind[ob.kind].pop()

        # Mitigate existing OBs on bar i (LuxAlgo deleteOrderBlocks)
        bull_src = closes[i] if use_close else lows[i]
        bear_src = closes[i] if use_close else highs[i]
        for kind in ("internal", "swing"):
            kept: list[DetectedOB] = []
            for item in active_by_kind[kind]:
                if item.direction == "BULLISH" and bull_src < item.low:
                    continue
                if item.direction == "BEARISH" and bear_src > item.high:
                    continue
                kept.append(item)
            active_by_kind[kind] = kept

    return active_by_kind["internal"][:max_per_kind] + active_by_kind["swing"][:max_per_kind]


# ---------------------------------------------------------------------------
# 4. Stochastic RSI (`Stoch_RSI.txt`)
# ---------------------------------------------------------------------------
def compute_stoch_rsi(
    close: pd.Series,
    *,
    rsi_len: int = 14,
    stoch_len: int = 14,
    smooth_k: int = 3,
    smooth_d: int = 3,
) -> StochRsiSnapshot:
    """Exact port of `Stoch_RSI.txt`: rsi(14), stoch(14), sma(k,3), sma(d,3)."""
    if len(close) < rsi_len + stoch_len + smooth_k:
        return StochRsiSnapshot(k=50.0, d=50.0, label="NEUTRAL")

    r = rsi(close, rsi_len)
    lowest_r = r.rolling(stoch_len, min_periods=stoch_len).min()
    highest_r = r.rolling(stoch_len, min_periods=stoch_len).max()
    denom = (highest_r - lowest_r).replace(0.0, np.nan)
    stoch_raw = (100.0 * (r - lowest_r) / denom).fillna(50.0)
    k_series = stoch_raw.rolling(smooth_k, min_periods=1).mean()
    d_series = k_series.rolling(smooth_d, min_periods=1).mean()

    k_val = float(np.clip(k_series.iloc[-1], 0.0, 100.0))
    d_val = float(np.clip(d_series.iloc[-1], 0.0, 100.0))
    if k_val <= 20.0:
        label = "OVERSOLD"
    elif k_val >= 80.0:
        label = "OVERBOUGHT"
    else:
        label = "NEUTRAL"
    return StochRsiSnapshot(k=round(k_val, 2), d=round(d_val, 2), label=label)


# ---------------------------------------------------------------------------
# 5. Native Ichimoku Cloud (9 / 26 / 52)
# ---------------------------------------------------------------------------
def compute_ichimoku(
    df: pd.DataFrame,
    *,
    tenkan_len: int = 9,
    kijun_len: int = 26,
    senkou_b_len: int = 52,
    displacement: int = 26,
) -> IchimokuSnapshot:
    """
    Native deterministic Ichimoku Cloud (standard 9/26/52, displacement 26).
    Produces current Kumo position, future Kumo Twist detection, TK cross,
    and a concise non-call context note.
    """
    close_last = float(df["close"].iloc[-1]) if len(df) else 0.0
    if len(df) < senkou_b_len + displacement + 2:
        return IchimokuSnapshot(
            tenkan=close_last,
            kijun=close_last,
            senkou_a=close_last,
            senkou_b=close_last,
            future_a=close_last,
            future_b=close_last,
            price_vs_kumo="INSIDE_KUMO",
            kumo_bias="BULLISH",
            kumo_twist="NONE",
            tk_cross="FLAT",
            context="Data Ichimoku belum cukup (butuh >=80 bar).",
        )

    highs = df["high"]
    lows = df["low"]

    tenkan_s = (highs.rolling(tenkan_len).max() + lows.rolling(tenkan_len).min()) * 0.5
    kijun_s = (highs.rolling(kijun_len).max() + lows.rolling(kijun_len).min()) * 0.5
    future_a_s = (tenkan_s + kijun_s) * 0.5
    future_b_s = (highs.rolling(senkou_b_len).max() + lows.rolling(senkou_b_len).min()) * 0.5

    # Current Kumo at bar -1 is future_a / future_b shifted forward by displacement bars
    senkou_a_cur = float(future_a_s.shift(displacement).iloc[-1])
    senkou_b_cur = float(future_b_s.shift(displacement).iloc[-1])
    future_a_now = float(future_a_s.iloc[-1])
    future_b_now = float(future_b_s.iloc[-1])
    future_a_prev = float(future_a_s.iloc[-2])
    future_b_prev = float(future_b_s.iloc[-2])

    tenkan_now = float(tenkan_s.iloc[-1])
    kijun_now = float(kijun_s.iloc[-1])

    kumo_top = max(senkou_a_cur, senkou_b_cur)
    kumo_bot = min(senkou_a_cur, senkou_b_cur)
    if close_last > kumo_top:
        price_vs_kumo = "ABOVE_KUMO"
    elif close_last < kumo_bot:
        price_vs_kumo = "BELOW_KUMO"
    else:
        price_vs_kumo = "INSIDE_KUMO"

    kumo_bias = "BULLISH" if future_a_now >= future_b_now else "BEARISH"
    if future_a_prev <= future_b_prev and future_a_now > future_b_now:
        kumo_twist = "BULLISH_TWIST"
    elif future_a_prev >= future_b_prev and future_a_now < future_b_now:
        kumo_twist = "BEARISH_TWIST"
    else:
        kumo_twist = "NONE"

    if tenkan_now > kijun_now:
        tk_cross = "BULL"
    elif tenkan_now < kijun_now:
        tk_cross = "BEAR"
    else:
        tk_cross = "FLAT"

    if price_vs_kumo == "ABOVE_KUMO" and kumo_bias == "BULLISH":
        ctx = "Harga di atas Kumo hijau (struktur naik)"
    elif price_vs_kumo == "BELOW_KUMO" and kumo_bias == "BEARISH":
        ctx = "Harga di bawah Kumo merah (struktur turun)"
    elif price_vs_kumo == "INSIDE_KUMO":
        ctx = "Harga di dalam Kumo (konsolidasi/transisi)"
    else:
        ctx = f"{price_vs_kumo.replace('_', ' ').title()}, Kumo {kumo_bias.lower()}"
    if kumo_twist != "NONE":
        ctx += f" • {kumo_twist.replace('_', ' ').title()}"

    return IchimokuSnapshot(
        tenkan=tenkan_now,
        kijun=kijun_now,
        senkou_a=senkou_a_cur,
        senkou_b=senkou_b_cur,
        future_a=future_a_now,
        future_b=future_b_now,
        price_vs_kumo=price_vs_kumo,
        kumo_bias=kumo_bias,
        kumo_twist=kumo_twist,
        tk_cross=tk_cross,
        context=ctx,
    )


# ---------------------------------------------------------------------------
# 6. Native ADX (+DI / -DI)
# ---------------------------------------------------------------------------
def compute_adx_di(df: pd.DataFrame, *, period: int = 14) -> AdxDiSnapshot:
    """Wilder ADX(14) with +DI and -DI directional lines and sideways filter."""
    if len(df) < period * 2 + 2:
        return AdxDiSnapshot(adx=0.0, plus_di=0.0, minus_di=0.0, regime="SIDEWAYS")

    high = df["high"]
    low = df["low"]
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=df.index
    )
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=df.index
    )
    atr_s = atr(df, period).replace(0.0, np.nan)
    plus_di_s = (
        100.0 * plus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean() / atr_s
    ).fillna(0.0)
    minus_di_s = (
        100.0 * minus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean() / atr_s
    ).fillna(0.0)
    dx = (
        100.0 * (plus_di_s - minus_di_s).abs() / (plus_di_s + minus_di_s).replace(0.0, np.nan)
    ).fillna(0.0)
    adx_s = dx.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean().fillna(0.0)

    adx_v = float(adx_s.iloc[-1])
    pdi_v = float(plus_di_s.iloc[-1])
    mdi_v = float(minus_di_s.iloc[-1])
    if adx_v >= 25.0:
        regime = "STRONG_TREND"
    elif adx_v >= 20.0:
        regime = "WEAK_TREND"
    else:
        regime = "SIDEWAYS"
    return AdxDiSnapshot(
        adx=round(adx_v, 2),
        plus_di=round(pdi_v, 2),
        minus_di=round(mdi_v, 2),
        regime=regime,
    )


# ---------------------------------------------------------------------------
# 7. Native EMA 21 / 50 / 200 Stack + Combined Trend Synthesis
# ---------------------------------------------------------------------------
def compute_ema_stack(close: pd.Series) -> EmaStackSnapshot:
    if len(close) == 0:
        return EmaStackSnapshot(ema_21=0.0, ema_50=0.0, ema_200=0.0, alignment="MIXED")
    e21 = float(ema(close, 21).iloc[-1])
    e50 = float(ema(close, 50).iloc[-1])
    e200 = float(ema(close, 200).iloc[-1])

    if e21 > e50 > e200:
        align = "BULL_FULL"
    elif e50 > e200:
        align = "BULL_CAUTION"
    elif e21 < e50 < e200:
        align = "BEAR_FULL"
    elif e50 < e200:
        align = "BEAR_CAUTION"
    else:
        align = "MIXED"
    return EmaStackSnapshot(ema_21=e21, ema_50=e50, ema_200=e200, alignment=align)


def synthesize_trend_and_hint(
    *,
    direction: str,
    reaction_state: str,
    is_breaker: bool,
    ob_score: int,
    ema_snap: EmaStackSnapshot,
    ichi: IchimokuSnapshot,
    adx_snap: AdxDiSnapshot,
    stoch: StochRsiSnapshot,
) -> tuple[str, str]:
    """
    Combines EMA 21/50/200 + Ichimoku Cloud + ADX (+DI/-DI) into a single trend label
    (`UP` | `DOWN` | `SIDEWAYS`) and a non-call descriptive Context Hint.
    """
    bull_votes = 0
    bear_votes = 0

    if ema_snap.alignment in ("BULL_FULL", "BULL_CAUTION"):
        bull_votes += 1
    elif ema_snap.alignment in ("BEAR_FULL", "BEAR_CAUTION"):
        bear_votes += 1

    if ichi.price_vs_kumo == "ABOVE_KUMO":
        bull_votes += 1
    elif ichi.price_vs_kumo == "BELOW_KUMO":
        bear_votes += 1

    if adx_snap.plus_di > adx_snap.minus_di:
        bull_votes += 1
    elif adx_snap.minus_di > adx_snap.plus_di:
        bear_votes += 1

    if adx_snap.regime == "SIDEWAYS":
        trend = "SIDEWAYS"
    elif bull_votes >= 2 and bear_votes == 0:
        trend = "UP"
    elif bear_votes >= 2 and bull_votes == 0:
        trend = "DOWN"
    elif bull_votes >= 2 and ema_snap.alignment == "BULL_FULL":
        trend = "UP"
    elif bear_votes >= 2 and ema_snap.alignment == "BEAR_FULL":
        trend = "DOWN"
    else:
        trend = "SIDEWAYS"

    # Build concise, strictly non-call context hint (informational only)
    parts: list[str] = []
    if reaction_state == "BROKEN":
        parts.append("OB tertembus (Breaker Block terbentuk)" if is_breaker else "OB tertembus/invalidasi")
    elif reaction_state == "BOUNCE_WITH_CHOCH":
        parts.append(f"Pantulan OB {ob_score}/3 + konfirmasi CHoCH LTF")
    elif reaction_state == "BOUNCE":
        parts.append(f"Pantulan awal OB {ob_score}/3, menunggu CHoCH LTF")
    else:
        parts.append(f"Harga di dalam area OB {ob_score}/3")

    if trend == "SIDEWAYS":
        parts.append(f"ADX {adx_snap.adx:.0f} (choppy/sideways)")
    elif (direction == "BULLISH" and trend == "UP") or (direction == "BEARISH" and trend == "DOWN"):
        parts.append(f"searah tren {trend} (EMA/Kumo/ADX {adx_snap.adx:.0f})")
    else:
        parts.append(f"kontra tren {trend} — waspada whipsaw")

    if ichi.kumo_twist != "NONE":
        parts.append(ichi.kumo_twist.replace("_", " ").title())
    if stoch.label != "NEUTRAL":
        parts.append(f"StochRSI {stoch.label} ({stoch.k:.0f}/{stoch.d:.0f})")

    return trend, " • ".join(parts)
