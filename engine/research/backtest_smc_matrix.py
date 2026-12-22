"""
SMC OB + Engulfing (Track A) / CHoCH + OB (Track B) — 16-Combination Backtest Matrix Runner.

Tests all 16 combinations in a single run:
  2 Tracks (A, B) x 2 SL modes (SL_50_ATR, SL_100_ATR) x 4 TP modes (TP_RR_2, TP_RR_3, TP_RR_5, TP_FIBO_786)

Across the 3 allowed Cross-TF pairs (D1_H1, H4_M15, H1_M5; never M15->M1):
  - Spread = 0 (not added to Entry or SL)
  - Standard crypto trading fee deducted in R (`fees` in strategy_params.yaml)
  - Reuses disk OHLCV cache and runs multi-core per symbol

Usage (Local Runner / Docker):
  python -m engine.research.backtest_smc_matrix --top-n 20 --years 1.5 --workers 3
  python -m engine.research.backtest_smc_matrix --tf-pairs D1_H1,H4_M15,H1_M5 --symbols BTCUSDT,ETHUSDT,SOLUSDT --years 2 --workers 3
  python -m engine.research.backtest_smc_matrix --synthetic
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import math
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from dataclasses import asdict
from pathlib import Path
from typing import Any

from engine.config_loader import get_data_dir, load_env, load_strategy_params
from engine.indicators.ta_core import candles_to_df
from engine.providers.base import Candle
from engine.providers.binance_futures_provider import BinanceFuturesProvider
from engine.research.ablation_v11 import generate_synthetic_candles
from engine.research.build_dataset import (
    DEFAULT_CACHE_DIR,
    _fetch_or_download_candles,
    _resolve_workers,
    load_candles_cache,
    ohlcv_cache_path,
)
from engine.strategies.smc_ob import (
    SL_MODES,
    SMC_MATRIX_COMBOS,
    TF_DURATION_MS,
    TF_PAIRS,
    TP_MODES,
    TRACKS,
    SmcTradeResult,
    scan_symbol_smc_setups,
    simulate_smc_trade,
)

DEFAULT_MATRIX_OUT_DIR = get_data_dir() / "research" / "smc_ob_matrix"


def _summarize_slice(trades: list[SmcTradeResult], *, risk_per_trade_pct: float = 1.0) -> dict[str, Any]:
    canceled = sum(1 for t in trades if t.outcome == "CANCELED")
    open_trades = sum(1 for t in trades if t.outcome == "OPEN")
    closed = sorted(
        [t for t in trades if t.outcome in {"TP", "SL"}],
        key=lambda x: (x.exit_ts_ms or x.trigger_ts_ms, x.symbol),
    )
    n = len(closed)
    wins = sum(1 for t in closed if t.realized_r > 0)
    win_rate = (wins / n * 100.0) if n else 0.0
    total_r = sum(t.realized_r for t in closed)
    exp_r = (total_r / n) if n else 0.0
    gross_win = sum(t.realized_r for t in closed if t.realized_r > 0)
    gross_loss = abs(sum(t.realized_r for t in closed if t.realized_r < 0))
    pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

    # Compounded equity curve at fixed fractional risk per trade (default 1.0% per 1R)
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

    net_pnl_pct = equity - 100.0
    return {
        "total_trades": n,
        "wins": wins,
        "win_rate_pct": round(win_rate, 2),
        "total_r": round(total_r, 3),
        "expectancy_r": round(exp_r, 4),
        "net_pnl_pct": round(net_pnl_pct, 2),
        "max_dd_pct": round(max_dd_pct, 2),
        "max_dd_r": round(max_dd_r, 3),
        "profit_factor": round(pf, 3),
        "canceled_orders": canceled,
        "open_trades": open_trades,
    }


def summarize_matrix(
    trades: list[SmcTradeResult], *, risk_per_trade_pct: float = 1.0
) -> list[dict[str, Any]]:
    """Aggregates all 16 combinations with NORMAL vs CAUTION EMA21 breakdown."""
    by_combo: dict[tuple[str, str, str], list[SmcTradeResult]] = {c: [] for c in SMC_MATRIX_COMBOS}
    for t in trades:
        key = (t.track, t.sl_mode, t.tp_mode)
        if key in by_combo:
            by_combo[key].append(t)

    rows: list[dict[str, Any]] = []
    for idx, (track, sl_mode, tp_mode) in enumerate(SMC_MATRIX_COMBOS, start=1):
        sub = by_combo[(track, sl_mode, tp_mode)]
        overall = _summarize_slice(sub, risk_per_trade_pct=risk_per_trade_pct)
        norm = _summarize_slice([t for t in sub if t.ema21_flag == "NORMAL"], risk_per_trade_pct=risk_per_trade_pct)
        caut = _summarize_slice([t for t in sub if t.ema21_flag == "CAUTION"], risk_per_trade_pct=risk_per_trade_pct)
        rows.append(
            {
                "combo_id": f"C{idx:02d}",
                "combo_name": f"Track{track}_{sl_mode}_{tp_mode}",
                "track": track,
                "sl_mode": sl_mode,
                "tp_mode": tp_mode,
                **overall,
                "normal_trades": norm["total_trades"],
                "normal_win_rate_pct": norm["win_rate_pct"],
                "normal_total_r": norm["total_r"],
                "normal_exp_r": norm["expectancy_r"],
                "caution_trades": caut["total_trades"],
                "caution_win_rate_pct": caut["win_rate_pct"],
                "caution_total_r": caut["total_r"],
                "caution_exp_r": caut["expectancy_r"],
            }
        )
    return rows


def summarize_matrix_by_tf(
    trades: list[SmcTradeResult], tf_pairs: list[str], *, risk_per_trade_pct: float = 1.0
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for tp in tf_pairs:
        tp_trades = [t for t in trades if t.tf_pair == tp]
        for row in summarize_matrix(tp_trades, risk_per_trade_pct=risk_per_trade_pct):
            out.append({"tf_pair": tp, **row})
    return out


def format_matrix_report(
    summary_rows: list[dict[str, Any]],
    *,
    by_tf_rows: list[dict[str, Any]] | None = None,
    meta: dict[str, Any] | None = None,
) -> str:
    ranked = sorted(summary_rows, key=lambda r: (r["total_r"], r["profit_factor"], r["win_rate_pct"]), reverse=True)
    lines: list[str] = []
    m = meta or {}
    lines.append("=" * 138)
    lines.append(
        f"SMC OB + ENGULFING (TRACK A) / CHOCH+OB (TRACK B) — 16-COMBINATION BACKTEST MATRIX"
    )
    if m:
        lines.append(
            f"TF Pairs: {m.get('tf_pairs')} | Symbols: {m.get('n_symbols')} | Years: {m.get('years')} | "
            f"Risk/Trade: {m.get('risk_pct')}% | Abnormal ATR: {m.get('abnormal_atr')}x | Elapsed: {m.get('elapsed_s', 0):.1f}s"
        )
    lines.append("=" * 138)
    hdr = (
        f"{'Rank':<4} {'Combo':<29} {'Trd':>5} {'WR%':>6} {'TotalR':>8} {'NetPnL%':>8} "
        f"{'MaxDD%':>7} {'PF':>6} {'Canc':>5} | {'NORMAL (n/WR%/R)':<22} | {'CAUTION (n/WR%/R)':<22}"
    )
    lines.append(hdr)
    lines.append("-" * 138)
    for rk, r in enumerate(ranked, start=1):
        norm_s = f"{r['normal_trades']:>3} / {r['normal_win_rate_pct']:5.1f}% / {r['normal_total_r']:+6.2f}R"
        caut_s = f"{r['caution_trades']:>3} / {r['caution_win_rate_pct']:5.1f}% / {r['caution_total_r']:+6.2f}R"
        lines.append(
            f"#{rk:<3} {r['combo_name']:<29} {r['total_trades']:>5} {r['win_rate_pct']:5.1f}% "
            f"{r['total_r']:+8.2f} {r['net_pnl_pct']:+7.2f}% {r['max_dd_pct']:6.2f}% "
            f"{r['profit_factor']:6.2f} {r['canceled_orders']:>5} | {norm_s:<22} | {caut_s:<22}"
        )
    lines.append("=" * 138)

    if by_tf_rows:
        lines.append("\n--- Top 3 Kombinasi per Pasangan Timeframe ---")
        tf_list = list(dict.fromkeys(r["tf_pair"] for r in by_tf_rows))
        for tp in tf_list:
            sub = sorted(
                [r for r in by_tf_rows if r["tf_pair"] == tp],
                key=lambda r: (r["total_r"], r["profit_factor"]),
                reverse=True,
            )[:3]
            lines.append(f"\n[{tp}] ({TF_PAIRS[tp][0].upper()} -> {TF_PAIRS[tp][1].upper()}):")
            for r in sub:
                lines.append(
                    f"  {r['combo_name']:<29} Trd={r['total_trades']:>4} WR={r['win_rate_pct']:5.1f}% "
                    f"TotalR={r['total_r']:+7.2f}R NetPnL={r['net_pnl_pct']:+6.2f}% MaxDD={r['max_dd_pct']:5.2f}% "
                    f"PF={r['profit_factor']:.2f} Canc={r['canceled_orders']}"
                )
    return "\n".join(lines)


def evaluate_symbol_all_16_combos(
    *,
    symbol: str,
    tf_pair: str,
    htf_candles: list[Candle],
    ltf_candles: list[Candle],
    smc_cfg: dict[str, Any],
    fees_cfg: dict[str, Any],
) -> list[SmcTradeResult]:
    """
    Scans Track A and Track B setups ONCE per (symbol, tf_pair), then simulates all
    2 SL x 4 TP = 8 combinations for each track (total 16 combinations).
    """
    if len(htf_candles) < 215 or len(ltf_candles) < 50:
        return []
    htf_df = candles_to_df(htf_candles)
    ltf_df = candles_to_df(ltf_candles)
    results: list[SmcTradeResult] = []

    for track in TRACKS:
        setups = scan_symbol_smc_setups(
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
                for tp_mode in TP_MODES:
                    tr = simulate_smc_trade(
                        setup=st,
                        sl_mode=sl_mode,
                        tp_mode=tp_mode,
                        future_candles=future,
                        fees_cfg=fees_cfg,
                    )
                    if tr is not None:
                        results.append(tr)
    return results


def _worker_eval_symbol(payload: dict[str, Any]) -> tuple[str, str, float, list[SmcTradeResult]]:
    t0 = time.monotonic()
    symbol = str(payload["symbol"])
    tf_pair = str(payload["tf_pair"])
    htf_path = Path(payload["htf_cache_path"])
    ltf_path = Path(payload["ltf_cache_path"])
    htf_candles = load_candles_cache(htf_path) or []
    ltf_candles = load_candles_cache(ltf_path) or []
    trades = evaluate_symbol_all_16_combos(
        symbol=symbol,
        tf_pair=tf_pair,
        htf_candles=htf_candles,
        ltf_candles=ltf_candles,
        smc_cfg=payload["smc_cfg"],
        fees_cfg=payload["fees_cfg"],
    )
    return symbol, tf_pair, time.monotonic() - t0, trades


def _resample_from_ltf(ltf_candles: list[Candle], htf_tf: str) -> list[Candle]:
    """Synthetic helper: builds HTF candles cleanly from LTF synthetic candles."""
    dur = TF_DURATION_MS[htf_tf]
    buckets: dict[int, list[Candle]] = {}
    for c in ltf_candles:
        b = (c.ts_ms // dur) * dur
        buckets.setdefault(b, []).append(c)
    out: list[Candle] = []
    for b in sorted(buckets):
        grp = buckets[b]
        out.append(
            Candle(
                ts_ms=b,
                open=grp[0].open,
                high=max(x.high for x in grp),
                low=min(x.low for x in grp),
                close=grp[-1].close,
                volume=sum(x.volume for x in grp),
            )
        )
    return out


def _write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = fieldnames or (list(rows[0].keys()) if rows else [])
    if not cols:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols)
        writer.writeheader()
        writer.writerows(rows)


async def _main_async(args: argparse.Namespace) -> dict[str, Any]:
    load_env()
    params = load_strategy_params()
    smc_cfg = dict(params.get("smc_ob") or {})
    if args.abnormal_atr is not None:
        smc_cfg["abnormal_candle_atr_mult"] = float(args.abnormal_atr)
    fees_cfg = dict(params.get("fees") or {})

    tf_pairs = [x.strip().upper() for x in args.tf_pairs.split(",") if x.strip()]
    invalid = [x for x in tf_pairs if x not in TF_PAIRS]
    if invalid:
        raise SystemExit(f"TF pair tidak valid: {invalid}. Hanya diizinkan: {list(TF_PAIRS)}")

    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_MATRIX_OUT_DIR
    cache_dir = Path(args.cache_dir) if args.cache_dir else DEFAULT_CACHE_DIR
    use_cache = not bool(args.no_cache)
    workers = _resolve_workers(int(args.workers))
    t0 = time.monotonic()

    all_trades: list[SmcTradeResult] = []
    symbols: list[str] = []

    if args.synthetic:
        symbols = [f"SYN{i + 1}USDT" for i in range(3)]
        for s_idx, sym in enumerate(symbols):
            for tp in tf_pairs:
                htf_tf, ltf_tf = TF_PAIRS[tp]
                step_ms = TF_DURATION_MS[ltf_tf]
                ratio = max(1, TF_DURATION_MS[htf_tf] // step_ms)
                n_ltf = min(8000, max(260 * ratio, 1200))
                ltf_c = generate_synthetic_candles(n_ltf, step_ms, seed=101 + s_idx * 17)
                htf_c = _resample_from_ltf(ltf_c, htf_tf)
                all_trades.extend(
                    evaluate_symbol_all_16_combos(
                        symbol=sym,
                        tf_pair=tp,
                        htf_candles=htf_c,
                        ltf_candles=ltf_c,
                        smc_cfg=smc_cfg,
                        fees_cfg=fees_cfg,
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
            f"[SMC-MATRIX] Menjalankan 16 Kombinasi | TF={tf_pairs} | {len(symbols)} simbol ({args.years}y) "
            f"| workers={workers} | cache={'ON' if use_cache else 'OFF'}",
            flush=True,
        )

        # Stage 1: Fetch & cache unique (symbol, tf) pairs once
        needed_tfs = sorted({tf for tp in tf_pairs for tf in TF_PAIRS[tp]})
        t_fetch = time.monotonic()
        for idx, sym in enumerate(symbols, start=1):
            ts_s = time.monotonic()
            tags: list[str] = []
            for tf in needed_tfs:
                # 1d needs slightly more history (>=220 bars for EMA200), ensure >=1.0y for 1d
                eff_years = max(float(args.years), 1.2) if tf == "1d" else float(args.years)
                candles, src = await _fetch_or_download_candles(
                    market="crypto",
                    symbol=sym,
                    timeframe=tf,
                    years=eff_years,
                    cache_dir=cache_dir,
                    use_cache=use_cache,
                )
                tags.append(f"{tf}:{len(candles)}[{src}]")
            print(
                f"  [fetch {idx}/{len(symbols)}] {sym:<12} {' '.join(tags)} ({time.monotonic() - ts_s:.1f}s)",
                flush=True,
            )
        print(f"[SMC-MATRIX] Fetch selesai dalam {time.monotonic() - t_fetch:.1f}s. Evaluasi 16 kombinasi...", flush=True)

        # Stage 2: Build worker payloads reading directly from disk cache (lean RAM)
        payloads: list[dict[str, Any]] = []
        for sym in symbols:
            for tp in tf_pairs:
                htf_tf, ltf_tf = TF_PAIRS[tp]
                htf_years = max(float(args.years), 1.2) if htf_tf == "1d" else float(args.years)
                ltf_years = float(args.years)
                payloads.append(
                    {
                        "symbol": sym,
                        "tf_pair": tp,
                        "htf_cache_path": str(ohlcv_cache_path("crypto", sym, htf_tf, htf_years, cache_dir=cache_dir)),
                        "ltf_cache_path": str(ohlcv_cache_path("crypto", sym, ltf_tf, ltf_years, cache_dir=cache_dir)),
                        "smc_cfg": smc_cfg,
                        "fees_cfg": fees_cfg,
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
                f"  [eval {done:>3}/{total_jobs}] {sym:<12} {tp:<6} rows={n_res:>4} ({sec:.1f}s, eta~{eta:.0f}s)",
                flush=True,
            )

        if workers <= 1 or total_jobs <= 1:
            for p in payloads:
                sym, tp, sec, trs = _worker_eval_symbol(p)
                all_trades.extend(trs)
                _log_job(sym, tp, sec, len(trs))
        else:
            try:
                with ProcessPoolExecutor(max_workers=workers) as pool:
                    futs = [pool.submit(_worker_eval_symbol, p) for p in payloads]
                    for fut in as_completed(futs):
                        sym, tp, sec, trs = fut.result()
                        all_trades.extend(trs)
                        _log_job(sym, tp, sec, len(trs))
            except BrokenProcessPool:
                print("[SMC-MATRIX] Worker pool terputus — fallback ke mode sequential...", flush=True)
                all_trades.clear()
                done = 0
                for p in payloads:
                    sym, tp, sec, trs = _worker_eval_symbol(p)
                    all_trades.extend(trs)
                    _log_job(sym, tp, sec, len(trs))

    summary_rows = summarize_matrix(all_trades, risk_per_trade_pct=float(args.risk_pct))
    by_tf_rows = summarize_matrix_by_tf(all_trades, tf_pairs, risk_per_trade_pct=float(args.risk_pct))
    elapsed = time.monotonic() - t0
    meta = {
        "tf_pairs": ",".join(tf_pairs),
        "n_symbols": len(symbols),
        "years": args.years,
        "risk_pct": args.risk_pct,
        "abnormal_atr": smc_cfg.get("abnormal_candle_atr_mult", 2.0),
        "elapsed_s": elapsed,
    }
    report_txt = format_matrix_report(summary_rows, by_tf_rows=by_tf_rows, meta=meta)

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(out_dir / "smc_matrix_summary.csv", summary_rows)
    _write_csv(out_dir / "smc_matrix_by_tf.csv", by_tf_rows)
    _write_csv(
        out_dir / "smc_matrix_trades.csv",
        [asdict(t) for t in all_trades],
        fieldnames=list(SmcTradeResult.__dataclass_fields__.keys()),
    )
    (out_dir / "smc_matrix_report.txt").write_text(report_txt + "\n", encoding="utf-8")

    print("\n" + report_txt, flush=True)
    print(f"\n[SMC-MATRIX] Rekap tersimpan di: {out_dir}", flush=True)
    return {"summary": summary_rows, "by_tf": by_tf_rows, "trades": all_trades, "out_dir": str(out_dir)}


def main() -> None:
    p = argparse.ArgumentParser(description="SMC OB + Engulfing/CHoCH — 16-Combination Backtest Matrix Runner")
    p.add_argument("--tf-pairs", default="D1_H1,H4_M15,H1_M5", help="Comma-separated TF pairs (D1_H1,H4_M15,H1_M5)")
    p.add_argument("--symbols", default="", help="Optional comma-separated crypto symbols (overrides --top-n)")
    p.add_argument("--top-n", type=int, default=15, help="Top liquid crypto pairs to test")
    p.add_argument("--years", type=float, default=1.5, help="Historical window in years")
    p.add_argument("--workers", type=int, default=3, help="Worker processes (0 = auto)")
    p.add_argument("--risk-pct", type=float, default=1.0, help="Risk per trade (%) for Net PnL%% & MaxDD%%")
    p.add_argument("--abnormal-atr", type=float, default=None, help="Override Track A abnormal candle ATR multiplier (e.g. 2.0 or 2.5)")
    p.add_argument("--cache-dir", default="", help="Optional OHLCV local cache directory")
    p.add_argument("--no-cache", action="store_true", help="Disable local OHLCV cache")
    p.add_argument("--out-dir", default="", help="Output directory for summary & trades CSV")
    p.add_argument("--synthetic", action="store_true", help="Offline synthetic smoke test mode")
    args = p.parse_args()
    asyncio.run(_main_async(args))


if __name__ == "__main__":
    main()
