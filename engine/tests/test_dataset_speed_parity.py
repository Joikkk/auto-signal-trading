"""Research speed-ups must not change results: vectorized pivots, regime precompute, HTF cache, resume."""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

import numpy as np
import pandas as pd

from engine.config_loader import load_strategy_params
from engine.indicators.regime import evaluate_regime_series
from engine.indicators.sr_detector import _detect_confirmed_pivots_loop, detect_confirmed_pivots
from engine.indicators.ta_core import add_core_indicators, candles_to_df
from engine.providers.base import Candle
from engine.research import build_dataset as bd
from engine.strategies.pipeline_v11 import evaluate_strategy_v11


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
        out.append(Candle(1_700_000_000_000 + i * step, round(o, 4), round(h, 4), round(lo, 4), round(c, 4),
                          round(float(rng.lognormal(10, 0.6)), 2)))
        p = c
    return out


def _resample(c: list[Candle], f: int) -> list[Candle]:
    return [Candle(g[0].ts_ms, g[0].open, max(x.high for x in g), min(x.low for x in g), g[-1].close,
                   sum(x.volume for x in g)) for g in (c[k:k + f] for k in range(0, len(c) - f + 1, f))]


def test_vectorized_pivots_match_loop_including_ties_and_nan():
    rng = np.random.default_rng(0)
    for t in range(1500):
        n, w = int(rng.integers(0, 160)), int(rng.integers(1, 8))
        h = np.round(rng.normal(100, 1, n), int(rng.integers(0, 3)))
        lo = h - np.abs(np.round(rng.normal(0, 1, n), int(rng.integers(0, 3))))
        if t % 5 == 0 and n > 3:
            h[rng.integers(0, n)] = np.nan
            lo[rng.integers(0, n)] = np.nan
        df = pd.DataFrame({"high": h, "low": lo, "ts_ms": np.arange(n) * 1000})
        assert detect_confirmed_pivots(df, w) == _detect_confirmed_pivots_loop(df, w)


def test_regime_precompute_matches_window_evaluation():
    params = load_strategy_params()
    reg = add_core_indicators(candles_to_df(_resample(_walk(4000, 900_000, 3), 16))).copy()
    raw = bd._regime_raw_series(reg, params)
    for re_idx in range(1, len(reg) + 1):
        w0 = max(0, re_idx - 100)
        assert bd._regime_status_from_raw(raw, w0, re_idx, params) == evaluate_regime_series(reg.iloc[w0:re_idx], params).status


def test_htf_cache_gives_identical_drafts_bar_by_bar():
    params = load_strategy_params()
    e = _walk(1600, 900_000, 2)
    edf = add_core_indicators(candles_to_df(e)).copy()
    cdf = add_core_indicators(candles_to_df(_resample(e, 4))).copy()
    bdf = add_core_indicators(candles_to_df(_resample(e, 16))).copy()
    c_close = cdf["ts_ms"].to_numpy() + 3_600_000
    b_close = bdf["ts_ms"].to_numpy() + 14_400_000
    cache: dict = {}
    n_drafts = 0
    for i in range(400, len(e) - 2):
        t_close = e[i].ts_ms + 900_000
        ce = int(np.searchsorted(c_close, t_close, side="right"))
        be = int(np.searchsorted(b_close, t_close, side="right"))
        kw = dict(market="crypto", symbol="S", strategy_type="intraday", exec_df=edf.iloc[i - 299: i + 1],
                  confirm_df=cdf.iloc[max(0, ce - 300): ce], bias_df=bdf.iloc[max(0, be - 300): be],
                  params=params, tick_size=0.0001, research_mode=True)
        plain = evaluate_strategy_v11(**kw)
        cached = evaluate_strategy_v11(**kw, htf_cache=cache)
        assert plain == cached
        n_drafts += len(plain)
    assert n_drafts > 0, "test data produced no drafts; parity check would be vacuous"


def test_resume_reuses_finished_symbols_and_output_is_identical(tmp_path: Path, monkeypatch):
    data = {}
    for k, sym in enumerate(["AAAUSDT", "BBBUSDT"]):
        e = _walk(1200, 900_000, 10 + k)
        data[(sym, "15m")], data[(sym, "1h")], data[(sym, "4h")] = e, _resample(e, 4), _resample(e, 16)
    data[("BTCUSDT", "4h")] = _resample(_walk(1200, 900_000, 99), 16)

    async def fake_fetch(*, market, symbol, timeframe, years, cache_dir, use_cache, cache_max_age_days=30.0):
        return data[(symbol, timeframe)], "CACHE"

    async def fake_fng():
        return {}

    calls: list[str] = []
    real_worker = bd._eval_symbol_worker

    def counting_worker(payload):
        calls.append(payload["symbol"])
        return real_worker(payload)

    monkeypatch.setattr(bd, "_fetch_or_download_candles", fake_fetch)
    monkeypatch.setattr(bd, "fetch_historical_fng_map", fake_fng)
    monkeypatch.setattr(bd, "_eval_symbol_worker", counting_worker)
    monkeypatch.setattr(bd, "load_env", lambda: None)
    out = tmp_path / "ds.csv"
    args = argparse.Namespace(market="crypto", strategy="intraday", symbols="AAAUSDT,BBBUSDT", top_n=2, years=2.0,
                              workers=1, cache_dir=str(tmp_path / "c"), no_cache=False, out=str(out),
                              synthetic=False, no_resume=False)
    asyncio.run(bd._main_async(args))
    first = out.read_text(encoding="utf-8")
    assert len(first.strip().splitlines()) > 1, "no rows produced; resume check would be vacuous"
    assert sorted(calls) == ["AAAUSDT", "BBBUSDT"]
    calls.clear()
    asyncio.run(bd._main_async(args))
    assert calls == []  # everything resumed from saved parts
    assert out.read_text(encoding="utf-8") == first
    args.no_resume = True
    asyncio.run(bd._main_async(args))
    assert sorted(calls) == ["AAAUSDT", "BBBUSDT"]
    assert out.read_text(encoding="utf-8") == first
