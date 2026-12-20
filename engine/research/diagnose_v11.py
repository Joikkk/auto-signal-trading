"""Quick single-pass funnel diagnostic for v1.1 pipeline (shows exact drop-off per layer)."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter

import numpy as np

from engine.backtest.cli import _load_candles, tf_duration_ms
from engine.config_loader import load_env, load_strategy_params
from engine.indicators.fibonacci import compute_fib_retracement
from engine.indicators.mtf_analyzer import get_tf_trend_status
from engine.indicators.order_blocks import detect_order_block, find_fresh_opposing_obs
from engine.indicators.regime import evaluate_regime_series
from engine.indicators.resample import resample_weekly
from engine.indicators.sr_detector import build_sr_zones
from engine.indicators.structure import (
    bias_gate_passes,
    detect_bos_choch,
    detect_impulse,
    get_pivot_window,
    get_role_pivots,
)
from engine.indicators.ta_core import add_core_indicators, candles_to_df
from engine.indicators.zones import build_confluence_zones
from engine.providers.base import Candle
from engine.strategies.targets import build_trade_plan_v11
from engine.strategies.triggers import detect_breakout_setup, evaluate_trigger_t1_t3
from engine.strategies.vetoes import evaluate_vetoes


async def _run(args: argparse.Namespace) -> None:
    load_env()
    params = load_strategy_params()
    market = args.market
    strategy = args.strategy
    syms = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    strat_cfg = params["strategies"][strategy]
    tf_cfg = strat_cfg["crypto_tf"] if market == "crypto" else strat_cfg["idx_tf"]
    exec_tf = str(tf_cfg["exec"])
    confirm_tf = str(tf_cfg.get("confirm") or exec_tf)
    bias_tf_raw = str(tf_cfg.get("bias") or confirm_tf)
    bias_tf = "1d" if bias_tf_raw == "1d_ema50_200" else bias_tf_raw
    regime_tf = "1d" if market == "idx" or strategy == "swing" else "4h"
    regime_sym = "BTCUSDT" if market == "crypto" else "^JKSE"

    reg_c = await _load_candles(market, regime_sym, regime_tf, limit=args.limit)
    reg_df = add_core_indicators(candles_to_df(reg_c)) if reg_c else None
    reg_close = (reg_df["ts_ms"].to_numpy() + tf_duration_ms(regime_tf)) if reg_df is not None else None
    reg_cache: dict[int, str] = {}

    counts: Counter[str] = Counter()
    rejects: Counter[str] = Counter()
    exec_dur = tf_duration_ms(exec_tf)
    conf_dur = tf_duration_ms(confirm_tf)
    bias_dur = tf_duration_ms(bias_tf)

    n_bias = get_pivot_window("bias", params)
    n_setup = get_pivot_window("setup", params)
    ind_cfg = params["indicators"]
    struct_cfg = params.get("structure", {})
    ob_cfg = params.get("ob", {})
    fib_cfg = params.get("fib", {})
    zone_cfg = params.get("zone", {})
    use_long_proxy = bias_tf_raw == "1d_ema50_200"
    directions = ["LONG"] if market == "idx" else ["LONG", "SHORT"]

    for sym in syms:
        if market == "crypto":
            ec = await _load_candles("crypto", sym, exec_tf, limit=args.limit)
            cc = await _load_candles("crypto", sym, confirm_tf, limit=args.limit)
            bc = await _load_candles("crypto", sym, bias_tf, limit=args.limit)
        else:
            ec = await _load_candles("idx", sym, "1d", limit=args.limit)
            df_w = resample_weekly(candles_to_df(ec)) if ec else None
            cc = (
                [Candle(int(r["ts_ms"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), float(r["volume"])) for _, r in df_w.iterrows()]
                if df_w is not None and len(df_w) >= 25
                else ec
            )
            bc = ec

        if len(ec) < 60:
            print(f"[WARN] {sym}: hanya {len(ec)} candle exec")
            continue

        edf_all = add_core_indicators(candles_to_df(ec))
        cdf_all = add_core_indicators(candles_to_df(cc)) if cc else edf_all
        bdf_all = add_core_indicators(candles_to_df(bc)) if bc else cdf_all
        c_close = cdf_all["ts_ms"].to_numpy() + conf_dur
        b_close = bdf_all["ts_ms"].to_numpy() + bias_dur

        step = max(1, args.step)
        for i in range(45, len(ec) - 2, step):
            t_close = ec[i].ts_ms + exec_dur
            edf = edf_all.iloc[max(0, i - 299) : i + 1]
            ce = int(np.searchsorted(c_close, t_close, side="right"))
            be = int(np.searchsorted(b_close, t_close, side="right"))
            sdf = cdf_all.iloc[max(0, ce - 300) : ce] if ce > 0 else edf
            bdf = bdf_all.iloc[max(0, be - 300) : be] if be > 0 else sdf
            if len(edf) < 35 or len(sdf) < 25:
                continue

            atr_exec = float(edf["atr_14"].iloc[-1])
            atr_setup = float(sdf["atr_14"].iloc[-1])
            if np.isnan(atr_exec) or atr_exec <= 0 or np.isnan(atr_setup) or atr_setup <= 0:
                continue

            reg_status = "NEUTRAL"
            if reg_df is not None and reg_close is not None:
                re_idx = int(np.searchsorted(reg_close, t_close, side="right"))
                if re_idx in reg_cache:
                    reg_status = reg_cache[re_idx]
                elif re_idx > 0:
                    reg_status = evaluate_regime_series(reg_df.iloc[max(0, re_idx - 100) : re_idx], params).status
                    reg_cache[re_idx] = reg_status

            bias_trend = get_tf_trend_status(bdf, long_term=use_long_proxy)
            setup_sr = build_sr_zones(sdf.tail(300), n_setup, float(ind_cfg.get("sr_merge_atr_mult", 0.5)), int(ind_cfg.get("major_sr_min_touches", 3)), is_higher_tf=True, max_zone_width_atr=float(ind_cfg.get("sr_max_zone_width_atr", 1.0)))
            bias_sr = build_sr_zones(bdf.tail(300), n_bias, float(ind_cfg.get("sr_merge_atr_mult", 0.5)), int(ind_cfg.get("major_sr_min_touches", 3)), is_higher_tf=True, max_zone_width_atr=float(ind_cfg.get("sr_max_zone_width_atr", 1.0)))
            all_htf_sr = setup_sr + bias_sr
            major_zones = [z for z in all_htf_sr if z.is_major]
            setup_pivots = get_role_pivots(sdf.tail(300), "setup", params)
            bias_pivots = get_role_pivots(bdf.tail(300), "bias", params)

            for direction in directions:
                counts["0_eval_bar_dir"] += 1
                if not bias_gate_passes(direction, bias_trend):
                    continue
                counts["1_bias_ok"] += 1

                if strategy == "breakout":
                    bo = detect_breakout_setup(sdf, direction=direction, setup_sr_zones=setup_sr, params=params)
                    if bo is None:
                        continue
                    counts["2_bos_or_breakout_ok"] += 1
                    counts["3_impulse_ok"] += 1
                    counts["4_ob_ok"] += 1
                    counts["5_fib_ok"] += 1
                    counts["6_confluence_ok"] += 1
                    zl, zh = bo.zone_low, bo.zone_high
                    fib_obj, cz = None, None
                    anchor = bo.zone_low if direction == "LONG" else bo.zone_high
                else:
                    ev = detect_bos_choch(sdf, direction=direction, window_n=n_setup, max_event_age_bars=int(struct_cfg.get("max_event_age_bars", 30)), allow_choch=bool(struct_cfg.get("allow_choch", True)))
                    if ev is None:
                        continue
                    counts["2_bos_or_breakout_ok"] += 1

                    imp = detect_impulse(sdf, ev, window_n=n_setup, impulse_min_atr=float(struct_cfg.get("impulse_min_atr", 2.0)), impulse_min_vol_ratio=float(struct_cfg.get("impulse_min_vol_ratio", 1.5)))
                    if not imp.valid:
                        rejects[f"impulse:{imp.reject_reason}"] += 1
                        continue
                    counts["3_impulse_ok"] += 1

                    ob = detect_order_block(sdf, imp, lookback_bars=int(ob_cfg.get("lookback_bars", 5)), zone_mode=str(ob_cfg.get("zone_mode", "full")), require_fresh=bool(ob_cfg.get("require_fresh", True)))
                    if ob is not None:
                        counts["4_ob_ok"] += 1

                    fib_obj = compute_fib_retracement(sdf, imp, golden_low_ratio=float(fib_cfg.get("golden_low", 0.5)), golden_high_ratio=float(fib_cfg.get("golden_high", 0.618)), invalidation_ratio=float(fib_cfg.get("invalidation", 0.786)), require_confirmed_extreme=bool(fib_cfg.get("require_confirmed_extreme", True)))
                    if fib_obj is not None and not fib_obj.invalidated:
                        counts["5_fib_ok"] += 1
                    elif fib_obj is not None and fib_obj.invalidated:
                        rejects["fib:invalidated"] += 1
                        continue
                    else:
                        rejects["fib:extreme_unconfirmed"] += 1

                    cz_list = build_confluence_zones(direction=direction, atr_setup=atr_setup, impulse_extreme=imp.extreme_price, order_block=ob, fib=fib_obj, setup_sr_zones=setup_sr, overlap_tol_atr=float(zone_cfg.get("overlap_tol_atr", 0.1)), min_confluence=int(zone_cfg.get("min_confluence", 2)), max_width_atr=float(zone_cfg.get("max_width_atr", 1.0)))
                    if not cz_list:
                        continue
                    counts["6_confluence_ok"] += 1
                    cz = cz_list[0]
                    zl, zh = cz.low, cz.high
                    anchor = None

                if strategy == "breakout":
                    trig = evaluate_trigger_t1_t3(edf, direction=direction, zone_low=zl, zone_high=zh, params=params, fib=None, require_retrace_depth=False)
                else:
                    trig = None
                    first_reject = None
                    for cand_cz in cz_list:
                        cand_trig = evaluate_trigger_t1_t3(edf, direction=direction, zone_low=cand_cz.low, zone_high=cand_cz.high, params=params, fib=fib_obj, require_retrace_depth=(fib_obj is not None))
                        if cand_trig.passed:
                            cz = cand_cz
                            zl, zh = cand_cz.low, cand_cz.high
                            trig = cand_trig
                            break
                        if first_reject is None:
                            first_reject = cand_trig
                    if trig is None:
                        trig = first_reject
                if not trig or not trig.passed:
                    rejects[f"trig:{trig.reject_reason if trig else 'none'}"] += 1
                    continue
                counts["7_trigger_ok"] += 1

                opp_obs = find_fresh_opposing_obs(sdf, direction=direction, zone_mode=str(ob_cfg.get("zone_mode", "full")))
                plan, meta = build_trade_plan_v11(
                    market=market, direction=direction, close_trigger=float(edf["close"].iloc[-1]), atr_exec=atr_exec,
                    zone_low=zl, zone_high=zh, params=params, strategy_type=strategy,
                    ob_low=cz.ob_low if cz else None, ob_high=cz.ob_high if cz else None,
                    fib_invalidation=cz.fib_invalidation if cz else None, breakout_sl_anchor=anchor,
                    opposing_sr_zones=all_htf_sr, opposing_obs=opp_obs, opposing_pivots=setup_pivots + bias_pivots, major_zones=major_zones,
                )
                if plan is None:
                    rkey = str(meta.get("reject_reason") or "none").split("(")[0]
                    rejects[f"plan:{rkey}"] += 1
                    continue
                counts["8_plan_ok"] += 1

                vetoes = evaluate_vetoes(
                    market=market, symbol=sym, strategy_type=strategy, direction=direction,
                    exec_df=edf, setup_df=sdf, params=params,
                    btc_regime=reg_status if market == "crypto" else None,
                    ihsg_regime=reg_status if market == "idx" else None,
                )
                hit = [v.code for v in vetoes if v.triggered]
                if hit:
                    for code in hit:
                        rejects[f"veto:{code}"] += 1
                    continue
                counts["9_veto_ok"] += 1

    print(f"\n=== Funnel Diagnostic v1.1: {market.upper()} | {strategy} | syms={','.join(syms)} (step={args.step}) ===")
    for k in [
        "0_eval_bar_dir", "1_bias_ok", "2_bos_or_breakout_ok", "3_impulse_ok",
        "4_ob_ok", "5_fib_ok", "6_confluence_ok", "7_trigger_ok", "8_plan_ok", "9_veto_ok",
    ]:
        print(f"  {k:<22}: {counts[k]}")
    print("\nTop reject reasons:")
    for reason, cnt in rejects.most_common(12):
        print(f"  {reason:<34}: {cnt}")


def main() -> None:
    p = argparse.ArgumentParser(description="Diagnose v1.1 funnel drop-off per layer")
    p.add_argument("--market", choices=["crypto", "idx"], default="crypto")
    p.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT")
    p.add_argument("--strategy", choices=["intraday", "breakout", "swing"], default="intraday")
    p.add_argument("--limit", type=int, default=1000)
    p.add_argument("--step", type=int, default=1)
    args = p.parse_args()
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
