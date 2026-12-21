"""
Live trend-following signals (forward test, version `trend_live.version`).

Same rules as the research packages trend_1d / trend_4h (engine/research/trend_follow.py):
  * LONG when the last CLOSED exec bar closes above the highest high of the previous `lookback` bars,
    SHORT when it closes below the lowest low.
  * Initial stop = close -/+ stop_atr_mult * ATR(14) of the exec TF.
  * Exit only by a trailing stop (best price -/+ trail_atr_mult * ATR, moved at each exec-TF close);
    no fixed take-profit. TP1-TP3 stored on the signal are reference levels (1R / 2R / 3R) only.
  * trend_4h only: EMA 20/50 trend AND market structure on the bias TF (1D) must agree with the
    direction (structure "early" / ChoCH counts as agreeing) — the subset that was positive in research.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from engine.indicators.mtf_analyzer import get_tf_trend_status
from engine.indicators.ta_core import add_core_indicators
from engine.strategies.multi_strategy import SignalDraft
from engine.strategies.risk_manager import TradePlan, round_market_price
from engine.strategies.sr_reaction import ema_alignment, struct_alignment, structure_state

TREND_STRATEGIES = ("trend_1d", "trend_4h")


def is_trend_strategy(strategy_type: str | None) -> bool:
    return str(strategy_type or "").startswith("trend_")


def donchian_break(df: pd.DataFrame, lookback: int) -> tuple[str | None, float, float]:
    """Direction of a channel break on the LAST row (closed bar), plus the prior channel high/low."""
    if len(df) < lookback + 2:
        return None, float("nan"), float("nan")
    h = df["high"].to_numpy(dtype=float)
    l = df["low"].to_numpy(dtype=float)
    c = float(df["close"].iloc[-1])
    hi = float(np.max(h[-lookback - 1 : -1]))
    lo = float(np.min(l[-lookback - 1 : -1]))
    if c > hi:
        return "LONG", hi, lo
    if c < lo:
        return "SHORT", hi, lo
    return None, hi, lo


def evaluate_trend_signal(
    *,
    symbol: str,
    strategy_type: str,
    exec_df: pd.DataFrame,
    bias_df: pd.DataFrame | None,
    params: dict[str, Any],
    tick_size: float | None = None,
) -> SignalDraft | None:
    """Returns a draft when the last closed exec bar is a Donchian break that passes the filter."""
    cfg = params["strategies"][strategy_type]
    live = params.get("trend_live", {})
    lookback = int(cfg["lookback"])
    min_bars = int(cfg.get("min_history_bars", lookback + 30))
    if exec_df is None or len(exec_df) < max(min_bars, lookback + 16):
        return None
    edf = exec_df if "atr_14" in exec_df.columns else add_core_indicators(exec_df.copy())
    direction, ch_hi, ch_lo = donchian_break(edf, lookback)
    if direction is None:
        return None
    atr = float(edf["atr_14"].iloc[-1])
    close = float(edf["close"].iloc[-1])
    if not np.isfinite(atr) or atr <= 0 or close <= 0:
        return None

    # Direction filter on the bias TF (trend_4h)
    trend, st_state = "NEUTRAL", "NEUTRAL"
    if bias_df is not None and len(bias_df) >= 55:
        bdf = bias_df if "ema_50" in bias_df.columns else add_core_indicators(bias_df.copy())
        bwin = bdf.iloc[-300:]
        trend = get_tf_trend_status(bwin)
        st_state = structure_state(
            bwin["high"].to_numpy(dtype=float), bwin["low"].to_numpy(dtype=float),
            bwin["close"].to_numpy(dtype=float), bwin["ts_ms"].to_numpy(dtype=np.int64),
            int(cfg.get("struct_pivot_n", 3)),
        )
    ema_al = ema_alignment(direction, trend)
    st_al = struct_alignment(direction, st_state)
    filt = str(cfg.get("trend_filter", "none"))
    if filt == "ema_and_structure":
        if bias_df is None or len(bias_df) < 55:
            return None
        if not (ema_al == "with" and st_al in {"with", "early"}):
            return None
    elif filt != "none":
        raise ValueError(f"unknown trend_filter {filt!r}")

    is_long = direction == "LONG"
    stop_dist = float(cfg["stop_atr_mult"]) * atr
    stop_raw = close - stop_dist if is_long else close + stop_dist
    stop = round_market_price(stop_raw, "crypto", "down" if is_long else "up", tick_size)
    risk = abs(close - stop)
    if risk <= 0:
        return None
    sgn = 1.0 if is_long else -1.0
    tps = [round_market_price(close + sgn * k * risk, "crypto", "down" if is_long else "up", tick_size) for k in (1, 2, 3)]
    score = float(live.get("display_score", 80))
    trail_mult = float(cfg["trail_atr_mult"])
    tf = str(cfg["crypto_tf"]["exec"])
    checks = [
        {"group": "Trend", "label": f"Close {close} tembus {'high' if is_long else 'low'} {lookback} candle {tf} "
                                    f"({ch_hi if is_long else ch_lo})", "passed": True, "weight_in_combined": 0},
        {"group": "Risk", "label": f"Stop awal {cfg['stop_atr_mult']} ATR = {stop}", "passed": True, "weight_in_combined": 0},
        {"group": "Exit", "label": f"Trailing stop {trail_mult} ATR ({round(trail_mult * atr, 8)}), digeser tiap close {tf}; "
                                   f"TP1-3 hanya referensi", "passed": True, "weight_in_combined": 0},
        {"group": "Filter", "label": f"Bias {cfg['crypto_tf']['bias']}: EMA {trend} ({ema_al}), struktur {st_state} ({st_al})",
         "passed": filt == "none" or (ema_al == "with" and st_al in {"with", "early"}), "weight_in_combined": 0},
    ]
    rule_breakdown = {
        "strategy_version": str(live.get("version", "trend-0.1")),
        "pipeline": "trend",
        "plan": {"entry_style": "market"},
        "trend": {
            "lookback": lookback, "channel_high": ch_hi, "channel_low": ch_lo, "atr": atr,
            "stop_atr_mult": float(cfg["stop_atr_mult"]), "trail_atr_mult": trail_mult, "trail_tf": tf,
            "bias_tf": str(cfg["crypto_tf"]["bias"]), "bias_ema_trend": trend, "bias_structure": st_state,
            "ema_alignment": ema_al, "struct_alignment": st_al, "filter": filt,
        },
        "checks": checks,
    }
    plan = TradePlan(
        signal_close_price=close, entry_min=close, entry_max=close, stop_loss=stop,
        tp1=tps[0], tp2=tps[1], tp3=tps[2], risk_r=risk, initial_rr=1.0,
        sl_distance_pct=round(risk / close * 100.0, 2), headroom_r=99.0, headroom_known=False,
    )
    return SignalDraft(
        market="crypto", symbol=symbol, strategy_type=strategy_type, direction=direction, timeframe=tf,
        strategy_version=str(live.get("version", "trend-0.1")), is_delayed_beta=False,
        confidence_score=score, tech_score=score, context_score=50.0, plan=plan,
        candle_ts_ms=int(edf["ts_ms"].iloc[-1]), rule_breakdown=rule_breakdown,
        chart_overlays={"support_zones": [], "resistance_zones": [], "signal_candle_ts": int(edf["ts_ms"].iloc[-1])},
        context_available=False,
    )
