from __future__ import annotations

import math
import random

from engine.config_loader import load_strategy_params
from engine.providers.base import Candle
from engine.research.random_baseline import run_random_baseline_on_candles


def _synthetic_random_walk_candles(n: int = 2500, seed: int = 1234, sigma: float = 0.008) -> list[Candle]:
    """Generates a zero-drift symmetric log-normal random walk with realistic OHLC wicks."""
    rng = random.Random(seed)
    price = 100.0
    candles: list[Candle] = []
    ts_ms = 1_700_000_000_000
    for _ in range(n):
        open_px = price
        # Sub-step path inside each bar for realistic high/low/close
        hi = open_px
        lo = open_px
        cur = open_px
        sub_sigma = sigma / math.sqrt(4.0)
        for _ in range(4):
            cur = cur * math.exp(rng.gauss(0.0, sub_sigma))
            hi = max(hi, cur)
            lo = min(lo, cur)
        close_px = cur
        price = close_px
        candles.append(Candle(ts_ms, open_px, hi, lo, close_px, 1000.0))
        ts_ms += 3_600_000
    return candles


def test_m5_random_baseline_deterministic_and_random_walk_tp1_rate() -> None:
    params = load_strategy_params()
    candles = _synthetic_random_walk_candles(n=2500, seed=777, sigma=0.009)

    res1, sum1 = run_random_baseline_on_candles(
        market="crypto",
        symbol="SYNTHUSDT",
        strategy_type="breakout",
        candles=candles,
        params=params,
        n_samples=350,
        seed=42,
        apply_fees=True,
    )
    res2, sum2 = run_random_baseline_on_candles(
        market="crypto",
        symbol="SYNTHUSDT",
        strategy_type="breakout",
        candles=candles,
        params=params,
        n_samples=350,
        seed=42,
        apply_fees=True,
    )

    # 1. Deterministic with the same seed
    assert sum1 == sum2
    assert len(res1) == len(res2) and len(res1) >= 200
    assert [r[0] for r in res1] == [r[0] for r in res2]

    # 2. On synthetic zero-drift random walk, TP1-first rate lies in 33-42% (PLAN_V1.1.md M5)
    tp1_rate = float(sum1["tp1_first_rate"])
    assert 33.0 <= tp1_rate <= 42.0, f"Unexpected TP1-first rate on random walk: {tp1_rate}%"


def test_m5_random_baseline_idx_long_only() -> None:
    params = load_strategy_params()
    candles = _synthetic_random_walk_candles(n=600, seed=99, sigma=0.015)
    # Scale to IDX-like price (Rp 1000)
    idx_candles = [
        Candle(c.ts_ms, c.open * 10, c.high * 10, c.low * 10, c.close * 10, c.volume * 1000)
        for c in candles
    ]
    res, _ = run_random_baseline_on_candles(
        market="idx",
        symbol="BBCA.JK",
        strategy_type="swing",
        candles=idx_candles,
        params=params,
        n_samples=50,
        seed=42,
        apply_fees=True,
    )
    assert len(res) > 0
    assert all(direction == "LONG" for _, direction, _, _ in res)
