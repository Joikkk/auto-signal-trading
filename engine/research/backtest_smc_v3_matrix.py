"""
SMC OB V3 (Optimasi Final) — 48-Combination A/B Test Matrix Runner.

Compares V1_Pivot vs V2_LuxAlgo (Swing=50, Int=5) on profitable timeframes (D1_H1, H4_M15):
  2 Engines (V1_Pivot, V2_LuxAlgo)
  x 2 Tracks (A: Engulfing, B: CHoCH+OB Limit)
  x 2 SL modes (SL_50_ATR, SL_100_ATR)
  x 3 TP modes (TP_RR_3, TP_RR_5, TP_FIBO_786)   [TP_RR_2 removed]
  x 2 BEP modes (BEP_OFF, BEP_ON at +1.5R)
  = 48 Combinations

Realistic Maker/Taker Fee + 0.01% Slippage Scheme:
  - Maker (Limit Entry & Limit TP)        : 0.02% per side (0 slippage)
  - Taker + Slippage (Market Entry & SL)  : 0.05% + 0.01% = 0.06% per side
  - Market Entry -> TP: 0.08% | SL: 0.12% | BEP SL: Entry +/- 0.12% (Net 0.00R)
  - Limit Entry  -> TP: 0.04% | SL: 0.08% | BEP SL: Entry +/- 0.08% (Net 0.00R)
    (Track A Abnormal Candle Fib 50% fallback uses Limit Entry -> Maker 0.02% open)

Outputs (prefix `smc_v3_`, never overwrites V1 or V2):
  - smc_v3_matrix_summary.csv
  - smc_v3_matrix_by_tf.csv
  - smc_v3_matrix_trades.csv
  - smc_v3_matrix_report.txt

Usage:
  python -m engine.research.backtest_smc_v3_matrix --tf-pairs D1_H1,H4_M15 --top-n 30 --years 2.0 --workers 3 --risk-pct 1.0 --abnormal-atr 2.0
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
    scan_symbol_smc_setups,
)
from engine.strategies.smc_ob_luxalgo import scan_symbol_smc_luxalgo_setups

V3_ENGINES: tuple[str, ...] = ("V1_Pivot", "V2_LuxAlgo")
V3_TP_MODES: tuple[str, ...] = ("TP_RR_3", "TP_RR_5", "TP_FIBO_786")
V3_BEP_MODES: tuple[str, ...] = ("BEP_OFF", "BEP_ON")
V3_ALLOWED_TF_PAIRS: tuple[str, ...] = ("D1_H1", "H4_M15")

V3_MATRIX_COMBOS: list[tuple[str, str, str, str, str]] = [
    (engine, track, sl_mode, tp_mode, bep_mode)
    for engine in V3_ENGINES
    for track in TRACKS
    for sl_mode in SL_MODES
    for tp_mode in V3_TP_MODES
    for bep_mode in V3_BEP_MODES
]

# Realistic Fee Constants (Section 3)
MAKER_FEE_PCT = 0.02        # Limit Entry & Limit TP (no slippage)
TAKER_SLIP_FEE_PCT = 0.06   # 0.05% taker + 0.01% slippage (Market Entry & Stop Loss)
BEP_TRIGGER_R = 1.5


@dataclass(frozen=True)
class SmcV3TradeResult:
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
    entry_price: float
    fill_price: float | None
    stop_loss: float
    take_profit: float
    planned_rr: float
    outcome: str         # TP | SL | BEP | CANCELED | OPEN
    gross_r: float
    fees_r: float
    realized_r: float
    bars_held: int
    exit_ts_ms: int | None


def realistic_round_trip_fee_pct(order_type: str, exit_kind: str) -> float:
    """
    Returns total round-trip fee % (open + close):
      - MARKET open (0.06%) + TP Limit (0.02%)     = 0.08%
      - MARKET open (0.06%) + SL/BEP Market (0.06%)= 0.12%
      - LIMIT  open (0.02%) + TP Limit (0.02%)     = 0.04%
      - LIMIT  open (0.02%) + SL/BEP Market (0.06%)= 0.08%
    """
    open_pct = MAKER_FEE_PCT if order_type == "LIMIT" else TAKER_SLIP_FEE_PCT
    close_pct = MAKER_FEE_PCT if exit_kind == "TP" else TAKER_SLIP_FEE_PCT
    return round(open_pct + close_pct, 4)


def simulate_smc_v3_trade(
    *,
    engine: str,
    setup: SmcSetupEvent,
    sl_mode: str,
    tp_mode: str,
    bep_mode: str,
    future_candles: list[Candle],
    tick_size: float | None = None,
) -> SmcV3TradeResult | None:
    """
    Simulates a single V3 SMC OB trade with realistic Maker/Taker fees and optional BEP +1.5R:
      - MARKET: fills at open of first future bar (spread = 0).
      - LIMIT : waits up to setup.ttl_bars (15) LTF bars; if not hit -> CANCELED.
      - BEP_ON: once price reaches +1.5R (high for BULLISH, low for BEARISH), SL moves to
                Entry +/- round_trip_sl_fee% (0.12% for MARKET, 0.08% for LIMIT) so a stop-out
                closes as outcome='BEP' with realized_r = 0.0.
      - Conservative intra-bar order: active SL checked first -> TP -> BEP activation (for next bars).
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
            return SmcV3TradeResult(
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

    tp_fee_pct = realistic_round_trip_fee_pct(setup.order_type, "TP")
    sl_fee_pct = realistic_round_trip_fee_pct(setup.order_type, "SL")
    fees_r_tp = round((fill_price * (tp_fee_pct / 100.0)) / r_plan, 4)
    fees_r_sl = round((fill_price * (sl_fee_pct / 100.0)) / r_plan, 4)

    bep_enabled = bep_mode == "BEP_ON"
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
                return SmcV3TradeResult(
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
                    entry_price=setup.entry_price,
                    fill_price=fill_price,
                    stop_loss=sl,
                    take_profit=tp,
                    planned_rr=round(planned_rr, 3),
                    outcome="BEP",
                    gross_r=fees_r_sl,
                    fees_r=fees_r_sl,
                    realized_r=0.0,
                    bars_held=k - fill_idx + 1,
                    exit_ts_ms=c.ts_ms,
                )
            exit_px = (
                min(float(c.open), sl)
                if (is_bull and float(c.open) < sl)
                else (max(float(c.open), sl) if ((not is_bull) and float(c.open) > sl) else sl)
            )
            gross_r = ((exit_px - fill_price) / r_plan) if is_bull else ((fill_price - exit_px) / r_plan)
            return SmcV3TradeResult(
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
                entry_price=setup.entry_price,
                fill_price=fill_price,
                stop_loss=sl,
                take_profit=tp,
                planned_rr=round(planned_rr, 3),
                outcome="SL",
                gross_r=round(gross_r, 4),
                fees_r=fees_r_sl,
                realized_r=round(gross_r - fees_r_sl, 4),
                bars_held=k - fill_idx + 1,
                exit_ts_ms=c.ts_ms,
            )

        if tp_hit:
            gross_r = ((tp - fill_price) / r_plan) if is_bull else ((fill_price - tp) / r_plan)
            return SmcV3TradeResult(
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
                entry_price=setup.entry_price,
                fill_price=fill_price,
                stop_loss=sl,
                take_profit=tp,
                planned_rr=round(planned_rr, 3),
                outcome="TP",
                gross_r=round(gross_r, 4),
                fees_r=fees_r_tp,
                realized_r=round(gross_r - fees_r_tp, 4),
                bars_held=k - fill_idx + 1,
                exit_ts_ms=c.ts_ms,
            )

        # Activate BEP + Fee for subsequent bars once +1.5R is touched
        if bep_enabled and not bep_active:
            reached_bep = (c.high >= bep_trigger_px) if is_bull else (c.low <= bep_trigger_px)
            if reached_bep:
                bep_active = True
                active_sl = bep_sl_px

    return SmcV3TradeResult(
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
        entry_price=setup.entry_price,
        fill_price=fill_price,
        stop_loss=sl,
        take_profit=tp,
        planned_rr=round(planned_rr, 3),
        outcome="OPEN",
        gross_r=0.0,
        fees_r=0.0,
        realized_r=0.0,
        bars_held=len(future_candles) - fill_idx,
        exit_ts_ms=None,
    )


def _summarize_v3_slice(trades: list[SmcV3TradeResult], *, risk_per_trade_pct: float = 1.0) -> dict[str, Any]:
    canceled = sum(1 for t in trades if t.outcome == "CANCELED")
    open_trades = sum(1 for t in trades if t.outcome == "OPEN")
    closed = sorted(
        [t for t in trades if t.outcome in {"TP", "SL", "BEP"}],
        key=lambda x: (x.exit_ts_ms or x.trigger_ts_ms, x.symbol),
    )
    n = len(closed)
    tp_cnt = sum(1 for t in closed if t.outcome == "TP")
    sl_cnt = sum(1 for t in closed if t.outcome == "SL")
    bep_cnt = sum(1 for t in closed if t.outcome == "BEP")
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
        "canceled_orders": canceled,
        "open_trades": open_trades,
    }


def summarize_v3_matrix(
    trades: list[SmcV3TradeResult], *, risk_per_trade_pct: float = 1.0
) -> list[dict[str, Any]]:
    by_combo: dict[tuple[str, str, str, str, str], list[SmcV3TradeResult]] = {c: [] for c in V3_MATRIX_COMBOS}
    for t in trades:
        key = (t.engine, t.track, t.sl_mode, t.tp_mode, t.bep_mode)
        if key in by_combo:
            by_combo[key].append(t)

    rows: list[dict[str, Any]] = []
    for idx, (eng, track, sl_mode, tp_mode, bep_mode) in enumerate(V3_MATRIX_COMBOS, start=1):
        sub = by_combo[(eng, track, sl_mode, tp_mode, bep_mode)]
        overall = _summarize_v3_slice(sub, risk_per_trade_pct=risk_per_trade_pct)
        norm = _summarize_v3_slice(
            [t for t in sub if t.ema21_flag == "NORMAL"], risk_per_trade_pct=risk_per_trade_pct
        )
        caut = _summarize_v3_slice(
            [t for t in sub if t.ema21_flag == "CAUTION"], risk_per_trade_pct=risk_per_trade_pct
        )
        rows.append(
            {
                "combo_id": f"V3_{idx:02d}",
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
                "caution_trades": caut["total_trades"],
                "caution_bep_trades": caut["bep_trades"],
                "caution_win_rate_pct": caut["win_rate_pct"],
                "caution_total_r": caut["total_r"],
                "caution_exp_r": caut["expectancy_r"],
            }
        )
    return rows


def summarize_v3_matrix_by_tf(
    trades: list[SmcV3TradeResult], tf_pairs: list[str], *, risk_per_trade_pct: float = 1.0
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for tp in tf_pairs:
        tp_trades = [t for t in trades if t.tf_pair == tp]
        for row in summarize_v3_matrix(tp_trades, risk_per_trade_pct=risk_per_trade_pct):
            out.append({"tf_pair": tp, **row})
    return out


def format_v3_matrix_report(
    summary_rows: list[dict[str, Any]],
    *,
    by_tf_rows: list[dict[str, Any]] | None = None,
    meta: dict[str, Any] | None = None,
) -> str:
    m = meta or {}
    lines: list[str] = []
    sep = "=" * 152
    lines.append(sep)
    lines.append("SMC V3 FINAL OPTIMIZATION — 48-COMBINATION A/B TEST (V1_Pivot vs V2_LuxAlgo | Realistic Fee | BEP 1.5R)")
    if m:
        lines.append(
            f"TF Pairs: {m.get('tf_pairs')} | Symbols: {m.get('n_symbols')} | Years: {m.get('years')} | "
            f"Risk/Trade: {m.get('risk_pct')}% | Abnormal ATR: {m.get('abnormal_atr')}x | "
            f"LuxAlgo: Swing=50/Int=5 | Elapsed: {m.get('elapsed_s', 0):.1f}s"
        )
    lines.append(sep)

    # 1. Top 15 Overall (ALL vs NORMAL EMA21) — ranked by NORMAL Total R, showing ALL side-by-side
    lines.append("\n[1] TOP 15 KOMBINASI KESELURUHAN (Ranked by NORMAL EMA21 Total R, dibandingkan langsung dengan ALL)")
    hdr = (
        f"{'Rk':<3} {'Combo':<44} | "
        f"{'ALL (Trd/BEP/WR%/TotalR/DD%/PF)':<36} | "
        f"{'NORMAL EMA21 (Trd/BEP/WR%/TotalR/DD%/PF)':<40} | {'Canc':>4}"
    )
    lines.append(hdr)
    lines.append("-" * 152)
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
        lines.append(f"#{rk:<2} {r['combo_name']:<44} | {all_s:<36} | {norm_s:<40} | {r['canceled_orders']:>4}")

    # 2. Direct Comparison: Top 5 BEP_OFF vs BEP_ON
    lines.append("\n[2] PERBANDINGAN LANGSUNG: TOP 5 BEP_OFF vs BEP_ON (Dampak BEP +1.5R pada Net R, PF, MaxDD)")
    by_base: dict[tuple[str, str, str, str], dict[str, dict[str, Any]]] = {}
    for r in summary_rows:
        base_key = (r["engine"], r["track"], r["sl_mode"], r["tp_mode"])
        by_base.setdefault(base_key, {})[r["bep_mode"]] = r

    top5_bases = sorted(
        by_base.items(),
        key=lambda kv: max(
            kv[1].get("BEP_OFF", {}).get("normal_total_r", -1e9),
            kv[1].get("BEP_ON", {}).get("normal_total_r", -1e9),
        ),
        reverse=True,
    )[:5]
    lines.append(
        f"{'Base Setup':<37} | {'BEP_OFF NORMAL (R / PF / DD%)':<31} | "
        f"{'BEP_ON NORMAL (R / PF / DD% / BEP)':<35} | {'Delta R':>8} | {'Delta DD':>8}"
    )
    lines.append("-" * 152)
    for (eng, trk, slm, tpm), pair in top5_bases:
        off = pair.get("BEP_OFF")
        on = pair.get("BEP_ON")
        if not off or not on:
            continue
        base_lbl = f"{eng}_Track{trk}_{slm}_{tpm}"
        off_s = f"{off['normal_total_r']:+7.2f}R / PF {off['normal_pf']:4.2f} / DD {off['normal_max_dd_pct']:5.1f}%"
        on_s = (
            f"{on['normal_total_r']:+7.2f}R / PF {on['normal_pf']:4.2f} / "
            f"DD {on['normal_max_dd_pct']:5.1f}% / {on['normal_bep_trades']:>3} BEP"
        )
        d_r = on["normal_total_r"] - off["normal_total_r"]
        d_dd = on["normal_max_dd_pct"] - off["normal_max_dd_pct"]
        lines.append(f"{base_lbl:<37} | {off_s:<31} | {on_s:<35} | {d_r:+7.2f}R | {d_dd:+7.1f}%")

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
                    f"R={r['normal_total_r']:+6.2f}R DD={r['normal_max_dd_pct']:4.1f}% PF={r['normal_pf']:4.2f}"
                )

    lines.append("\n" + sep)
    return "\n".join(lines)


def evaluate_symbol_v3_all_48_combos(
    *,
    symbol: str,
    tf_pair: str,
    htf_candles: list[Candle],
    ltf_candles: list[Candle],
    smc_cfg: dict[str, Any],
) -> list[SmcV3TradeResult]:
    """Scans both V1_Pivot and V2_LuxAlgo (Track A & B) once, then simulates all 48 combinations."""
    if len(htf_candles) < 215 or len(ltf_candles) < 50:
        return []
    htf_df = candles_to_df(htf_candles)
    ltf_df = candles_to_df(ltf_candles)
    results: list[SmcV3TradeResult] = []

    scanners = (
        ("V1_Pivot", scan_symbol_smc_setups),
        ("V2_LuxAlgo", scan_symbol_smc_luxalgo_setups),
    )
    for eng_name, scan_fn in scanners:
        for track in TRACKS:
            setups = scan_fn(
                symbol=symbol,
                tf_pair=tf_pair,
                htf_df=htf_df,
                ltf_df=ltf_df,
                track=track,
                cfg=smc_cfg,
            )
            for st in setups:
                future = ltf_candles[st.trigger_idx + 1 :]
                if not future:
                    continue
                for sl_mode in SL_MODES:
                    for tp_mode in V3_TP_MODES:
                        for bep_mode in V3_BEP_MODES:
                            tr = simulate_smc_v3_trade(
                                engine=eng_name,
                                setup=st,
                                sl_mode=sl_mode,
                                tp_mode=tp_mode,
                                bep_mode=bep_mode,
                                future_candles=future,
                            )
                            if tr is not None:
                                results.append(tr)
    return results


def _worker_eval_v3(payload: dict[str, Any]) -> tuple[str, str, float, list[SmcV3TradeResult]]:
    t0 = time.monotonic()
    symbol = str(payload["symbol"])
    tf_pair = str(payload["tf_pair"])
    htf_candles = load_candles_cache(Path(payload["htf_cache_path"])) or []
    ltf_candles = load_candles_cache(Path(payload["ltf_cache_path"])) or []
    trades = evaluate_symbol_v3_all_48_combos(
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
    # Lock LuxAlgo V2 parameters per Section 2 (Swing=50, Internal=5)
    smc_cfg["luxalgo_swing_length"] = 50
    smc_cfg["luxalgo_internal_length"] = 5

    tf_pairs = [x.strip().upper() for x in args.tf_pairs.split(",") if x.strip()]
    invalid = [x for x in tf_pairs if x not in V3_ALLOWED_TF_PAIRS]
    if invalid:
        raise SystemExit(f"TF pair tidak diizinkan untuk V3: {invalid}. Hanya: {list(V3_ALLOWED_TF_PAIRS)}")

    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_MATRIX_OUT_DIR
    cache_dir = Path(args.cache_dir) if args.cache_dir else DEFAULT_CACHE_DIR
    use_cache = not bool(args.no_cache)
    workers = _resolve_workers(int(args.workers))
    t0 = time.monotonic()

    all_trades: list[SmcV3TradeResult] = []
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
                    evaluate_symbol_v3_all_48_combos(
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
            f"[SMC-V3-48] Menjalankan 48 Kombinasi (V1_Pivot vs V2_LuxAlgo | Realistic Fee | BEP 1.5R) "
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
        print(f"[SMC-V3-48] Fetch selesai dalam {time.monotonic() - t_fetch:.1f}s. Evaluasi 48 kombinasi...", flush=True)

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
                sym, tp, sec, trs = _worker_eval_v3(p)
                all_trades.extend(trs)
                _log_job(sym, tp, sec, len(trs))
        else:
            try:
                with ProcessPoolExecutor(max_workers=workers) as pool:
                    futs = [pool.submit(_worker_eval_v3, p) for p in payloads]
                    for fut in as_completed(futs):
                        sym, tp, sec, trs = fut.result()
                        all_trades.extend(trs)
                        _log_job(sym, tp, sec, len(trs))
            except BrokenProcessPool:
                print("[SMC-V3-48] Worker pool terputus — fallback ke mode sequential...", flush=True)
                all_trades.clear()
                done = 0
                for p in payloads:
                    sym, tp, sec, trs = _worker_eval_v3(p)
                    all_trades.extend(trs)
                    _log_job(sym, tp, sec, len(trs))

    summary_rows = summarize_v3_matrix(all_trades, risk_per_trade_pct=float(args.risk_pct))
    by_tf_rows = summarize_v3_matrix_by_tf(all_trades, tf_pairs, risk_per_trade_pct=float(args.risk_pct))
    elapsed = time.monotonic() - t0
    meta = {
        "tf_pairs": ",".join(tf_pairs),
        "n_symbols": len(symbols),
        "years": args.years,
        "risk_pct": args.risk_pct,
        "abnormal_atr": smc_cfg["abnormal_candle_atr_mult"],
        "elapsed_s": elapsed,
    }
    report_txt = format_v3_matrix_report(summary_rows, by_tf_rows=by_tf_rows, meta=meta)

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(out_dir / "smc_v3_matrix_summary.csv", summary_rows)
    _write_csv(out_dir / "smc_v3_matrix_by_tf.csv", by_tf_rows)
    _write_csv(
        out_dir / "smc_v3_matrix_trades.csv",
        [asdict(t) for t in all_trades],
        fieldnames=list(SmcV3TradeResult.__dataclass_fields__.keys()),
    )
    (out_dir / "smc_v3_matrix_report.txt").write_text(report_txt + "\n", encoding="utf-8")

    print("\n" + report_txt, flush=True)
    print(f"\n[SMC-V3-48] Rekap V3 tersimpan (tanpa menimpa V1/V2) di: {out_dir}", flush=True)
    return {"summary": summary_rows, "by_tf": by_tf_rows, "trades": all_trades, "out_dir": str(out_dir)}


def main() -> None:
    p = argparse.ArgumentParser(description="SMC OB V3 — 48-Combination Final Optimization Matrix Runner")
    p.add_argument("--tf-pairs", default="D1_H1,H4_M15", help="Comma-separated TF pairs (only D1_H1,H4_M15)")
    p.add_argument("--symbols", default="", help="Optional comma-separated crypto symbols (overrides --top-n)")
    p.add_argument("--top-n", type=int, default=30, help="Top liquid crypto pairs to test (default 30)")
    p.add_argument("--years", type=float, default=2.0, help="Historical window in years (default 2.0)")
    p.add_argument("--workers", type=int, default=3, help="Worker processes (0 = auto)")
    p.add_argument("--risk-pct", type=float, default=1.0, help="Risk per trade (%) for Net PnL%% & MaxDD%%")
    p.add_argument("--abnormal-atr", type=float, default=2.0, help="Track A abnormal candle ATR multiplier (default 2.0)")
    p.add_argument("--cache-dir", default="", help="Optional OHLCV local cache directory")
    p.add_argument("--no-cache", action="store_true", help="Disable local OHLCV cache")
    p.add_argument("--out-dir", default="", help="Output directory (files prefixed smc_v3_matrix_*)")
    p.add_argument("--synthetic", action="store_true", help="Offline synthetic smoke test mode")
    args = p.parse_args()
    asyncio.run(_main_async(args))


if __name__ == "__main__":
    main()
