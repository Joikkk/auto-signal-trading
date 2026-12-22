"""
SMC OB V2 (LuxAlgo Structure + OB Engine) — 16-Combination A/B Test Matrix Runner.

Apples-to-apples comparison against Baseline V1 (`backtest_smc_matrix.py`):
  - Same 16 combinations: 2 Tracks (A, B) x 2 SL (SL_50_ATR, SL_100_ATR) x 4 TP (TP_RR_2, TP_RR_3, TP_RR_5, TP_FIBO_786)
  - Same 3 TF pairs: D1_H1, H4_M15, H1_M5 (never M15->M1)
  - Reuses the exact same disk OHLCV cache as Baseline V1
  - Saves output under `smc_luxalgo_matrix_*` prefix so Baseline V1 files are NEVER overwritten:
      * smc_luxalgo_matrix_summary.csv
      * smc_luxalgo_matrix_by_tf.csv
      * smc_luxalgo_matrix_trades.csv
      * smc_luxalgo_matrix_report.txt

Usage (Local Runner / Docker):
  python -m engine.research.backtest_smc_luxalgo_matrix --tf-pairs D1_H1,H4_M15,H1_M5 --top-n 15 --years 1.5 --workers 3 --risk-pct 1.0 --abnormal-atr 2.0
"""
from __future__ import annotations

import argparse
import asyncio
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from dataclasses import asdict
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
    format_matrix_report,
    summarize_matrix,
    summarize_matrix_by_tf,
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
    TP_MODES,
    TRACKS,
    SmcTradeResult,
    simulate_smc_trade,
)
from engine.strategies.smc_ob_luxalgo import scan_symbol_smc_luxalgo_setups


def evaluate_symbol_luxalgo_all_16_combos(
    *,
    symbol: str,
    tf_pair: str,
    htf_candles: list[Candle],
    ltf_candles: list[Candle],
    smc_cfg: dict[str, Any],
    fees_cfg: dict[str, Any],
) -> list[SmcTradeResult]:
    """Scans LuxAlgo Track A and Track B setups once per (symbol, tf_pair) and simulates all 16 combos."""
    if len(htf_candles) < 215 or len(ltf_candles) < 50:
        return []
    htf_df = candles_to_df(htf_candles)
    ltf_df = candles_to_df(ltf_candles)
    results: list[SmcTradeResult] = []

    for track in TRACKS:
        setups = scan_symbol_smc_luxalgo_setups(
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


def _worker_eval_luxalgo(payload: dict[str, Any]) -> tuple[str, str, float, list[SmcTradeResult]]:
    t0 = time.monotonic()
    symbol = str(payload["symbol"])
    tf_pair = str(payload["tf_pair"])
    htf_candles = load_candles_cache(Path(payload["htf_cache_path"])) or []
    ltf_candles = load_candles_cache(Path(payload["ltf_cache_path"])) or []
    trades = evaluate_symbol_luxalgo_all_16_combos(
        symbol=symbol,
        tf_pair=tf_pair,
        htf_candles=htf_candles,
        ltf_candles=ltf_candles,
        smc_cfg=payload["smc_cfg"],
        fees_cfg=payload["fees_cfg"],
    )
    return symbol, tf_pair, time.monotonic() - t0, trades


async def _main_async(args: argparse.Namespace) -> dict[str, Any]:
    load_env()
    params = load_strategy_params()
    smc_cfg = dict(params.get("smc_ob") or {})
    if args.abnormal_atr is not None:
        smc_cfg["abnormal_candle_atr_mult"] = float(args.abnormal_atr)
    smc_cfg["luxalgo_swing_length"] = int(args.swing_len)
    smc_cfg["luxalgo_internal_length"] = int(args.internal_len)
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
                    evaluate_symbol_luxalgo_all_16_combos(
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
            f"[SMC-LUXALGO-V2] Menjalankan 16 Kombinasi (LuxAlgo Swing={args.swing_len}/Int={args.internal_len}) "
            f"| TF={tf_pairs} | {len(symbols)} simbol ({args.years}y) | workers={workers} | cache={'ON' if use_cache else 'OFF'}",
            flush=True,
        )

        needed_tfs = sorted({tf for tp in tf_pairs for tf in TF_PAIRS[tp]})
        t_fetch = time.monotonic()
        for idx, sym in enumerate(symbols, start=1):
            ts_s = time.monotonic()
            tags: list[str] = []
            for tf in needed_tfs:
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
        print(f"[SMC-LUXALGO-V2] Fetch selesai dalam {time.monotonic() - t_fetch:.1f}s. Evaluasi 16 kombinasi...", flush=True)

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
                sym, tp, sec, trs = _worker_eval_luxalgo(p)
                all_trades.extend(trs)
                _log_job(sym, tp, sec, len(trs))
        else:
            try:
                with ProcessPoolExecutor(max_workers=workers) as pool:
                    futs = [pool.submit(_worker_eval_luxalgo, p) for p in payloads]
                    for fut in as_completed(futs):
                        sym, tp, sec, trs = fut.result()
                        all_trades.extend(trs)
                        _log_job(sym, tp, sec, len(trs))
            except BrokenProcessPool:
                print("[SMC-LUXALGO-V2] Worker pool terputus — fallback ke mode sequential...", flush=True)
                all_trades.clear()
                done = 0
                for p in payloads:
                    sym, tp, sec, trs = _worker_eval_luxalgo(p)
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
    report_txt = format_matrix_report(summary_rows, by_tf_rows=by_tf_rows, meta=meta).replace(
        "SMC OB + ENGULFING (TRACK A) / CHOCH+OB (TRACK B) — 16-COMBINATION BACKTEST MATRIX",
        f"SMC LUXALGO V2 (Swing={args.swing_len}/Int={args.internal_len}) — 16-COMBINATION BACKTEST MATRIX",
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(out_dir / "smc_luxalgo_matrix_summary.csv", summary_rows)
    _write_csv(out_dir / "smc_luxalgo_matrix_by_tf.csv", by_tf_rows)
    _write_csv(
        out_dir / "smc_luxalgo_matrix_trades.csv",
        [asdict(t) for t in all_trades],
        fieldnames=list(SmcTradeResult.__dataclass_fields__.keys()),
    )
    (out_dir / "smc_luxalgo_matrix_report.txt").write_text(report_txt + "\n", encoding="utf-8")

    print("\n" + report_txt, flush=True)
    print(f"\n[SMC-LUXALGO-V2] Rekap V2 tersimpan (tanpa menimpa V1) di: {out_dir}", flush=True)
    return {"summary": summary_rows, "by_tf": by_tf_rows, "trades": all_trades, "out_dir": str(out_dir)}


def main() -> None:
    p = argparse.ArgumentParser(description="SMC OB V2 (LuxAlgo) — 16-Combination A/B Test Matrix Runner")
    p.add_argument("--tf-pairs", default="D1_H1,H4_M15,H1_M5", help="Comma-separated TF pairs (D1_H1,H4_M15,H1_M5)")
    p.add_argument("--symbols", default="", help="Optional comma-separated crypto symbols (overrides --top-n)")
    p.add_argument("--top-n", type=int, default=15, help="Top liquid crypto pairs to test")
    p.add_argument("--years", type=float, default=1.5, help="Historical window in years")
    p.add_argument("--workers", type=int, default=3, help="Worker processes (0 = auto)")
    p.add_argument("--risk-pct", type=float, default=1.0, help="Risk per trade (%) for Net PnL%% & MaxDD%%")
    p.add_argument("--abnormal-atr", type=float, default=2.0, help="Track A abnormal candle ATR multiplier")
    p.add_argument("--swing-len", type=int, default=50, help="LuxAlgo swingsLengthInput (default 50)")
    p.add_argument("--internal-len", type=int, default=5, help="LuxAlgo internal structure size (default 5)")
    p.add_argument("--cache-dir", default="", help="Optional OHLCV local cache directory")
    p.add_argument("--no-cache", action="store_true", help="Disable local OHLCV cache")
    p.add_argument("--out-dir", default="", help="Output directory (files prefixed smc_luxalgo_matrix_*)")
    p.add_argument("--synthetic", action="store_true", help="Offline synthetic smoke test mode")
    args = p.parse_args()
    asyncio.run(_main_async(args))


if __name__ == "__main__":
    main()
