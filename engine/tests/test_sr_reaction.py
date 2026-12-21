"""S/R Reaction engine: zones, reactions, no look-ahead, research rows, BE variant."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from engine.config_loader import load_strategy_params
from engine.evaluation.simulator import simulate_signal_outcome
from engine.indicators.ta_core import add_core_indicators, candles_to_df
from engine.providers.base import Candle
from engine.research.build_sr_dataset import SR_COLUMNS, build_rows_for_symbol
from engine.strategies.sr_reaction import DEMAND, SUPPLY, _fvg_zones, loc_arrays, reaction_pattern, scan_setups


def _walk(n: int, step: int, seed: int) -> list[Candle]:
    rng = np.random.default_rng(seed)
    out, p, vol, drift = [], 100.0, 0.004, 0.0
    for i in range(n):
        if i % 300 == 0:
            vol, drift = rng.uniform(0.002, 0.009), rng.normal(0, 0.0008)
        o = p
        c = o * (1 + drift + rng.normal(0, vol))
        h = max(o, c) * (1 + abs(rng.normal(0, vol / 2)))
        lo = min(o, c) * (1 - abs(rng.normal(0, vol / 2)))
        out.append(Candle(1_700_000_000_000 + i * step, round(o, 4), round(h, 4), round(lo, 4), round(c, 4), 1000.0))
        p = c
    return out


def _resample(c: list[Candle], k: int) -> list[Candle]:
    return [Candle(g[0].ts_ms, g[0].open, max(x.high for x in g), min(x.low for x in g), g[-1].close, sum(x.volume for x in g))
            for g in (c[i:i + k] for i in range(0, len(c) - k + 1, k))]


def _df(c: list[Candle]) -> pd.DataFrame:
    return add_core_indicators(candles_to_df(c)).copy()


def _scan(timing, loc, bias, mode, step):
    cfg = dict(load_strategy_params()["sr_reaction"]["common"])
    cfg["min_risk_pct"] = 0.0
    return list(scan_setups(timing_df=_df(timing), timing_tf_ms=step, loc_df=_df(loc), loc_tf_ms=step * 4,
                            bias_df=_df(bias), bias_tf_ms=step * 16, mode=mode, cfg=cfg, cooldown_bars=4))


def _key(s):
    return (s.t_idx, s.direction, round(s.entry, 8), round(s.stop, 8), s.room_r, s.zone.zone, s.zone.sources, s.pattern, s.alignment)


@pytest.mark.parametrize("mode", ["bounce", "breakout"])
def test_no_lookahead_truncation_invariance(mode):
    """Setups decided at bar t must not change when every candle after t is removed."""
    step = 900_000
    e = _walk(9000, step, 7 if mode == "bounce" else 11)
    loc, bias = _resample(e, 4), _resample(e, 16)
    full = _scan(e, loc, bias, mode, step)
    assert len(full) >= 5, "synthetic data produced too few setups for a meaningful check"
    for cut in (4000, 6500, 8000):
        t_close = e[cut - 1].ts_ms + step
        loc_c = [c for c in loc if c.ts_ms + 4 * step <= t_close]
        bias_c = [c for c in bias if c.ts_ms + 16 * step <= t_close]
        part = _scan(e[:cut], loc_c, bias_c, mode, step)
        assert [_key(s) for s in part] == [_key(s) for s in full if s.t_idx < cut]


def test_fvg_detection_and_fill():
    # bars: 0..2 flat, bar 3 jumps (gap above bar 1 high), then stays above -> unfilled bullish FVG
    rows = [(100, 101, 99, 100)] * 30 + [(100, 101, 99.5, 100.8), (100.8, 104, 100.7, 103.9), (104, 106, 103.5, 105.5)] + [(105.5, 106.5, 104.8, 106)] * 5
    c = [Candle(i * 60_000, o, h, lo, cl, 1.0) for i, (o, h, lo, cl) in enumerate(rows)]
    a = loc_arrays(_df(c))
    cfg = dict(load_strategy_params()["sr_reaction"]["common"])
    zones = _fvg_zones(a, 0, len(c), cfg)
    bull = [z for z in zones if z.side == DEMAND and z.low == pytest.approx(101.0)]
    assert len(bull) == 1 and bull[0].high == pytest.approx(103.5) and bull[0].fresh
    # price comes back below the gap's low edge -> filled -> no longer a zone
    c2 = c + [Candle(len(c) * 60_000, 104, 104.2, 100.5, 101.5, 1.0)]
    zones2 = _fvg_zones(loc_arrays(_df(c2)), 0, len(c2), cfg)
    assert not [z for z in zones2 if z.side == DEMAND and z.low == pytest.approx(101.0)]
    assert not [z for z in zones if z.side == SUPPLY]


def test_reaction_patterns():
    allowed = ["engulfing", "pin_bar", "micro_break"]
    o = np.array([10, 10, 10, 10.0, 9.5]); c = np.array([10, 10, 10, 9.5, 10.2])
    h = np.array([10.1, 10.1, 10.1, 10.0, 10.3]); lo = np.array([9.9, 9.9, 9.9, 9.4, 9.45])
    assert reaction_pattern(o, h, lo, c, 4, "LONG", allowed) == "engulfing"
    o2 = np.array([10, 10, 10, 10, 10.0]); c2 = np.array([10, 10, 10, 10, 10.05])
    h2 = np.array([10.1, 10.1, 10.1, 10.1, 10.1]); l2 = np.array([9.9, 9.9, 9.9, 9.9, 9.3])
    assert reaction_pattern(o2, h2, l2, c2, 4, "LONG", allowed) == "pin_bar"
    assert reaction_pattern(o2, h2, l2, c2, 4, "SHORT", allowed) is None
    assert reaction_pattern(o2, h2, l2, c2, 4, "LONG", ["engulfing"]) is None


def test_rows_respect_fee_floor_and_columns():
    p = load_strategy_params()
    e = _walk(12000, 900_000, 3)
    rows = build_rows_for_symbol(symbol="S", package="intraday_15m", timing=e, location=_resample(e, 4), bias=_resample(e, 16), params=p)
    assert rows
    cfg = p["sr_reaction"]["common"]
    for r in rows:
        assert set(r) == set(SR_COLUMNS)
        assert r["fees_r"] <= float(cfg["max_fees_r"]) + 1e-3
        assert r["sl_loc_atr"] >= float(cfg["min_sl_atr"]) - 1e-3
        assert r["entry_mode"] in ("market", "limit")
        assert r["alignment"] in ("with", "neutral", "counter")
        if r["alignment"] == "counter" and cfg.get("trend_gate", "legacy") == "legacy":
            assert r["htf_zone"] == 1  # sr-0.1 rule: counter-trend only at a bias-TF S/R level
        assert r["struct_alignment"] in ("with", "early", "neutral", "counter")
        if r["direction"] == "LONG":
            assert r["stop"] < r["entry"] < r["tp1"] < r["tp2"] < r["tp3"]
        else:
            assert r["stop"] > r["entry"] > r["tp1"] > r["tp2"] > r["tp3"]


def test_be_trigger_variant():
    bars = [Candle(1, 100, 100.2, 99.8, 100, 1), Candle(2, 100, 102.2, 99.9, 102, 1),  # +1.1R in favour
            Candle(3, 102, 102.1, 99.0, 99.5, 1)]  # back below entry, above SL 98
    kw = dict(market="crypto", direction="LONG", entry_min=100, entry_max=100, stop_loss=98, tp1=103, tp2=105, tp3=107,
              future_candles=bars, ttl_bars=2, max_hold_bars=None, apply_fees=False)
    base = simulate_signal_outcome(**kw)
    be = simulate_signal_outcome(**kw, be_trigger_r=1.0)
    assert base.outcome == "OPEN"
    assert be.outcome == "BE_EARLY" and be.realized_r == pytest.approx(0.0, abs=1e-6)


def test_cli_end_to_end_resume_and_scalp_selection(tmp_path, monkeypatch):
    import argparse
    import asyncio

    from engine.research import build_sr_dataset as m

    step_of = {"1m": 60_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}
    base = {sym: _walk(8000, 900_000, k) for k, sym in enumerate(["AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT"])}
    calls: list[str] = []

    from engine.research.build_dataset import ohlcv_cache_path, save_candles_cache

    async def fake_fetch(*, market, symbol, timeframe, years, cache_dir, use_cache, cache_max_age_days=30.0):
        e = base[symbol]
        k = step_of[timeframe] // 900_000
        if timeframe == "1d":  # daily bars with different volatility per coin
            vol = {"AAAUSDT": 1, "BBBUSDT": 2, "CCCUSDT": 3, "DDDUSDT": 9}[symbol]
            return [Candle(i * 86_400_000, 100, 100 + vol, 100 - vol, 100, 1) for i in range(400)], "CACHE"
        c = e if k <= 1 else _resample(e, k)
        if use_cache:  # like the real fetcher: workers read this file
            save_candles_cache(ohlcv_cache_path(market, symbol, timeframe, years, cache_dir=cache_dir), c)
        return c, "CACHE"

    async def fake_universe(params, top_n, extra_exclude=None):
        return ["AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT"][:top_n] if extra_exclude is None else ["AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT"]

    real_worker = m._eval_worker

    def counting(payload):
        calls.append(payload["symbol"])
        return real_worker(payload)

    monkeypatch.setattr(m, "_fetch_or_download_candles", fake_fetch)
    monkeypatch.setattr(m, "liquid_universe", fake_universe)
    monkeypatch.setattr(m, "_eval_worker", counting)
    monkeypatch.setattr(m, "load_env", lambda: None)
    args = argparse.Namespace(package="intraday_15m", symbols="", top_n=2, years=0.0, workers=1,
                              cache_dir=str(tmp_path / "c"), no_cache=False, no_resume=False, out_dir=str(tmp_path))
    asyncio.run(m._main_async(args))
    first = (tmp_path / "sr_intraday_15m.csv").read_text(encoding="utf-8")
    assert sorted(calls) == ["AAAUSDT", "BBBUSDT"] and len(first.splitlines()) > 1
    calls.clear()
    asyncio.run(m._main_async(args))
    assert calls == [] and (tmp_path / "sr_intraday_15m.csv").read_text(encoding="utf-8") == first

    # scalping picks the MIDDLE volatility band (drops the calmest and the wildest coin)
    picked = asyncio.run(m.select_scalp_symbols(load_strategy_params(), 10, tmp_path / "c", use_cache=False))
    assert "DDDUSDT" not in picked and "AAAUSDT" not in picked and picked


# ---------------- sr-0.2: market structure trend, trailing exit, Donchian ----------------

def _zigzag(points: list[float], step: int = 3) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Piecewise-linear path through the given turning points (clear pivots)."""
    path: list[float] = []
    for a, b in zip(points[:-1], points[1:]):
        path += list(np.linspace(a, b, step * 2 + 1))[:-1]
    path.append(points[-1])
    c = np.array(path)
    return c + 0.05, c - 0.05, c, np.arange(len(c)) * 1000


def test_structure_state_up_down_and_choch():
    from engine.strategies.sr_reaction import structure_state

    h, l, c, ts = _zigzag([100, 110, 104, 115, 108, 120, 112, 118])  # HH + HL
    assert structure_state(h, l, c, ts, 3) == "UP"
    h, l, c, ts = _zigzag([120, 110, 116, 105, 112, 100, 108, 103])  # LH + LL
    assert structure_state(h, l, c, ts, 3) == "DOWN"
    h, l, c, ts = _zigzag([120, 110, 116, 105, 112, 100, 108, 103, 114])  # down, then close above last LH
    assert structure_state(h, l, c, ts, 3) == "UP_EARLY"


def test_trend_gate_and_alignment():
    from engine.strategies.sr_reaction import ema_alignment, passes_trend_gate, struct_alignment

    assert ema_alignment("LONG", "UP") == "with" and ema_alignment("LONG", "DOWN") == "counter"
    assert struct_alignment("LONG", "UP_EARLY") == "early" and struct_alignment("SHORT", "UP") == "counter"
    assert passes_trend_gate("none", "counter", "counter")
    assert not passes_trend_gate("ema", "counter", "with") and passes_trend_gate("structure", "counter", "with")
    assert not passes_trend_gate("both", "with", "counter") and passes_trend_gate("either", "with", "counter")


def test_trailing_stop_exits():
    from engine.research.trend_follow import simulate_trailing

    up = [Candle(i, 100 + i, 100.5 + i, 99.8 + i, 100.4 + i, 1) for i in range(1, 30)]
    drop = up + [Candle(31, 129, 129.2, 110, 111, 1)]
    out = simulate_trailing(direction="LONG", entry=100.0, stop=98.0, future=drop, ttl_bars=1, max_hold_bars=None,
                            atr=2.0, trail_atr_mult=3.0, activate_r=1.0, fees_cfg={"crypto_perp_taker_pct": 0, "crypto_slippage_pct": 0},
                            market_fill=True)
    # fill 101 (next open), R = 3; best high 129.5 -> stop 129.5 - 6 = 123.5 -> (123.5 - 101) / 3 = 7.5R
    assert out.outcome == "TRAIL" and out.realized_r == pytest.approx(7.5)
    sl = [Candle(1, 100, 100.2, 97.5, 97.8, 1)]
    out2 = simulate_trailing(direction="LONG", entry=100.0, stop=98.0, future=sl, ttl_bars=1, max_hold_bars=None, atr=2.0,
                             trail_atr_mult=3.0, activate_r=1.0, fees_cfg={"crypto_perp_taker_pct": 0, "crypto_slippage_pct": 0},
                             market_fill=True)
    assert out2.outcome == "SL" and out2.realized_r == pytest.approx(-1.0)


def test_donchian_uses_only_prior_bars():
    from engine.research.trend_follow import donchian_signals

    c = _walk(600, 86_400_000, 5)
    full = donchian_signals(_df(c), 20)
    part = donchian_signals(_df(c[:400]), 20)
    assert part == [s for s in full if s[0] < 400]


def test_trend_package_rows():
    from engine.research.build_sr_dataset import build_trend_rows

    p = load_strategy_params()
    e = _walk(1500, 86_400_000, 4)
    rows = build_trend_rows(symbol="X", package="trend_1d", timing=e, bias=_resample(e, 7), params=p)
    assert rows
    ts = [r["signal_ts_ms"] for r in rows]
    assert ts == sorted(ts)
    for r in rows:
        assert set(r) == set(SR_COLUMNS) and r["outcome"] in {"SL", "TRAIL", "TIMEOUT", "OPEN"}
