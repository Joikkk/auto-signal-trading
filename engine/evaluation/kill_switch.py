"""D1 Benchmark Alpha & D2 Kill Switch (PLAN_V1.1 §10)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class KillSwitchDecision:
    should_pause: bool
    reason: str | None
    n_trades: int
    expectancy_r: float
    max_drawdown_r: float


def compute_benchmark_alpha(
    *,
    market: str,
    symbol: str,
    direction: str,
    fill_price: float,
    exit_price: float,
    bench_fill_close: float | None,
    bench_exit_close: float | None,
) -> tuple[float | None, float | None]:
    """
    D1: Computes (benchmark_return_pct, alpha_pct) from fill to exit using closes.
    Returns (None, None) for BTCUSDT itself or when benchmark prices are missing.
    """
    if market == "crypto" and symbol.upper() == "BTCUSDT":
        return None, None
    if not fill_price or fill_price <= 0 or not bench_fill_close or bench_fill_close <= 0 or bench_exit_close is None:
        return None, None

    trade_ret_pct = (
        ((exit_price - fill_price) / fill_price * 100.0)
        if direction == "LONG"
        else ((fill_price - exit_price) / fill_price * 100.0)
    )
    bench_ret_pct = (bench_exit_close - bench_fill_close) / bench_fill_close * 100.0
    alpha_pct = trade_ret_pct - bench_ret_pct
    return round(bench_ret_pct, 4), round(alpha_pct, 4)


def evaluate_kill_switch(
    realized_rs: list[float],
    *,
    window_trades: int = 30,
    max_drawdown_r: float = 10.0,
) -> KillSwitchDecision:
    """
    D2: Evaluates the last `window_trades` completed trades (chronological order).
    Triggers pause when n >= window_trades AND (expectancy < 0 OR max drawdown >= max_drawdown_r).
    """
    sample = [float(r) for r in realized_rs[-window_trades:]]
    n = len(sample)
    if n == 0:
        return KillSwitchDecision(False, None, 0, 0.0, 0.0)

    exp_r = sum(sample) / n
    eq = 0.0
    peak = 0.0
    max_dd = 0.0
    for r in sample:
        eq += r
        peak = max(peak, eq)
        max_dd = max(max_dd, peak - eq)

    if n < window_trades:
        return KillSwitchDecision(False, None, n, round(exp_r, 4), round(max_dd, 4))

    if max_dd >= max_drawdown_r:
        return KillSwitchDecision(
            True,
            f"drawdown_r={max_dd:.2f} >= {max_drawdown_r:.1f}R ({n} trades)",
            n,
            round(exp_r, 4),
            round(max_dd, 4),
        )
    if exp_r < 0.0:
        return KillSwitchDecision(
            True,
            f"expectancy_r={exp_r:.3f} < 0 ({n} trades)",
            n,
            round(exp_r, 4),
            round(max_dd, 4),
        )
    return KillSwitchDecision(False, None, n, round(exp_r, 4), round(max_dd, 4))
