"""
SMC OB V4 Layered (Conditional Cancel & Multi-Layer Pending Limit) — 48-Combination A/B Test Runner.

Isolated from V3 (`smc_v3_*`) and V4 No-TTL (`smc_v4_nottl_*`). Does NOT alter live scanners.

Core Rules:
  1) Time-based TTL auto-cancel (15 bars) is REMOVED (OFF).
  2) Conditional Cancel ONLY on:
       - `CANCELED_TP_HIT` : price reaches/passes the setup's TP target BEFORE Limit Entry is filled.
       - `INVALIDATED`     : HTF candle BODY CLOSE breaks outer HTF OB edge OR HTF EMA 50/200 flips.
     (Long wicks piercing HTF OB do NOT invalidate.)
  3) Multi-Layer Pending Limit Orders per pair/profile:
       - Multiple valid setups/OBs on the same pair stack concurrently (older pending layers are NOT overwritten).
       - Anti-duplication applies ONLY to identical `(symbol, tf_pair, engine, track, direction, trigger_ts_ms, ltf_ob_id)`.
       - Each layer has an isolated `layer_id`, `entry`, `sl`, `tp`, `bep_trigger`, and status:
         `PENDING` | `CANCELED_TP_HIT` | `INVALIDATED` | `OPEN` | `CLOSED_TP` | `CLOSED_SL` | `CLOSED_BEP`.
       - Tracks per-pair `avg_concurrent_layers` and `max_concurrent_layers`.
  4) Global params & 48 combinations identical to V3:
       - 30 liquid crypto pairs, 2.0y, D1_H1 & H4_M15 only, Risk 1%, LuxAlgo Swing=50/Int=5,
         Realistic Maker 0.02% / Taker+Slippage 0.06% fees, BEP +1.5R.

Outputs (prefix `smc_v4_layered_`):
  - smc_v4_layered_matrix_summary.csv
  - smc_v4_layered_matrix_by_tf.csv
  - smc_v4_layered_matrix_trades.csv
  - smc_v4_layered_matrix_report.txt
"""
from __future__ import annotations

import argparse
import asyncio
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from engine.config_loader import load_env, load_strategy_params
from engine.indicators.ta_core import candles_to_df
from engine.providers.base import Candle
from engine.providers.binance_futures_provider import BinanceFuturesProvider
from engine.research.ablation_v11 import generate_synthetic_candles
from engine.research.backtest_smc_matrix import (
    DEFAULT_MATRIX_OUT_DIR,
    _resample_from_ltf,
    _write_csv,
)
from engine.research.backtest_smc_v3_matrix import (
    BEP_TRIGGER_R,
    V3_ALLOWED_TF_PAIRS,
    V3_BEP_MODES,
    V3_MATRIX_COMBOS,
    V3_TP_MODES,
    realistic_round_trip_fee_pct,
)
from engine.research.backtest_smc_v4_nottl_matrix import (
    LIVE_3PROFILES_MAP,
    load_v3_summary_map,
)
from engine.research.build_dataset import (
    DEFAULT_CACHE_DIR,
    _fetch_or_download_candles,
    _resolve_workers,
    load_candles_cache,
    ohlcv_cache_path,
)
from engine.strategies.smc_ob import (
    SL_MODES,
    TF_DURATION_MS,
    TF_PAIRS,
    TRACKS,
    SmcSetupEvent,
    compute_sl_tp,
    ensure_smc_indicators,
    scan_symbol_smc_setups,
)
from engine.strategies.smc_ob_luxalgo import scan_symbol_smc_luxalgo_setups


@dataclass(frozen=True)
class SmcV4LayeredTradeResult:
    layer_id: str
    engine: str          # V1_Pivot | V2_LuxAlgo
    symbol: str
    tf_pair: str
    track: str           # A | B
    sl_mode: str         # SL_50_ATR | SL_100_ATR
    tp_mode: str         # TP_RR_3 | TP_RR_5 | TP_FIBO_786
    bep_mode: str        # BEP_OFF | BEP_ON
    direction: str       # BULLISH | BEARISH
    order_type: str      # MARKET | LIMIT
    ema21_flag: str      # NORMAL | CAUTION
    confirmation_kind: str
    is_abnormal_candle: bool
    trigger_ts_ms: int
    fill_ts_ms: int | None
    entry_price: float
    fill_price: float | None
    stop_loss: float
    bep_trigger: float | None
    take_profit: float
    planned_rr: float
    status: str          # CLOSED_TP | CLOSED_SL | CLOSED_BEP | CANCELED_TP_HIT | INVALIDATED | PENDING | OPEN
    bep_activated: bool
    gross_r: float
    fees_r: float
    realized_r: float
    wait_bars: int
    bars_held: int
    exit_ts_ms: int | None


def find_htf_structural_invalidation_ts_ms(
    *,
    setup: SmcSetupEvent,
    htf_ts: np.ndarray,
    htf_close: np.ndarray,
    htf_ema50: np.ndarray,
    htf_ema200: np.ndarray,
    htf_dur_ms: int,
) -> int | None:
    """
    Returns the close timestamp (ms) of the first HTF candle closed strictly after
    `setup.trigger_ts_ms` where EITHER:
      1) HTF candle BODY CLOSE breaks outer edge of HTF OB (wicks do NOT invalidate), OR
      2) HTF main trend (EMA 50 vs EMA 200) flips against the setup direction.
    """
    is_bull = setup.direction == "BULLISH"
    for i in range(len(htf_ts)):
        hc_close_ts = int(htf_ts[i]) + htf_dur_ms
        if hc_close_ts <= setup.trigger_ts_ms:
            continue
        c_val = float(htf_close[i])
        e50 = float(htf_ema50[i])
        e200 = float(htf_ema200[i])
        if is_bull:
            if c_val < setup.htf_ob_low:
                return hc_close_ts
            if np.isfinite(e50) and np.isfinite(e200) and e50 < e200:
                return hc_close_ts
        else:
            if c_val > setup.htf_ob_high:
                return hc_close_ts
            if np.isfinite(e50) and np.isfinite(e200) and e50 > e200:
                return hc_close_ts
    return None


def simulate_smc_v4_layered_trade(
    *,
    layer_id: str,
    engine: str,
    setup: SmcSetupEvent,
    sl_mode: str,
    tp_mode: str,
    bep_mode: str,
    future_candles: list[Candle],
    htf_invalidation_ts_ms: int | None = None,
    tick_size: float | None = None,
) -> SmcV4LayeredTradeResult | None:
    """
    Simulates one isolated layer under V4 Conditional Cancel (No time-based TTL):
      - MARKET: fills at open of first future bar.
      - LIMIT : waits indefinitely until:
                  1) HTF OB / Trend structural invalidation -> INVALIDATED
                  2) Price reaches/passes TP BEFORE entry fill -> CANCELED_TP_HIT
                  3) Price touches Limit Entry -> FILLED -> CLOSED_TP / CLOSED_SL / CLOSED_BEP / OPEN
                  4) End of dataset without touch -> PENDING
    """
    levels = compute_sl_tp(setup=setup, sl_mode=sl_mode, tp_mode=tp_mode, tick_size=tick_size)
    if levels is None or not future_candles:
        return None
    sl, tp, planned_rr = levels
    is_bull = setup.direction == "BULLISH"
    r_plan = (setup.entry_price - sl) if is_bull else (sl - setup.entry_price)
    if r_plan <= 0:
        return None

    bep_enabled = bep_mode == "BEP_ON"
    planned_bep_trig = (
        round(setup.entry_price + BEP_TRIGGER_R * r_plan, 8)
        if (bep_enabled and is_bull)
        else (round(setup.entry_price - BEP_TRIGGER_R * r_plan, 8) if bep_enabled else None)
    )

    fill_idx: int | None = None
    fill_price: float | None = None
    fill_ts_ms: int | None = None

    if setup.order_type == "MARKET":
        fill_idx = 0
        fill_price = float(future_candles[0].open)
        fill_ts_ms = int(future_candles[0].ts_ms)
    else:
        for j, c in enumerate(future_candles):
            # 1) Structural HTF OB / Trend Invalidation
            if htf_invalidation_ts_ms is not None and c.ts_ms >= htf_invalidation_ts_ms:
                return SmcV4LayeredTradeResult(
                    layer_id=layer_id,
                    engine=engine,
                    symbol=setup.symbol,
                    tf_pair=setup.tf_pair,
                    track=setup.track,
                    sl_mode=sl_mode,
                    tp_mode=tp_mode,
                    bep_mode=bep_mode,
                    direction=setup.direction,
                    order_type=setup.order_type,
                    ema21_flag=setup.ema21_flag,
                    confirmation_kind=setup.confirmation_kind,
                    is_abnormal_candle=setup.is_abnormal_candle,
                    trigger_ts_ms=setup.trigger_ts_ms,
                    fill_ts_ms=None,
                    entry_price=setup.entry_price,
                    fill_price=None,
                    stop_loss=sl,
                    bep_trigger=planned_bep_trig,
                    take_profit=tp,
                    planned_rr=round(planned_rr, 3),
                    status="INVALIDATED",
                    bep_activated=False,
                    gross_r=0.0,
                    fees_r=0.0,
                    realized_r=0.0,
                    wait_bars=j,
                    bars_held=0,
                    exit_ts_ms=htf_invalidation_ts_ms,
                )

            entry_hit = (c.low <= setup.entry_price) if is_bull else (c.high >= setup.entry_price)
            tp_hit_pending = (c.high >= tp) if is_bull else (c.low <= tp)

            # 2) TP target already reached before Limit Entry filled -> CANCELED_TP_HIT
            if tp_hit_pending and not entry_hit:
                return SmcV4LayeredTradeResult(
                    layer_id=layer_id,
                    engine=engine,
                    symbol=setup.symbol,
                    tf_pair=setup.tf_pair,
                    track=setup.track,
                    sl_mode=sl_mode,
                    tp_mode=tp_mode,
                    bep_mode=bep_mode,
                    direction=setup.direction,
                    order_type=setup.order_type,
                    ema21_flag=setup.ema21_flag,
                    confirmation_kind=setup.confirmation_kind,
                    is_abnormal_candle=setup.is_abnormal_candle,
                    trigger_ts_ms=setup.trigger_ts_ms,
                    fill_ts_ms=None,
                    entry_price=setup.entry_price,
                    fill_price=None,
                    stop_loss=sl,
                    bep_trigger=planned_bep_trig,
                    take_profit=tp,
                    planned_rr=round(planned_rr, 3),
                    status="CANCELED_TP_HIT",
                    bep_activated=False,
                    gross_r=0.0,
                    fees_r=0.0,
                    realized_r=0.0,
                    wait_bars=j,
                    bars_held=0,
                    exit_ts_ms=int(c.ts_ms),
                )

            # If both TP and entry occur in the same wide candle: if open is closer to TP, treat TP as hit first
            if tp_hit_pending and entry_hit:
                dist_open_tp = abs(float(c.open) - tp)
                dist_open_entry = abs(float(c.open) - setup.entry_price)
                if dist_open_tp < dist_open_entry:
                    return SmcV4LayeredTradeResult(
                        layer_id=layer_id,
                        engine=engine,
                        symbol=setup.symbol,
                        tf_pair=setup.tf_pair,
                        track=setup.track,
                        sl_mode=sl_mode,
                        tp_mode=tp_mode,
                        bep_mode=bep_mode,
                        direction=setup.direction,
                        order_type=setup.order_type,
                        ema21_flag=setup.ema21_flag,
                        confirmation_kind=setup.confirmation_kind,
                        is_abnormal_candle=setup.is_abnormal_candle,
                        trigger_ts_ms=setup.trigger_ts_ms,
                        fill_ts_ms=None,
                        entry_price=setup.entry_price,
                        fill_price=None,
                        stop_loss=sl,
                        bep_trigger=planned_bep_trig,
                        take_profit=tp,
                        planned_rr=round(planned_rr, 3),
                        status="CANCELED_TP_HIT",
                        bep_activated=False,
                        gross_r=0.0,
                        fees_r=0.0,
                        realized_r=0.0,
                        wait_bars=j,
                        bars_held=0,
                        exit_ts_ms=int(c.ts_ms),
                    )

            # 3) Limit Entry touched -> FILLED
            if entry_hit:
                fill_idx = j
                fill_price = min(float(c.open), setup.entry_price) if is_bull else max(float(c.open), setup.entry_price)
                fill_ts_ms = int(c.ts_ms)
                break

        if fill_idx is None or fill_price is None:
            return SmcV4LayeredTradeResult(
                layer_id=layer_id,
                engine=engine,
                symbol=setup.symbol,
                tf_pair=setup.tf_pair,
                track=setup.track,
                sl_mode=sl_mode,
                tp_mode=tp_mode,
                bep_mode=bep_mode,
                direction=setup.direction,
                order_type=setup.order_type,
                ema21_flag=setup.ema21_flag,
                confirmation_kind=setup.confirmation_kind,
                is_abnormal_candle=setup.is_abnormal_candle,
                trigger_ts_ms=setup.trigger_ts_ms,
                fill_ts_ms=None,
                entry_price=setup.entry_price,
                fill_price=None,
                stop_loss=sl,
                bep_trigger=planned_bep_trig,
                take_profit=tp,
                planned_rr=round(planned_rr, 3),
                status="PENDING",
                bep_activated=False,
                gross_r=0.0,
                fees_r=0.0,
                realized_r=0.0,
                wait_bars=len(future_candles),
                bars_held=0,
                exit_ts_ms=None,
            )

    tp_fee_pct = realistic_round_trip_fee_pct(setup.order_type, "TP")
    sl_fee_pct = realistic_round_trip_fee_pct(setup.order_type, "SL")
    fees_r_tp = round((fill_price * (tp_fee_pct / 100.0)) / r_plan, 4)
    fees_r_sl = round((fill_price * (sl_fee_pct / 100.0)) / r_plan, 4)

    bep_trigger_px = (
        fill_price + BEP_TRIGGER_R * r_plan if is_bull else fill_price - BEP_TRIGGER_R * r_plan
    )
    bep_sl_px = (
        fill_price * (1.0 + sl_fee_pct / 100.0)
        if is_bull
        else fill_price * (1.0 - sl_fee_pct / 100.0)
    )

    active_sl = sl
    bep_active = False

    for k in range(fill_idx, len(future_candles)):
        c = future_candles[k]
        sl_hit = (c.low <= active_sl) if is_bull else (c.high >= active_sl)
        tp_hit = (c.high >= tp) if is_bull else (c.low <= tp)

        if sl_hit:
            if bep_active:
                return SmcV4LayeredTradeResult(
                    layer_id=layer_id,
                    engine=engine,
                    symbol=setup.symbol,
                    tf_pair=setup.tf_pair,
                    track=setup.track,
                    sl_mode=sl_mode,
                    tp_mode=tp_mode,
                    bep_mode=bep_mode,
                    direction=setup.direction,
                    order_type=setup.order_type,
                    ema21_flag=setup.ema21_flag,
                    confirmation_kind=setup.confirmation_kind,
                    is_abnormal_candle=setup.is_abnormal_candle,
                    trigger_ts_ms=setup.trigger_ts_ms,
                    fill_ts_ms=fill_ts_ms,
                    entry_price=setup.entry_price,
                    fill_price=fill_price,
                    stop_loss=sl,
                    bep_trigger=round(bep_trigger_px, 8) if bep_enabled else None,
                    take_profit=tp,
                    planned_rr=round(planned_rr, 3),
                    status="CLOSED_BEP",
                    bep_activated=True,
                    gross_r=fees_r_sl,
                    fees_r=fees_r_sl,
                    realized_r=0.0,
                    wait_bars=fill_idx,
                    bars_held=k - fill_idx + 1,
                    exit_ts_ms=int(c.ts_ms),
                )
            exit_px = (
                min(float(c.open), sl)
                if (is_bull and float(c.open) < sl)
                else (max(float(c.open), sl) if ((not is_bull) and float(c.open) > sl) else sl)
            )
            gross_r = ((exit_px - fill_price) / r_plan) if is_bull else ((fill_price - exit_px) / r_plan)
            return SmcV4LayeredTradeResult(
                layer_id=layer_id,
                engine=engine,
                symbol=setup.symbol,
                tf_pair=setup.tf_pair,
                track=setup.track,
                sl_mode=sl_mode,
                tp_mode=tp_mode,
                bep_mode=bep_mode,
                direction=setup.direction,
                order_type=setup.order_type,
                ema21_flag=setup.ema21_flag,
                confirmation_kind=setup.confirmation_kind,
                is_abnormal_candle=setup.is_abnormal_candle,
                trigger_ts_ms=setup.trigger_ts_ms,
                fill_ts_ms=fill_ts_ms,
                entry_price=setup.entry_price,
                fill_price=fill_price,
                stop_loss=sl,
                bep_trigger=round(bep_trigger_px, 8) if bep_enabled else None,
                take_profit=tp,
                planned_rr=round(planned_rr, 3),
                status="CLOSED_SL",
                bep_activated=False,
                gross_r=round(gross_r, 4),
                fees_r=fees_r_sl,
                realized_r=round(gross_r - fees_r_sl, 4),
                wait_bars=fill_idx,
                bars_held=k - fill_idx + 1,
                exit_ts_ms=int(c.ts_ms),
            )

        if tp_hit:
            gross_r = ((tp - fill_price) / r_plan) if is_bull else ((fill_price - tp) / r_plan)
            return SmcV4LayeredTradeResult(
                layer_id=layer_id,
                engine=engine,
                symbol=setup.symbol,
                tf_pair=setup.tf_pair,
                track=setup.track,
                sl_mode=sl_mode,
                tp_mode=tp_mode,
                bep_mode=bep_mode,
                direction=setup.direction,
                order_type=setup.order_type,
                ema21_flag=setup.ema21_flag,
                confirmation_kind=setup.confirmation_kind,
                is_abnormal_candle=setup.is_abnormal_candle,
                trigger_ts_ms=setup.trigger_ts_ms,
                fill_ts_ms=fill_ts_ms,
                entry_price=setup.entry_price,
                fill_price=fill_price,
                stop_loss=sl,
                bep_trigger=round(bep_trigger_px, 8) if bep_enabled else None,
                take_profit=tp,
                planned_rr=round(planned_rr, 3),
                status="CLOSED_TP",
                bep_activated=bep_active,
                gross_r=round(gross_r, 4),
                fees_r=fees_r_tp,
                realized_r=round(gross_r - fees_r_tp, 4),
                wait_bars=fill_idx,
                bars_held=k - fill_idx + 1,
                exit_ts_ms=int(c.ts_ms),
            )

        if bep_enabled and not bep_active:
            reached_bep = (c.high >= bep_trigger_px) if is_bull else (c.low <= bep_trigger_px)
            if reached_bep:
                bep_active = True
                active_sl = bep_sl_px

    return SmcV4LayeredTradeResult(
        layer_id=layer_id,
        engine=engine,
        symbol=setup.symbol,
        tf_pair=setup.tf_pair,
        track=setup.track,
        sl_mode=sl_mode,
        tp_mode=tp_mode,
        bep_mode=bep_mode,
        direction=setup.direction,
        order_type=setup.order_type,
        ema21_flag=setup.ema21_flag,
        confirmation_kind=setup.confirmation_kind,
        is_abnormal_candle=setup.is_abnormal_candle,
        trigger_ts_ms=setup.trigger_ts_ms,
        fill_ts_ms=fill_ts_ms,
        entry_price=setup.entry_price,
        fill_price=fill_price,
        stop_loss=sl,
        bep_trigger=round(bep_trigger_px, 8) if bep_enabled else None,
        take_profit=tp,
        planned_rr=round(planned_rr, 3),
        status="OPEN",
        bep_activated=bep_active,
        gross_r=0.0,
        fees_r=0.0,
        realized_r=0.0,
        wait_bars=fill_idx,
        bars_held=len(future_candles) - fill_idx,
        exit_ts_ms=None,
    )


def compute_concurrent_layer_stats(trades: list[SmcV4LayeredTradeResult]) -> tuple[float, int]:
    """
    Computes `(avg_concurrent_layers, max_concurrent_layers)` per pair across all active layer
    lifetimes `[trigger_ts_ms, end_ts_ms]` (pending + open) grouped by `(symbol, tf_pair)`.
    """
    if not trades:
        return 0.0, 0
    max_ts_global = max(
        max(t.trigger_ts_ms, t.exit_ts_ms or t.trigger_ts_ms) for t in trades
    ) + 1
    by_pair: dict[tuple[str, str], list[SmcV4LayeredTradeResult]] = {}
    for t in trades:
        by_pair.setdefault((t.symbol, t.tf_pair), []).append(t)

    overall_max = 0
    weighted_sum = 0.0
    total_active_dur = 0.0
    entry_counts: list[int] = []

    for sub in by_pair.values():
        events: list[tuple[int, int]] = []
        for t in sub:
            start = int(t.trigger_ts_ms)
            end = int(t.exit_ts_ms) if t.exit_ts_ms is not None else max_ts_global
            if end < start:
                end = start
            events.append((start, 1))
            events.append((end + 1, -1))
        events.sort(key=lambda x: (x[0], x[1]))

        cur = 0
        prev_ts: int | None = None
        for ts, delta in events:
            if prev_ts is not None and ts > prev_ts and cur > 0:
                dur = float(ts - prev_ts)
                weighted_sum += cur * dur
                total_active_dur += dur
            cur += delta
            if delta > 0:
                entry_counts.append(cur)
            if cur > overall_max:
                overall_max = cur
            prev_ts = ts

    if total_active_dur > 0:
        avg_layers = weighted_sum / total_active_dur
    elif entry_counts:
        avg_layers = sum(entry_counts) / len(entry_counts)
    else:
        avg_layers = 0.0
    return round(avg_layers, 2), overall_max


def _summarize_v4_layered_slice(
    trades: list[SmcV4LayeredTradeResult], *, risk_per_trade_pct: float = 1.0
) -> dict[str, Any]:
    canceled_tp = sum(1 for t in trades if t.status == "CANCELED_TP_HIT")
    invalidated = sum(1 for t in trades if t.status == "INVALIDATED")
    pending_cnt = sum(1 for t in trades if t.status == "PENDING")
    open_trades = sum(1 for t in trades if t.status == "OPEN")
    avg_layers, max_layers = compute_concurrent_layer_stats(trades)

    closed = sorted(
        [t for t in trades if t.status in {"CLOSED_TP", "CLOSED_SL", "CLOSED_BEP"}],
        key=lambda x: (x.exit_ts_ms or x.trigger_ts_ms, x.symbol, x.layer_id),
    )
    n = len(closed)
    tp_cnt = sum(1 for t in closed if t.status == "CLOSED_TP")
    sl_cnt = sum(1 for t in closed if t.status == "CLOSED_SL")
    bep_cnt = sum(1 for t in closed if t.status == "CLOSED_BEP")
    wins = sum(1 for t in closed if t.realized_r > 0)
    win_rate = (wins / n * 100.0) if n else 0.0
    total_r = sum(t.realized_r for t in closed)
    exp_r = (total_r / n) if n else 0.0
    gross_win = sum(t.realized_r for t in closed if t.realized_r > 0)
    gross_loss = abs(sum(t.realized_r for t in closed if t.realized_r < 0))
    pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

    equity = 100.0
    peak_eq = 100.0
    max_dd_pct = 0.0
    cum_r = 0.0
    peak_r = 0.0
    max_dd_r = 0.0
    for t in closed:
        cum_r += t.realized_r
        if cum_r > peak_r:
            peak_r = cum_r
        dd_r = peak_r - cum_r
        if dd_r > max_dd_r:
            max_dd_r = dd_r

        equity *= max(0.01, 1.0 + (t.realized_r * risk_per_trade_pct / 100.0))
        if equity > peak_eq:
            peak_eq = equity
        dd_pct = ((peak_eq - equity) / peak_eq) * 100.0 if peak_eq > 0 else 0.0
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct

    return {
        "total_trades": n,
        "tp_trades": tp_cnt,
        "sl_trades": sl_cnt,
        "bep_trades": bep_cnt,
        "win_rate_pct": round(win_rate, 2),
        "total_r": round(total_r, 3),
        "expectancy_r": round(exp_r, 4),
        "net_pnl_pct": round(equity - 100.0, 2),
        "max_dd_pct": round(max_dd_pct, 2),
        "max_dd_r": round(max_dd_r, 3),
        "profit_factor": round(pf, 3),
        "canceled_tp_hit": canceled_tp,
        "invalidated_orders": invalidated,
        "pending_orders": pending_cnt,
        "open_trades": open_trades,
        "avg_concurrent_layers": avg_layers,
        "max_concurrent_layers": max_layers,
    }


def summarize_v4_layered_matrix(
    trades: list[SmcV4LayeredTradeResult], *, risk_per_trade_pct: float = 1.0
) -> list[dict[str, Any]]:
    by_combo: dict[tuple[str, str, str, str, str], list[SmcV4LayeredTradeResult]] = {
        c: [] for c in V3_MATRIX_COMBOS
    }
    for t in trades:
        key = (t.engine, t.track, t.sl_mode, t.tp_mode, t.bep_mode)
        if key in by_combo:
            by_combo[key].append(t)

    rows: list[dict[str, Any]] = []
    for idx, (eng, track, sl_mode, tp_mode, bep_mode) in enumerate(V3_MATRIX_COMBOS, start=1):
        sub = by_combo[(eng, track, sl_mode, tp_mode, bep_mode)]
        overall = _summarize_v4_layered_slice(sub, risk_per_trade_pct=risk_per_trade_pct)
        norm = _summarize_v4_layered_slice(
            [t for t in sub if t.ema21_flag == "NORMAL"], risk_per_trade_pct=risk_per_trade_pct
        )
        caut = _summarize_v4_layered_slice(
            [t for t in sub if t.ema21_flag == "CAUTION"], risk_per_trade_pct=risk_per_trade_pct
        )
        rows.append(
            {
                "combo_id": f"V4L_{idx:02d}",
                "combo_name": f"{eng}_Track{track}_{sl_mode}_{tp_mode}_{bep_mode}",
                "engine": eng,
                "track": track,
                "sl_mode": sl_mode,
                "tp_mode": tp_mode,
                "bep_mode": bep_mode,
                **overall,
                "normal_trades": norm["total_trades"],
                "normal_bep_trades": norm["bep_trades"],
                "normal_win_rate_pct": norm["win_rate_pct"],
                "normal_total_r": norm["total_r"],
                "normal_exp_r": norm["expectancy_r"],
                "normal_net_pnl_pct": norm["net_pnl_pct"],
                "normal_max_dd_pct": norm["max_dd_pct"],
                "normal_pf": norm["profit_factor"],
                "normal_canceled_tp_hit": norm["canceled_tp_hit"],
                "normal_invalidated_orders": norm["invalidated_orders"],
                "normal_pending_orders": norm["pending_orders"],
                "normal_open_trades": norm["open_trades"],
                "normal_avg_layers": norm["avg_concurrent_layers"],
                "normal_max_layers": norm["max_concurrent_layers"],
                "caution_trades": caut["total_trades"],
                "caution_bep_trades": caut["bep_trades"],
                "caution_win_rate_pct": caut["win_rate_pct"],
                "caution_total_r": caut["total_r"],
                "caution_exp_r": caut["expectancy_r"],
            }
        )
    return rows


def summarize_v4_layered_matrix_by_tf(
    trades: list[SmcV4LayeredTradeResult], tf_pairs: list[str], *, risk_per_trade_pct: float = 1.0
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for tp in tf_pairs:
        tp_trades = [t for t in trades if t.tf_pair == tp]
        for row in summarize_v4_layered_matrix(tp_trades, risk_per_trade_pct=risk_per_trade_pct):
            out.append({"tf_pair": tp, **row})
    return out


def format_v4_layered_matrix_report(
    summary_rows: list[dict[str, Any]],
    *,
    by_tf_rows: list[dict[str, Any]] | None = None,
    v3_summary_map: dict[str, dict[str, Any]] | None = None,
    meta: dict[str, Any] | None = None,
) -> str:
    m = meta or {}
    lines: list[str] = []
    sep = "=" * 172
    lines.append(sep)
    lines.append("SMC V4 LAYERED (CONDITIONAL CANCEL + MULTI-LAYER LIMIT) — 48-COMBINATION A/B TEST")
    if m:
        lines.append(
            f"TF Pairs: {m.get('tf_pairs')} | Symbols: {m.get('n_symbols')} | Years: {m.get('years')} | "
            f"Risk/Trade: {m.get('risk_pct')}% | Abnormal ATR: {m.get('abnormal_atr')}x | "
            f"Cancel: TP_HIT / HTF_INVALIDATED (TTL=OFF) | Multi-Layer: ON | Elapsed: {m.get('elapsed_s', 0):.1f}s"
        )
    lines.append(sep)

    # 1. Top 15 Overall (ALL vs NORMAL EMA21)
    lines.append("\n[1] TOP 15 KOMBINASI KESELURUHAN (Ranked by NORMAL EMA21 Total R — ALL vs NORMAL)")
    hdr = (
        f"{'Rk':<3} {'Combo':<44} | "
        f"{'ALL (Trd/BEP/WR%/TotalR/DD%/PF)':<36} | "
        f"{'NORMAL EMA21 (Trd/BEP/WR%/TotalR/DD%/PF)':<40} | "
        f"{'TP_Canc/Inv':>11} | {'Avg/Max Lyr':>11}"
    )
    lines.append(hdr)
    lines.append("-" * 172)
    ranked_overall = sorted(
        summary_rows,
        key=lambda r: (r["normal_total_r"], r["normal_pf"], r["total_r"]),
        reverse=True,
    )
    for rk, r in enumerate(ranked_overall[:15], start=1):
        all_s = (
            f"{r['total_trades']:>4}/{r['bep_trades']:>3}/{r['win_rate_pct']:4.1f}%/"
            f"{r['total_r']:+7.2f}R/{r['max_dd_pct']:5.1f}%/{r['profit_factor']:4.2f}"
        )
        norm_s = (
            f"{r['normal_trades']:>4}/{r['normal_bep_trades']:>3}/{r['normal_win_rate_pct']:4.1f}%/"
            f"{r['normal_total_r']:+7.2f}R/{r['normal_max_dd_pct']:5.1f}%/{r['normal_pf']:4.2f}"
        )
        canc_s = f"{r['normal_canceled_tp_hit']:>5}/{r['normal_invalidated_orders']:>5}"
        lyr_s = f"{r['normal_avg_layers']:4.2f} / {r['normal_max_layers']:>2}"
        lines.append(f"#{rk:<2} {r['combo_name']:<44} | {all_s:<36} | {norm_s:<40} | {canc_s:>11} | {lyr_s:>11}")

    # 2. Direct Comparison of the 3 Live Profiles: V3 (TTL 15) vs V4 Layered (Conditional Cancel)
    lines.append("\n[2] PERBANDINGAN LANGSUNG 3 PROFIL LIVE: V3 (TTL 15) vs V4 LAYERED (Conditional Cancel) [NORMAL EMA21]")
    v4_by_name = {r["combo_name"]: r for r in summary_rows}
    v3_map = v3_summary_map or {}
    lines.append(
        f"{'Profile':<14} {'Version':<14} | {'Trades':>6} {'CancTP/Inv':>11} {'Avg/MaxLyr':>10} {'WR%':>6} {'BEP':>4} "
        f"{'Net R':>9} {'MaxDD%':>7} {'PF':>6} | {'Delta vs V3'}"
    )
    lines.append("-" * 172)
    for profile_id, combo_name in LIVE_3PROFILES_MAP:
        v4 = v4_by_name.get(combo_name)
        v3 = v3_map.get(combo_name)
        if v3:
            v3_canc = f"TTL:{v3['canceled_orders']}"
            lines.append(
                f"{profile_id:<14} {'V3 (TTL15)':<14} | {v3['normal_trades']:>6} "
                f"{v3_canc:>11} {'1.00 /  1':>10} "
                f"{v3['normal_win_rate_pct']:5.1f}% {v3['normal_bep_trades']:>4} "
                f"{v3['normal_total_r']:+8.2f}R {v3['normal_max_dd_pct']:6.1f}% {v3['normal_pf']:6.2f} | (baseline V3)"
            )
        else:
            lines.append(f"{profile_id:<14} {'V3 (TTL15)':<14} | (file smc_v3_matrix_summary.csv tidak ditemukan di out-dir)")
        if v4:
            v4_canc = f"{v4['normal_canceled_tp_hit']}/{v4['normal_invalidated_orders']}"
            v4_lyr = f"{v4['normal_avg_layers']:4.2f} / {v4['normal_max_layers']:>2}"
            delta_txt = ""
            if v3:
                d_trd = v4["normal_trades"] - v3["normal_trades"]
                d_r = v4["normal_total_r"] - v3["normal_total_r"]
                d_dd = v4["normal_max_dd_pct"] - v3["normal_max_dd_pct"]
                d_pf = v4["normal_pf"] - v3["normal_pf"]
                delta_txt = f"Trd {d_trd:+d} | NetR {d_r:+.2f}R | DD {d_dd:+.1f}% | PF {d_pf:+.2f}"
            lines.append(
                f"{profile_id:<14} {'V4 (Layered)':<14} | {v4['normal_trades']:>6} "
                f"{v4_canc:>11} {v4_lyr:>10} "
                f"{v4['normal_win_rate_pct']:5.1f}% {v4['normal_bep_trades']:>4} "
                f"{v4['normal_total_r']:+8.2f}R {v4['normal_max_dd_pct']:6.1f}% {v4['normal_pf']:6.2f} | {delta_txt}"
            )
        lines.append("-" * 172)

    # 3. Top 5 per TF Pair (D1_H1 and H4_M15)
    if by_tf_rows:
        lines.append("\n[3] TOP 5 KOMBINASI PER PASANGAN TIMEFRAME (D1_H1 & H4_M15)")
        tf_list = list(dict.fromkeys(r["tf_pair"] for r in by_tf_rows))
        for tp in tf_list:
            sub = sorted(
                [r for r in by_tf_rows if r["tf_pair"] == tp],
                key=lambda r: (r["normal_total_r"], r["normal_pf"], r["total_r"]),
                reverse=True,
            )[:5]
            lines.append(f"\n--- [{tp}] ({TF_PAIRS[tp][0].upper()} -> {TF_PAIRS[tp][1].upper()}) ---")
            for rk, r in enumerate(sub, start=1):
                lines.append(
                    f"  #{rk} {r['combo_name']:<44} | "
                    f"ALL: n={r['total_trades']:>3} BEP={r['bep_trades']:>2} WR={r['win_rate_pct']:4.1f}% "
                    f"R={r['total_r']:+6.2f}R DD={r['max_dd_pct']:4.1f}% PF={r['profit_factor']:4.2f} | "
                    f"NORMAL: n={r['normal_trades']:>3} BEP={r['normal_bep_trades']:>2} WR={r['normal_win_rate_pct']:4.1f}% "
                    f"R={r['normal_total_r']:+6.2f}R DD={r['normal_max_dd_pct']:4.1f}% PF={r['normal_pf']:4.2f} "
                    f"(CancTP={r['normal_canceled_tp_hit']} Inv={r['normal_invalidated_orders']} Lyr={r['normal_avg_layers']:.2f}/{r['normal_max_layers']})"
                )

    lines.append("\n" + sep)
    return "\n".join(lines)


def evaluate_symbol_v4_layered_all_48_combos(
    *,
    symbol: str,
    tf_pair: str,
    htf_candles: list[Candle],
    ltf_candles: list[Candle],
    smc_cfg: dict[str, Any],
) -> list[SmcV4LayeredTradeResult]:
    """
    Scans V1_Pivot & V2_LuxAlgo (Track A & B) once, deduplicates ONLY identical
    `(trigger_ts_ms, ltf_ob_id, direction)`, and simulates all 48 multi-layer conditional-cancel combos.
    """
    if len(htf_candles) < 215 or len(ltf_candles) < 50:
        return []
    htf_tf = TF_PAIRS[tf_pair][0]
    htf_dur_ms = TF_DURATION_MS[htf_tf]
    htf_df = ensure_smc_indicators(candles_to_df(htf_candles))
    ltf_df = candles_to_df(ltf_candles)

    h_ts = htf_df["ts_ms"].to_numpy(dtype=np.int64)
    h_c = htf_df["close"].to_numpy(dtype=float)
    h_e50 = htf_df["ema_50"].to_numpy(dtype=float)
    h_e200 = htf_df["ema_200"].to_numpy(dtype=float)

    results: list[SmcV4LayeredTradeResult] = []
    scanners = (
        ("V1_Pivot", scan_symbol_smc_setups),
        ("V2_LuxAlgo", scan_symbol_smc_luxalgo_setups),
    )

    for eng_name, scan_fn in scanners:
        for track in TRACKS:
            raw_setups = scan_fn(
                symbol=symbol,
                tf_pair=tf_pair,
                htf_df=htf_df,
                ltf_df=ltf_df,
                track=track,
                cfg=smc_cfg,
            )
            # Anti-duplication ONLY at identical setup/trigger level (allows stacking distinct OBs/layers)
            seen_identical: set[tuple[str, int, str]] = set()
            setups: list[SmcSetupEvent] = []
            for st in raw_setups:
                ident = (st.direction, int(st.trigger_ts_ms), str(st.ltf_ob_id))
                if ident in seen_identical:
                    continue
                seen_identical.add(ident)
                setups.append(st)

            for seq, st in enumerate(setups, start=1):
                future = ltf_candles[st.trigger_idx + 1 :]
                if not future:
                    continue
                inv_ts = (
                    find_htf_structural_invalidation_ts_ms(
                        setup=st,
                        htf_ts=h_ts,
                        htf_close=h_c,
                        htf_ema50=h_e50,
                        htf_ema200=h_e200,
                        htf_dur_ms=htf_dur_ms,
                    )
                    if st.order_type == "LIMIT"
                    else None
                )
                for sl_mode in SL_MODES:
                    for tp_mode in V3_TP_MODES:
                        for bep_mode in V3_BEP_MODES:
                            layer_id = f"{eng_name}:{symbol}:{tf_pair}:T{track}:{sl_mode}:{tp_mode}:{bep_mode}:L{seq:04d}"
                            tr = simulate_smc_v4_layered_trade(
                                layer_id=layer_id,
                                engine=eng_name,
                                setup=st,
                                sl_mode=sl_mode,
                                tp_mode=tp_mode,
                                bep_mode=bep_mode,
                                future_candles=future,
                                htf_invalidation_ts_ms=inv_ts,
                            )
                            if tr is not None:
                                results.append(tr)
    return results


def _worker_eval_v4_layered(payload: dict[str, Any]) -> tuple[str, str, float, list[SmcV4LayeredTradeResult]]:
    t0 = time.monotonic()
    symbol = str(payload["symbol"])
    tf_pair = str(payload["tf_pair"])
    htf_candles = load_candles_cache(Path(payload["htf_cache_path"])) or []
    ltf_candles = load_candles_cache(Path(payload["ltf_cache_path"])) or []
    trades = evaluate_symbol_v4_layered_all_48_combos(
        symbol=symbol,
        tf_pair=tf_pair,
        htf_candles=htf_candles,
        ltf_candles=ltf_candles,
        smc_cfg=payload["smc_cfg"],
    )
    return symbol, tf_pair, time.monotonic() - t0, trades


async def _main_async(args: argparse.Namespace) -> dict[str, Any]:
    load_env()
    params = load_strategy_params()
    smc_cfg = dict(params.get("smc_ob") or {})
    smc_cfg["abnormal_candle_atr_mult"] = float(args.abnormal_atr)
    smc_cfg["luxalgo_swing_length"] = 50
    smc_cfg["luxalgo_internal_length"] = 5

    tf_pairs = [x.strip().upper() for x in args.tf_pairs.split(",") if x.strip()]
    invalid = [x for x in tf_pairs if x not in V3_ALLOWED_TF_PAIRS]
    if invalid:
        raise SystemExit(f"TF pair tidak diizinkan untuk V4 Layered: {invalid}. Hanya: {list(V3_ALLOWED_TF_PAIRS)}")

    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_MATRIX_OUT_DIR
    cache_dir = Path(args.cache_dir) if args.cache_dir else DEFAULT_CACHE_DIR
    use_cache = not bool(args.no_cache)
    workers = _resolve_workers(int(args.workers))
    t0 = time.monotonic()

    all_trades: list[SmcV4LayeredTradeResult] = []
    symbols: list[str] = []

    if args.synthetic:
        symbols = [f"SYN{i + 1}USDT" for i in range(3)]
        for s_idx, sym in enumerate(symbols):
            for tp in tf_pairs:
                htf_tf, ltf_tf = TF_PAIRS[tp]
                step_ms = TF_DURATION_MS[ltf_tf]
                ratio = max(1, TF_DURATION_MS[htf_tf] // step_ms)
                n_ltf = min(8000, max(260 * ratio, 1200))
                ltf_c = generate_synthetic_candles(n_ltf, step_ms, seed=201 + s_idx * 19)
                htf_c = _resample_from_ltf(ltf_c, htf_tf)
                all_trades.extend(
                    evaluate_symbol_v4_layered_all_48_combos(
                        symbol=sym,
                        tf_pair=tp,
                        htf_candles=htf_c,
                        ltf_candles=ltf_c,
                        smc_cfg=smc_cfg,
                    )
                )
    else:
        if args.symbols:
            symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
        else:
            c_cfg = params["stage1_filters"]["crypto"]
            prov = BinanceFuturesProvider(
                min_quote_volume_usd=float(c_cfg["min_quote_volume_24h_usd"]),
                exclude_bases=set(c_cfg["exclude_bases"]),
                max_candidates=args.top_n,
            )
            cands = await prov.fetch_universe()
            symbols = [c.symbol for c in cands[: args.top_n]]

        print(
            f"[SMC-V4-LAYERED-48] Menjalankan 48 Kombinasi (Conditional Cancel + Multi-Layer | V1_Pivot vs V2_LuxAlgo) "
            f"| TF={tf_pairs} | {len(symbols)} simbol ({args.years}y) | workers={workers} | cache={'ON' if use_cache else 'OFF'}",
            flush=True,
        )

        needed_tfs = sorted({tf for tp in tf_pairs for tf in TF_PAIRS[tp]})
        t_fetch = time.monotonic()
        for idx, sym in enumerate(symbols, start=1):
            ts_s = time.monotonic()
            tags: list[str] = []
            for tf in needed_tfs:
                candles, src = await _fetch_or_download_candles(
                    market="crypto",
                    symbol=sym,
                    timeframe=tf,
                    years=float(args.years),
                    cache_dir=cache_dir,
                    use_cache=use_cache,
                )
                tags.append(f"{tf}:{len(candles)}[{src}]")
            print(
                f"  [fetch {idx:>2}/{len(symbols)}] {sym:<12} {' '.join(tags)} ({time.monotonic() - ts_s:.1f}s)",
                flush=True,
            )
        print(
            f"[SMC-V4-LAYERED-48] Fetch selesai dalam {time.monotonic() - t_fetch:.1f}s. Evaluasi 48 kombinasi...",
            flush=True,
        )

        payloads: list[dict[str, Any]] = []
        for sym in symbols:
            for tp in tf_pairs:
                htf_tf, ltf_tf = TF_PAIRS[tp]
                payloads.append(
                    {
                        "symbol": sym,
                        "tf_pair": tp,
                        "htf_cache_path": str(ohlcv_cache_path("crypto", sym, htf_tf, float(args.years), cache_dir=cache_dir)),
                        "ltf_cache_path": str(ohlcv_cache_path("crypto", sym, ltf_tf, float(args.years), cache_dir=cache_dir)),
                        "smc_cfg": smc_cfg,
                    }
                )

        t_eval = time.monotonic()
        total_jobs = len(payloads)
        done = 0

        def _log_job(sym: str, tp: str, sec: float, n_res: int) -> None:
            nonlocal done
            done += 1
            el = time.monotonic() - t_eval
            eta = (el / done) * (total_jobs - done)
            print(
                f"  [eval {done:>3}/{total_jobs}] {sym:<12} {tp:<6} rows={n_res:>5} ({sec:.1f}s, eta~{eta:.0f}s)",
                flush=True,
            )

        if workers <= 1 or total_jobs <= 1:
            for p in payloads:
                sym, tp, sec, trs = _worker_eval_v4_layered(p)
                all_trades.extend(trs)
                _log_job(sym, tp, sec, len(trs))
        else:
            try:
                with ProcessPoolExecutor(max_workers=workers) as pool:
                    futs = [pool.submit(_worker_eval_v4_layered, p) for p in payloads]
                    for fut in as_completed(futs):
                        sym, tp, sec, trs = fut.result()
                        all_trades.extend(trs)
                        _log_job(sym, tp, sec, len(trs))
            except BrokenProcessPool:
                print("[SMC-V4-LAYERED-48] Worker pool terputus — fallback ke mode sequential...", flush=True)
                all_trades.clear()
                done = 0
                for p in payloads:
                    sym, tp, sec, trs = _worker_eval_v4_layered(p)
                    all_trades.extend(trs)
                    _log_job(sym, tp, sec, len(trs))

    summary_rows = summarize_v4_layered_matrix(all_trades, risk_per_trade_pct=float(args.risk_pct))
    by_tf_rows = summarize_v4_layered_matrix_by_tf(all_trades, tf_pairs, risk_per_trade_pct=float(args.risk_pct))
    v3_csv = Path(args.v3_summary) if args.v3_summary else (out_dir / "smc_v3_matrix_summary.csv")
    v3_map = load_v3_summary_map(v3_csv)

    elapsed = time.monotonic() - t0
    meta = {
        "tf_pairs": ",".join(tf_pairs),
        "n_symbols": len(symbols),
        "years": args.years,
        "risk_pct": args.risk_pct,
        "abnormal_atr": smc_cfg["abnormal_candle_atr_mult"],
        "elapsed_s": elapsed,
    }
    report_txt = format_v4_layered_matrix_report(
        summary_rows, by_tf_rows=by_tf_rows, v3_summary_map=v3_map, meta=meta
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(out_dir / "smc_v4_layered_matrix_summary.csv", summary_rows)
    _write_csv(out_dir / "smc_v4_layered_matrix_by_tf.csv", by_tf_rows)
    _write_csv(
        out_dir / "smc_v4_layered_matrix_trades.csv",
        [asdict(t) for t in all_trades],
        fieldnames=list(SmcV4LayeredTradeResult.__dataclass_fields__.keys()),
    )
    (out_dir / "smc_v4_layered_matrix_report.txt").write_text(report_txt + "\n", encoding="utf-8")

    print("\n" + report_txt, flush=True)
    print(f"\n[SMC-V4-LAYERED-48] Rekap V4 Layered tersimpan (tanpa menimpa V3/V4-nottl) di: {out_dir}", flush=True)
    return {"summary": summary_rows, "by_tf": by_tf_rows, "trades": all_trades, "out_dir": str(out_dir)}


def main() -> None:
    p = argparse.ArgumentParser(description="SMC OB V4 Layered (Conditional Cancel + Multi-Layer) — 48-Combo Runner")
    p.add_argument("--tf-pairs", default="D1_H1,H4_M15", help="Comma-separated TF pairs (only D1_H1,H4_M15)")
    p.add_argument("--symbols", default="", help="Optional comma-separated crypto symbols (overrides --top-n)")
    p.add_argument("--top-n", type=int, default=30, help="Top liquid crypto pairs to test (default 30)")
    p.add_argument("--years", type=float, default=2.0, help="Historical window in years (default 2.0)")
    p.add_argument("--workers", type=int, default=3, help="Worker processes (0 = auto)")
    p.add_argument("--risk-pct", type=float, default=1.0, help="Risk per trade (%) for Net PnL%% & MaxDD%%")
    p.add_argument("--abnormal-atr", type=float, default=2.0, help="Track A abnormal candle ATR multiplier (default 2.0)")
    p.add_argument("--v3-summary", default="", help="Optional path to smc_v3_matrix_summary.csv for V3 vs V4 comparison")
    p.add_argument("--cache-dir", default="", help="Optional OHLCV local cache directory")
    p.add_argument("--no-cache", action="store_true", help="Disable local OHLCV cache")
    p.add_argument("--out-dir", default="", help="Output directory (files prefixed smc_v4_layered_matrix_*)")
    p.add_argument("--synthetic", action="store_true", help="Offline synthetic smoke test mode")
    args = p.parse_args()
    asyncio.run(_main_async(args))


if __name__ == "__main__":
    main()
