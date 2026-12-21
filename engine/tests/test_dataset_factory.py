"""Data factory fixes: uncapped history, cache coverage, NO_FILL rows kept, dataset version column."""
from __future__ import annotations

import asyncio
from pathlib import Path

from engine.config_loader import load_strategy_params
from engine.providers.base import Candle
from engine.research import build_dataset as bd
from engine.research.ablation_v11 import generate_synthetic_candles


def _candles(start_ms: int, n: int, step: int) -> list[Candle]:
    return [Candle(ts_ms=start_ms + i * step, open=1, high=1, low=1, close=1, volume=1) for i in range(n)]


def test_cache_covers_window_detects_truncated_cache() -> None:
    step = 900_000
    start, end = 0, 2 * 365 * 86_400_000
    full = _candles(start, end // step, step)
    capped = full[:40_000]  # the old 40k cap: ~13.7 months of 15m
    assert bd.cache_covers_window(full, start_ms=start, end_ms=end - step, dur_ms=step)
    assert not bd.cache_covers_window(capped, start_ms=start, end_ms=end - step, dur_ms=step)


def test_untrusted_truncated_cache_is_refetched(tmp_path: Path, monkeypatch) -> None:
    calls: list[str] = []

    async def fake_fetch(symbol: str, timeframe: str, *, years: float = 2.0, max_bars=None):
        calls.append(symbol)
        return _candles(1_000, 10, 900_000)

    monkeypatch.setattr(bd, "fetch_binance_klines_paginated", fake_fetch)
    cpath = bd.ohlcv_cache_path("crypto", "AAAUSDT", "15m", 2.0, cache_dir=tmp_path)
    bd.save_candles_cache(cpath, _candles(1_000, 10, 900_000))  # tiny, no meta -> must refetch
    _, src = asyncio.run(bd._fetch_or_download_candles(market="crypto", symbol="AAAUSDT", timeframe="15m",
                                                       years=2.0, cache_dir=tmp_path, use_cache=True))
    assert src == "DL" and calls == ["AAAUSDT"]
    assert bd.cache_meta_path(cpath).exists()
    # Second call: written by the uncapped fetcher (meta present, fresh) -> trusted even if short
    _, src2 = asyncio.run(bd._fetch_or_download_candles(market="crypto", symbol="AAAUSDT", timeframe="15m",
                                                        years=2.0, cache_dir=tmp_path, use_cache=True))
    assert src2 == "CACHE" and calls == ["AAAUSDT"]


def test_dataset_keeps_no_fill_rows_with_flag() -> None:
    params = load_strategy_params()
    rows = []
    for seed in range(3):
        c = generate_synthetic_candles(400, 3_600_000, seed=42 + seed)
        rows += bd.build_dataset_rows_for_symbol(market="crypto", symbol=f"S{seed}", strategy_type="intraday",
                                                 exec_candles=c, confirm_candles=c, bias_candles=c,
                                                 params=params, tick_size=0.01)
    assert rows, "synthetic run produced no rows"
    for r in rows:
        assert set(r) <= set(bd.DATASET_COLUMNS)
        assert r["strategy_version"] == params["strategy_version"]
        assert r["filled"] in (0, 1)
        if r["outcome"] == "NO_FILL":
            assert r["filled"] == 0 and r["label_tp1_first"] == 0
