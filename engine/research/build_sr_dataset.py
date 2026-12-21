"""
S/R Reaction research datasets — one CSV per package (see `sr_reaction.packages` in strategy_params.yaml).

Usage (Local Runner / Docker):
  python -m engine.research.build_sr_dataset --package all --workers 3
  python -m engine.research.build_sr_dataset --package intraday_5m,intraday_15m --workers 3
  python -m engine.research.sr_report

Every setup is simulated with fees for each entry mode (market at the reaction close, limit at the
zone's near edge) and, as an extra column, with the stop moved to break-even at +1R.
Finished symbols are saved per package, so an interrupted run resumes (unless --no-resume).
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from engine.backtest.cli import TF_MINUTES, tf_duration_ms
from engine.config_loader import load_env, load_strategy_params
from engine.evaluation.simulator import compute_round_trip_fees_r, simulate_signal_outcome
from engine.indicators.ta_core import add_core_indicators, candles_to_df
from engine.providers.base import Candle
from engine.providers.binance_futures_provider import BinanceFuturesProvider
from engine.research.build_dataset import (
    DEFAULT_CACHE_DIR,
    DEFAULT_DATASET_DIR,
    _fetch_or_download_candles,
    _resolve_workers,
    load_candles_cache,
    ohlcv_cache_path,
)
from engine.indicators.mtf_analyzer import get_tf_trend_status
from engine.research.trend_follow import donchian_signals, simulate_trailing
from engine.strategies.tv_trial import BULLISH, scan_tv_setups, supertrend_dir
from engine.strategies.sr_reaction import (
    ema_alignment,
    plan_targets,
    scan_setups,
    stop_with_floor,
    struct_alignment,
    structure_state,
)

SR_COLUMNS = [
    "market", "symbol", "package", "mode", "sr_version", "direction", "signal_ts_ms", "signal_iso",
    "entry_mode", "zone_source", "zone_sources", "confluence", "zone_touches", "zone_fresh",
    "zone_age_loc_bars", "zone_width_atr", "htf_zone", "trend", "alignment", "pattern",
    "bars_since_touch", "entry", "stop", "tp1", "tp2", "tp3", "risk_pct", "sl_loc_atr", "room_r",
    "fees_r", "outcome", "filled", "label_tp1_first", "realized_r", "mfe_r", "mae_r", "bars_held",
    "outcome_be1r", "realized_r_be1r",
    "struct_trend", "struct_alignment", "outcome_trail", "realized_r_trail", "mfe_trail_r",
    # tv_trial (SMC order block packages); empty for other packages
    "ob_kind", "ob_tag", "ob_wicked", "supertrend_align", "internal_align",
]

SCALP_EXCLUDE_BASES = {"BTC", "ETH"}


def package_cfg(params: dict[str, Any], name: str) -> dict[str, Any]:
    pk = params["sr_reaction"]["packages"].get(name)
    if pk is None:
        raise SystemExit(f"Paket '{name}' tidak ada. Pilihan: {', '.join(params['sr_reaction']['packages'])}")
    return pk


def _bars(minutes: int | None, tf: str) -> int | None:
    if minutes is None:
        return None
    return max(1, int(minutes) // TF_MINUTES[tf])


def build_rows_for_symbol(
    *,
    symbol: str,
    package: str,
    timing: list[Candle],
    location: list[Candle],
    bias: list[Candle],
    params: dict[str, Any],
    funnel: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Scans one symbol for one package and simulates every setup (all entry modes)."""
    sr = params["sr_reaction"]
    cfg = dict(sr["common"])
    pk = package_cfg(params, package)
    # Fee-driven minimum stop: round-trip cost / max_fees_r  (0.14% / 0.2 = 0.7% of price)
    fees_cfg = params.get("fees") or {}
    rt_pct = 2.0 * (float(fees_cfg.get("crypto_perp_taker_pct", 0.05)) + float(fees_cfg.get("crypto_slippage_pct", 0.02)))
    max_fees_r = cfg.get("max_fees_r")
    cfg["min_risk_pct"] = rt_pct / float(max_fees_r) if max_fees_r else 0.0
    if len(timing) < 200 or len(location) < 80 or len(bias) < 60:
        return []
    tdf = add_core_indicators(candles_to_df(timing)).copy()
    ldf = add_core_indicators(candles_to_df(location)).copy()
    bdf = add_core_indicators(candles_to_df(bias)).copy()
    t_tf, l_tf, b_tf = pk["timing"], pk["location"], pk["bias"]
    hold_bars = _bars(pk.get("max_hold_minutes"), t_tf)
    cooldown = max(1, _bars(int(pk.get("cooldown_minutes", 60)), t_tf) or 1)
    after_tp1 = str(params.get("management", {}).get("after_tp1", "breakeven"))
    missed_market = float(params["general"]["missed_progress_ratio"])
    be_r = cfg.get("be_trigger_r")
    rows: list[dict[str, Any]] = []
    t_dur = tf_duration_ms(t_tf)

    for st in scan_setups(
        timing_df=tdf,
        timing_tf_ms=t_dur,
        loc_df=ldf,
        loc_tf_ms=tf_duration_ms(l_tf),
        bias_df=bdf,
        bias_tf_ms=tf_duration_ms(b_tf),
        mode=str(pk["mode"]),
        cfg=cfg,
        cooldown_bars=cooldown,
        funnel=funnel,
    ):
        z = st.zone.zone
        for mode in cfg["entry_modes"]:
            stop = st.stop
            if mode == "market":
                entry, ttl, missed = st.entry, int(cfg["market_ttl_bars"]), missed_market
            else:  # limit at the zone's near edge (never worse than the reaction close)
                edge = z.high if st.direction == "LONG" else z.low
                entry = min(st.entry, edge) if st.direction == "LONG" else max(st.entry, edge)
                ttl, missed = int(cfg["limit_ttl_bars"]), 1.0
                stop = stop_with_floor(entry, stop, st.direction, st.loc_atr, cfg)
            risk = abs(entry - stop)
            if risk <= 0:
                continue
            tp1, tp2, tp3 = plan_targets(entry, stop, st.direction, st.room_r, cfg)
            end = None if hold_bars is None else st.t_idx + 1 + ttl + hold_bars
            future = timing[st.t_idx + 1 : end]
            if not future:
                continue
            kw = dict(
                market="crypto", direction=st.direction, entry_min=entry, entry_max=entry, stop_loss=stop,
                tp1=tp1, tp2=tp2, tp3=tp3, future_candles=future, ttl_bars=ttl, max_hold_bars=hold_bars,
                missed_ratio=missed, fees_cfg=fees_cfg, apply_fees=True, after_tp1=after_tp1,
            )
            out = simulate_signal_outcome(**kw)
            out_be = simulate_signal_outcome(**kw, be_trigger_r=float(be_r)) if be_r is not None else out
            tr = simulate_trailing(
                direction=st.direction, entry=entry, stop=stop, future=future, ttl_bars=ttl, max_hold_bars=hold_bars,
                atr=st.loc_atr, trail_atr_mult=float(cfg.get("trail_atr_mult", 2.5)),
                activate_r=float(cfg.get("trail_activate_r", 1.0)), fees_cfg=fees_cfg,
            )
            filled = 0 if out.outcome == "NO_FILL" else 1
            bars_held = 0
            if out.exit_ts_ms is not None and out.filled_ts_ms is not None:
                bars_held = max(1, int(round((out.exit_ts_ms - out.filled_ts_ms) / t_dur)))
            ts = int(timing[st.t_idx].ts_ms) + t_dur
            rows.append(
                {
                    **{k: None for k in SR_COLUMNS},
                    "market": "crypto",
                    "symbol": symbol,
                    "package": package,
                    "mode": pk["mode"],
                    "sr_version": params["sr_reaction"].get("version", "sr-0.1"),
                    "direction": st.direction,
                    "signal_ts_ms": ts,
                    "signal_iso": datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).isoformat(),
                    "entry_mode": mode,
                    "zone_source": z.source,
                    "zone_sources": "+".join(st.zone.sources),
                    "confluence": len(st.zone.sources),
                    "zone_touches": st.zone.sr_touches,
                    "zone_fresh": int(z.fresh),
                    "zone_age_loc_bars": int(st.extra.get("L", z.created_idx)) - int(z.created_idx),
                    "zone_width_atr": round((z.high - z.low) / st.loc_atr, 3),
                    "htf_zone": int(st.htf_zone),
                    "trend": st.trend,
                    "alignment": st.alignment,
                    "pattern": st.pattern,
                    "bars_since_touch": st.bars_since_touch,
                    "entry": round(entry, 10),
                    "stop": round(stop, 10),
                    "tp1": round(tp1, 10),
                    "tp2": round(tp2, 10),
                    "tp3": round(tp3, 10),
                    "risk_pct": round(risk / entry * 100.0, 4),
                    "sl_loc_atr": round(risk / st.loc_atr, 3),
                    "room_r": st.room_r,
                    "fees_r": compute_round_trip_fees_r(market="crypto", fill_price=entry, r_unit=risk, fees_cfg=fees_cfg),
                    "outcome": out.outcome,
                    "filled": filled,
                    "label_tp1_first": int(filled == 1 and (out.tp1_hit or out.outcome in {"TP1_BE", "TP2_BE", "TP3"})),
                    "realized_r": out.realized_r if filled else 0.0,
                    "mfe_r": out.highest_r_reached,
                    "mae_r": out.lowest_r_reached,
                    "bars_held": bars_held,
                    "outcome_be1r": out_be.outcome,
                    "realized_r_be1r": out_be.realized_r if filled else 0.0,
                    "struct_trend": st.struct_trend,
                    "struct_alignment": st.struct_alignment,
                    "outcome_trail": tr.outcome,
                    "realized_r_trail": round(tr.realized_r, 4),
                    "mfe_trail_r": tr.mfe_r,
                }
            )
    return rows


def build_trend_rows(
    *,
    symbol: str,
    package: str,
    timing: list[Candle],
    bias: list[Candle],
    params: dict[str, Any],
) -> list[dict[str, Any]]:
    """Donchian breakout + trailing stop, one open trade per symbol (comparison package)."""
    pk = package_cfg(params, package)
    cfg = params["sr_reaction"]["common"]
    if len(timing) < 120 or len(bias) < 60:
        return []
    tdf = add_core_indicators(candles_to_df(timing)).copy()
    bdf = add_core_indicators(candles_to_df(bias)).copy()
    t_tf, b_tf = pk["timing"], pk["bias"]
    t_dur, b_dur = tf_duration_ms(t_tf), tf_duration_ms(b_tf)
    b_close = bdf["ts_ms"].to_numpy(dtype=np.int64) + b_dur
    atr = tdf["atr_14"].to_numpy(dtype=float)
    hold_bars = _bars(pk.get("max_hold_minutes"), t_tf)
    fees_cfg = params.get("fees")
    st_n = int(cfg.get("struct_pivot_n", 3))
    rows: list[dict[str, Any]] = []
    next_free = 0
    for i, d in donchian_signals(tdf, int(pk["lookback"])):
        if i < next_free or i + 1 >= len(timing) or not np.isfinite(atr[i]) or atr[i] <= 0:
            continue
        t_close = int(timing[i].ts_ms) + t_dur
        B = int(np.searchsorted(b_close, t_close, side="right"))
        if B < 55:
            continue
        bwin = bdf.iloc[max(0, B - 300) : B]
        trend = get_tf_trend_status(bwin)
        st_state = structure_state(
            bwin["high"].to_numpy(dtype=float), bwin["low"].to_numpy(dtype=float),
            bwin["close"].to_numpy(dtype=float), bwin["ts_ms"].to_numpy(dtype=np.int64), st_n,
        )
        entry = float(timing[i].close)
        stop = entry - float(pk["stop_atr_mult"]) * atr[i] if d == "LONG" else entry + float(pk["stop_atr_mult"]) * atr[i]
        future = timing[i + 1 :]
        tr = simulate_trailing(
            direction=d, entry=entry, stop=stop, future=future, ttl_bars=1, max_hold_bars=hold_bars, atr=float(atr[i]),
            trail_atr_mult=float(pk["trail_atr_mult"]), activate_r=float(pk.get("trail_activate_r", 0.0)),
            fees_cfg=fees_cfg, market_fill=True,
        )
        if tr.outcome == "NO_FILL":
            continue
        next_free = i + 1 + (tr.exit_idx if tr.exit_idx is not None else len(future)) + 1
        risk = abs(entry - stop)
        ts = t_close
        row = {k: None for k in SR_COLUMNS}
        row.update(
            {
                "market": "crypto", "symbol": symbol, "package": package, "mode": "trend",
                "sr_version": params["sr_reaction"].get("version"), "direction": d, "signal_ts_ms": ts,
                "signal_iso": datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).isoformat(),
                "entry_mode": "market", "zone_source": "donchian", "zone_sources": "donchian", "confluence": 1,
                "zone_touches": 0, "zone_fresh": 1, "zone_age_loc_bars": 0, "zone_width_atr": 0.0, "htf_zone": 0,
                "trend": trend, "alignment": ema_alignment(d, trend), "pattern": "channel_break", "bars_since_touch": 0,
                "entry": round(entry, 10), "stop": round(stop, 10), "tp1": None, "tp2": None, "tp3": None,
                "risk_pct": round(risk / entry * 100.0, 4), "sl_loc_atr": float(pk["stop_atr_mult"]), "room_r": 99.0,
                "fees_r": compute_round_trip_fees_r(market="crypto", fill_price=entry, r_unit=risk, fees_cfg=fees_cfg),
                "outcome": tr.outcome, "filled": 1, "label_tp1_first": int(tr.mfe_r >= 1.5),
                "realized_r": round(tr.realized_r, 4), "mfe_r": tr.mfe_r, "mae_r": None,
                "bars_held": (tr.exit_idx - tr.fill_idx + 1) if tr.exit_idx is not None and tr.fill_idx is not None else None,
                "outcome_be1r": tr.outcome, "realized_r_be1r": round(tr.realized_r, 4),
                "struct_trend": st_state, "struct_alignment": struct_alignment(d, st_state),
                "outcome_trail": tr.outcome, "realized_r_trail": round(tr.realized_r, 4), "mfe_trail_r": tr.mfe_r,
            }
        )
        rows.append(row)
        if tr.outcome == "OPEN":
            break
    return rows


def _align(direction: str, d: int) -> str:
    if d == 0:
        return "neutral"
    return "with" if (d > 0) == (direction == "LONG") else "counter"


def build_tv_rows(
    *,
    symbol: str,
    package: str,
    timing: list[Candle],
    location: list[Candle],
    bias: list[Candle],
    params: dict[str, Any],
    funnel: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """tv_trial: HTF (location TF) SMC order blocks -> LTF (timing TF) BOS/CHoCH confirmation."""
    tv = params["tv_trial"]
    cfg = dict(tv["common"])
    pk = package_cfg(params, package)
    fees_cfg = params.get("fees") or {}
    rt_pct = 2.0 * (float(fees_cfg.get("crypto_perp_taker_pct", 0.05)) + float(fees_cfg.get("crypto_slippage_pct", 0.02)))
    if cfg.get("max_fees_r"):
        cfg["min_risk_pct"] = rt_pct / float(cfg["max_fees_r"])
    if len(timing) < 300 or len(location) < 120 or len(bias) < 60:
        return []
    tdf = add_core_indicators(candles_to_df(timing)).copy()
    ldf = candles_to_df(location)
    bdf = add_core_indicators(candles_to_df(bias)).copy()
    t_tf, l_tf, b_tf = pk["timing"], pk["location"], pk["bias"]
    t_dur, l_dur, b_dur = tf_duration_ms(t_tf), tf_duration_ms(l_tf), tf_duration_ms(b_tf)
    hold_bars = _bars(pk.get("max_hold_minutes"), t_tf)
    cooldown = max(1, _bars(int(pk.get("cooldown_minutes", 60)), t_tf) or 1)
    after_tp1 = str(params.get("management", {}).get("after_tp1", "breakeven"))
    missed_market = float(params["general"]["missed_progress_ratio"])
    be_r = cfg.get("be_trigger_r")
    st_dir = supertrend_dir(
        ldf["high"].to_numpy(dtype=float), ldf["low"].to_numpy(dtype=float), ldf["close"].to_numpy(dtype=float),
        int(cfg.get("supertrend_period", 15)), float(cfg.get("supertrend_mult", 5.0)),
    )
    b_close = bdf["ts_ms"].to_numpy(dtype=np.int64) + b_dur
    rows: list[dict[str, Any]] = []
    for st in scan_tv_setups(ltf=tdf, ltf_tf_ms=t_dur, htf=ldf, htf_tf_ms=l_dur, cfg=cfg,
                             cooldown_bars=cooldown, funnel=funnel):
        t_close = int(timing[st.t_idx].ts_ms) + t_dur
        B = int(np.searchsorted(b_close, t_close, side="right"))
        trend = get_tf_trend_status(bdf.iloc[max(0, B - 300): B]) if B >= 55 else "NEUTRAL"
        ob = st.ob
        for mode in cfg["entry_modes"]:
            stop = st.stop
            if mode == "market":
                entry, ttl, missed = st.entry, int(cfg["market_ttl_bars"]), missed_market
            else:  # limit: retest halfway between the confirmation close and the sweep stop
                entry = st.entry - 0.5 * (st.entry - st.stop)
                ttl, missed = int(cfg["limit_ttl_bars"]), 1.0
                floor = max(float(cfg.get("min_sl_ltf_atr", 1.0)) * st.ltf_atr, entry * float(cfg.get("min_risk_pct", 0.0)) / 100.0)
                stop = min(stop, entry - floor) if st.direction == "LONG" else max(stop, entry + floor)
            risk = abs(entry - stop)
            if risk <= 0:
                continue
            tp1, tp2, tp3 = plan_targets(entry, stop, st.direction, st.room_r, cfg)
            end = None if hold_bars is None else st.t_idx + 1 + ttl + hold_bars
            future = timing[st.t_idx + 1: end]
            if not future:
                continue
            kw = dict(
                market="crypto", direction=st.direction, entry_min=entry, entry_max=entry, stop_loss=stop,
                tp1=tp1, tp2=tp2, tp3=tp3, future_candles=future, ttl_bars=ttl, max_hold_bars=hold_bars,
                missed_ratio=missed, fees_cfg=fees_cfg, apply_fees=True, after_tp1=after_tp1,
            )
            out = simulate_signal_outcome(**kw)
            out_be = simulate_signal_outcome(**kw, be_trigger_r=float(be_r)) if be_r is not None else out
            tr = simulate_trailing(
                direction=st.direction, entry=entry, stop=stop, future=future, ttl_bars=ttl, max_hold_bars=hold_bars,
                atr=st.htf_atr, trail_atr_mult=float(cfg.get("trail_atr_mult", 1.5)),
                activate_r=float(cfg.get("trail_activate_r", 1.0)), fees_cfg=fees_cfg,
            )
            filled = 0 if out.outcome == "NO_FILL" else 1
            bars_held = 0
            if out.exit_ts_ms is not None and out.filled_ts_ms is not None:
                bars_held = max(1, int(round((out.exit_ts_ms - out.filled_ts_ms) / t_dur)))
            row = {k: None for k in SR_COLUMNS}
            row.update({
                "market": "crypto", "symbol": symbol, "package": package, "mode": "tv_smc",
                "sr_version": tv.get("version", "tv-0.1"), "direction": st.direction, "signal_ts_ms": t_close,
                "signal_iso": datetime.fromtimestamp(t_close / 1000.0, tz=timezone.utc).isoformat(),
                "entry_mode": mode, "zone_source": f"smc_{ob.kind}_ob", "zone_sources": f"smc_{ob.kind}_ob",
                "confluence": 1, "zone_touches": st.touches, "zone_fresh": int(st.touches <= 1),
                "zone_age_loc_bars": st.htf_idx - ob.created_idx,
                "zone_width_atr": round((ob.top - ob.bottom) / st.htf_atr, 3), "htf_zone": 0,
                "trend": trend, "alignment": ema_alignment(st.direction, trend),
                "pattern": f"ltf_{st.confirm_tag.lower()}", "bars_since_touch": st.t_idx - st.touch_idx,
                "entry": round(entry, 10), "stop": round(stop, 10),
                "tp1": round(tp1, 10), "tp2": round(tp2, 10), "tp3": round(tp3, 10),
                "risk_pct": round(risk / entry * 100.0, 4), "sl_loc_atr": round(risk / st.htf_atr, 3),
                "room_r": st.room_r,
                "fees_r": compute_round_trip_fees_r(market="crypto", fill_price=entry, r_unit=risk, fees_cfg=fees_cfg),
                "outcome": out.outcome, "filled": filled,
                "label_tp1_first": int(filled == 1 and (out.tp1_hit or out.outcome in {"TP1_BE", "TP2_BE", "TP3"})),
                "realized_r": out.realized_r if filled else 0.0, "mfe_r": out.highest_r_reached,
                "mae_r": out.lowest_r_reached, "bars_held": bars_held,
                "outcome_be1r": out_be.outcome, "realized_r_be1r": out_be.realized_r if filled else 0.0,
                "struct_trend": st.extra["swing_state"],
                "struct_alignment": struct_alignment(st.direction, st.extra["swing_state"]),
                "outcome_trail": tr.outcome, "realized_r_trail": round(tr.realized_r, 4), "mfe_trail_r": tr.mfe_r,
                "ob_kind": ob.kind, "ob_tag": ob.tag, "ob_wicked": st.ob_wicked,
                "supertrend_align": _align(st.direction, int(st_dir[st.htf_idx])),
                "internal_align": _align(st.direction, st.extra["internal_bias"]),
            })
            rows.append(row)
    return rows


def _payload_candles(payload: dict[str, Any], role: str) -> list[Candle]:
    """Workers read their own coin from the disk cache (keeps memory flat: 1m data is ~0.5M candles/coin)."""
    if role in payload:
        return payload[role]
    return load_candles_cache(Path(payload["paths"][role])) or []


def _eval_worker(payload: dict[str, Any]) -> tuple[str, int, float, list[dict[str, Any]], dict[str, int]]:
    t0 = time.monotonic()
    funnel: dict[str, int] = {}
    timing = _payload_candles(payload, "timing")
    pk_mode = payload["params"]["sr_reaction"]["packages"][payload["package"]]["mode"]
    if pk_mode == "tv_smc":
        rows = build_tv_rows(symbol=payload["symbol"], package=payload["package"], timing=timing,
                             location=_payload_candles(payload, "location"), bias=_payload_candles(payload, "bias"),
                             params=payload["params"], funnel=funnel)
        return payload["symbol"], len(timing), time.monotonic() - t0, rows, funnel
    if pk_mode == "trend":
        rows = build_trend_rows(symbol=payload["symbol"], package=payload["package"], timing=timing,
                                bias=_payload_candles(payload, "bias"), params=payload["params"])
        return payload["symbol"], len(timing), time.monotonic() - t0, rows, funnel
    rows = build_rows_for_symbol(
        symbol=payload["symbol"],
        package=payload["package"],
        timing=timing,
        location=_payload_candles(payload, "location"),
        bias=_payload_candles(payload, "bias"),
        params=payload["params"],
        funnel=funnel,
    )
    return payload["symbol"], len(timing), time.monotonic() - t0, rows, funnel


# ---------------------------------------------------------------------------
# Per-symbol checkpoint (resume)
# ---------------------------------------------------------------------------

def _span(c: list[Candle]) -> list[Any]:
    return [len(c), c[0].ts_ms, c[-1].ts_ms, c[-1].close] if c else [0, 0, 0, 0.0]


def fingerprint(payload: dict[str, Any]) -> str:
    p = payload["params"]
    blob = json.dumps(
        {
            "fmt": 1,
            "symbol": payload["symbol"],
            "package": payload["package"],
            "sr": p["sr_reaction"],
            "tv": p.get("tv_trial"),
            "fees": p.get("fees"),
            "management": p.get("management"),
            "missed": p["general"]["missed_progress_ratio"],
            "spans": payload["spans"],
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=SR_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def load_part(parts: Path, symbol: str, fp: str) -> list[dict[str, Any]] | None:
    c, m = parts / f"{symbol}.csv", parts / f"{symbol}.json"
    if not (c.exists() and m.exists()):
        return None
    try:
        meta = json.loads(m.read_text(encoding="utf-8"))
        if meta.get("fingerprint") != fp:
            return None
        with c.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        return rows if len(rows) == int(meta.get("n_rows", -1)) else None
    except Exception:
        return None


def save_part(parts: Path, symbol: str, rows: list[dict[str, Any]], fp: str, funnel: dict[str, int]) -> None:
    write_rows(parts / f"{symbol}.csv", rows)
    (parts / f"{symbol}.json").write_text(json.dumps({"fingerprint": fp, "n_rows": len(rows), "funnel": funnel}), encoding="utf-8")


# ---------------------------------------------------------------------------
# Universe
# ---------------------------------------------------------------------------

async def liquid_universe(params: dict[str, Any], top_n: int, extra_exclude: set[str] | None = None) -> list[str]:
    cfg = params["stage1_filters"]["crypto"]
    prov = BinanceFuturesProvider(
        min_quote_volume_usd=float(cfg["min_quote_volume_24h_usd"]),
        exclude_bases=set(cfg["exclude_bases"]) | (extra_exclude or set()),
        max_candidates=max(top_n, 60),
    )
    cands = await prov.fetch_universe()
    return [c.symbol for c in cands[:top_n]] if extra_exclude is None else [c.symbol for c in cands]


async def select_scalp_symbols(params: dict[str, Any], n: int, cache_dir: Path, use_cache: bool) -> list[str]:
    """
    Scalping universe: liquid perps without BTC/ETH, at least ~1 year of history, and MIDDLE daily
    volatility (25th–75th percentile of the pool). Too calm -> stop is tiny in % and fees eat it;
    too wild -> stops get hunted. Ranked by 24h volume. Cached for 7 days.
    """
    rank_path = cache_dir / "scalp_universe.json"
    if use_cache and rank_path.exists():
        try:
            data = json.loads(rank_path.read_text(encoding="utf-8"))
            age = datetime.now(timezone.utc) - datetime.fromisoformat(data["computed_at"])
            if age.total_seconds() <= 7 * 86_400 and len(data["symbols"]) >= min(n, 5):
                print(f"[SR] Koin scalping (cache): {', '.join(data['symbols'][:n])}", flush=True)
                return data["symbols"][:n]
        except Exception:
            pass
    pool = (await liquid_universe(params, 40, extra_exclude=SCALP_EXCLUDE_BASES))[:40]
    stats: list[tuple[str, float]] = []
    for sym in pool:
        d1, _ = await _fetch_or_download_candles(
            market="crypto", symbol=sym, timeframe="1d", years=1.2, cache_dir=cache_dir, use_cache=use_cache
        )
        if len(d1) < 330:
            continue
        last = d1[-90:]
        stats.append((sym, float(np.median([(c.high - c.low) / c.close * 100.0 for c in last if c.close > 0]))))
    if not stats:
        return []
    vols = np.array([s[1] for s in stats])
    lo, hi = np.percentile(vols, 25), np.percentile(vols, 75)
    picked = [s for s, v in stats if lo <= v <= hi][:n]  # pool is already volume-ranked
    print("[SR] Koin scalping (volatilitas harian menengah, tanpa BTC/ETH):", flush=True)
    for s, v in stats:
        if s in picked:
            print(f"    {s:<14} rentang harian median {v:5.2f}%", flush=True)
    rank_path.parent.mkdir(parents=True, exist_ok=True)
    rank_path.write_text(json.dumps({"computed_at": datetime.now(timezone.utc).isoformat(), "symbols": picked}), encoding="utf-8")
    return picked


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

async def run_package(name: str, params: dict[str, Any], args: argparse.Namespace) -> Path:
    pk = package_cfg(params, name)
    years = float(args.years) if args.years else float(pk.get("years", 2.0))
    top_n = int(args.top_n) if args.top_n else int(pk.get("top_n", 25))
    cache_dir = Path(args.cache_dir) if args.cache_dir else DEFAULT_CACHE_DIR
    use_cache = not args.no_cache
    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_DATASET_DIR
    out_path = out_dir / f"sr_{name}.csv"
    workers = _resolve_workers(int(args.workers))
    if pk.get("max_workers"):
        workers = min(workers, int(pk["max_workers"]))

    if args.symbols:
        symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    elif name == "scalping":
        symbols = await select_scalp_symbols(params, top_n, cache_dir, use_cache)
    else:
        symbols = await liquid_universe(params, top_n)
    print(
        f"\n[SR] Paket {name}: {pk['bias']} > {pk['location']} > {pk['timing']} ({pk['mode']}) | "
        f"{len(symbols)} koin | {years:g} tahun | workers={workers}",
        flush=True,
    )

    payloads: list[dict[str, Any]] = []
    t_fetch = time.monotonic()
    for i, sym in enumerate(symbols, start=1):
        t0 = time.monotonic()
        payload: dict[str, Any] = {"symbol": sym, "package": name, "params": params, "spans": {}, "paths": {}}
        tags = []
        for role in ("timing", "location", "bias"):
            c, src = await _fetch_or_download_candles(
                market="crypto", symbol=sym, timeframe=pk[role], years=years, cache_dir=cache_dir, use_cache=use_cache
            )
            payload["spans"][role] = _span(c)
            tags.append(src)
            if use_cache:  # keep only the file path; the worker loads it (memory!)
                payload["paths"][role] = str(ohlcv_cache_path("crypto", sym, pk[role], years, cache_dir=cache_dir))
            else:
                payload[role] = c
            del c
        sp = payload["spans"]
        print(
            f"  [fetch {i}/{len(symbols)}] {sym:<12} {pk['timing']}={sp['timing'][0]:>7} "
            f"{pk['location']}={sp['location'][0]:>6} {pk['bias']}={sp['bias'][0]:>5} "
            f"[{'/'.join(tags)}] ({time.monotonic() - t0:.1f}s)",
            flush=True,
        )
        payloads.append(payload)
    print(f"[SR] Fetch selesai {time.monotonic() - t_fetch:.1f}s. Mulai evaluasi...", flush=True)

    parts = out_path.with_name(out_path.stem + "_parts")
    fps = {p["symbol"]: fingerprint(p) for p in payloads}
    all_rows: list[dict[str, Any]] = []
    funnel_total: dict[str, int] = {}
    todo = []
    for p in payloads:
        saved = None if args.no_resume else load_part(parts, p["symbol"], fps[p["symbol"]])
        if saved is None:
            todo.append(p)
        else:
            all_rows.extend(saved)
            meta = json.loads((parts / f"{p['symbol']}.json").read_text(encoding="utf-8"))
            for k, v in (meta.get("funnel") or {}).items():
                funnel_total[k] = funnel_total.get(k, 0) + int(v)
    if len(todo) < len(payloads):
        print(f"[SR] Lanjut dari simpanan: {len(payloads) - len(todo)} koin sudah selesai, sisa {len(todo)}.", flush=True)

    t_eval = time.monotonic()
    done = 0

    def on_done(sym: str, n_bars: int, sec: float, rows: list[dict[str, Any]], funnel: dict[str, int]) -> None:
        nonlocal done
        save_part(parts, sym, rows, fps[sym], funnel)
        done += 1
        all_rows.extend(rows)
        for k, v in funnel.items():
            funnel_total[k] = funnel_total.get(k, 0) + v
        eta = (time.monotonic() - t_eval) / done * (len(todo) - done)
        n_setups = len({r["signal_ts_ms"] for r in rows})
        print(f"  [eval {done}/{len(todo)}] {sym:<12} bars={n_bars:>7} setup={n_setups:>4} ({sec:.1f}s, eta~{eta:.0f}s)", flush=True)

    finished: set[str] = set()
    if workers > 1 and len(todo) > 1:
        try:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                futs = [pool.submit(_eval_worker, p) for p in todo]
                for fut in as_completed(futs):
                    res = fut.result()
                    on_done(*res)
                    finished.add(res[0])
        except BrokenProcessPool:
            print(
                "[SR] PERINGATAN: proses worker berhenti mendadak (biasanya memori Docker penuh). "
                "Sisa koin dilanjutkan satu per satu...",
                flush=True,
            )
    for p in todo:
        if p["symbol"] not in finished:
            res = _eval_worker(p)
            on_done(*res)
            finished.add(res[0])

    all_rows.sort(key=lambda r: (int(r["signal_ts_ms"]), str(r["symbol"]), str(r["entry_mode"])))
    write_rows(out_path, all_rows)
    order = ["touches", "counter_trend_skipped", "zone_broken", "no_reaction", "reactions", "skip_sl_too_wide", "skip_no_room", "setups", "breaks"]
    print("[SR] Funnel: " + " | ".join(f"{k}={funnel_total[k]}" for k in order if k in funnel_total), flush=True)
    print(f"[SR] Selesai paket {name}: {len(all_rows)} baris -> {out_path}", flush=True)
    return out_path


async def _main_async(args: argparse.Namespace) -> None:
    load_env()
    params = load_strategy_params()
    names = list(params["sr_reaction"]["packages"]) if args.package == "all" else [n.strip() for n in args.package.split(",") if n.strip()]
    t0 = time.monotonic()
    for name in names:
        await run_package(name, params, args)
    print(f"\n[SR] Semua paket selesai dalam {(time.monotonic() - t0) / 60:.1f} menit. Lanjut: python -m engine.research.sr_report", flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description="S/R Reaction research datasets per package")
    p.add_argument("--package", default="all", help="'all' or comma list, e.g. intraday_5m,intraday_15m")
    p.add_argument("--symbols", default="", help="Override coins (comma list)")
    p.add_argument("--top-n", type=int, default=0, help="Override number of coins (0 = package default)")
    p.add_argument("--years", type=float, default=0.0, help="Override history years (0 = package default)")
    p.add_argument("--workers", type=int, default=0)
    p.add_argument("--cache-dir", default="")
    p.add_argument("--no-cache", action="store_true")
    p.add_argument("--no-resume", action="store_true")
    p.add_argument("--out-dir", default="")
    asyncio.run(_main_async(p.parse_args()))


if __name__ == "__main__":
    main()
