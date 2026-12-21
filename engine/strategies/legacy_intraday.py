"""
Crypto intraday with the original v1.0.0 algorithm (engine/legacy_v10, commit f254ab1).

v1.0 rules (as they were): 15m exec / 1h confirm / 4h bias, volume >= 1.3x MA20, exec trend (EMA)
in the trade direction plus a zone touch / within 1 ATR of S&R / candle or chart pattern, SL 0.8-3%
from the nearest confirmed swing, RR TP1 >= 1.5, and the v1.0 board gate
max(tech, context, combined) >= 65. Context = v1.0 sentiment snapshot (Fear & Greed + 24h change).
Publishing/forward test use today's rules (current intraday timeout, TP thirds + BE after TP1).
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from engine.legacy_v10.multi_strategy import evaluate_strategy as legacy_evaluate_strategy
from engine.strategies.multi_strategy import SignalDraft
from engine.strategies.risk_manager import TradePlan

LEGACY_PARAMS_PATH = Path(__file__).resolve().parents[1] / "legacy_v10" / "params_v1_0_0.yaml"


@lru_cache(maxsize=1)
def legacy_params() -> dict[str, Any]:
    with LEGACY_PARAMS_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def evaluate_legacy_intraday(
    *,
    symbol: str,
    exec_df: pd.DataFrame,
    confirm_df: pd.DataFrame | None,
    bias_df: pd.DataFrame | None,
    tick_size: float | None,
    fear_greed: Any,
    price_change_24h_pct: Any,
    version: str,
) -> list[SignalDraft]:
    """Returns current-format SignalDrafts produced by the frozen v1.0 intraday rules."""
    raw = legacy_evaluate_strategy(
        market="crypto",
        symbol=symbol,
        strategy_type="intraday",
        exec_df=exec_df,
        confirm_df=confirm_df,
        bias_df=bias_df,
        params=legacy_params(),
        tick_size=tick_size,
        sentiment_data={"fear_greed_index": fear_greed, "price_change_24h_pct": price_change_24h_pct},
    )
    out: list[SignalDraft] = []
    for d in raw:
        p = d.plan
        plan = TradePlan(
            signal_close_price=p.signal_close_price, entry_min=p.entry_min, entry_max=p.entry_max,
            stop_loss=p.stop_loss, tp1=p.tp1, tp2=p.tp2, tp3=p.tp3, risk_r=p.risk_r,
            initial_rr=p.initial_rr, sl_distance_pct=p.sl_distance_pct, headroom_r=p.headroom_r,
        )
        rb = dict(d.rule_breakdown)
        rb["strategy_version"] = version
        rb["algorithm"] = "v1.0.0 (frozen, commit f254ab1)"
        rb["notify_all_tiers"] = True
        out.append(
            SignalDraft(
                market=d.market, symbol=d.symbol, strategy_type=d.strategy_type, direction=d.direction,
                timeframe=d.timeframe, strategy_version=version, is_delayed_beta=d.is_delayed_beta,
                confidence_score=d.confidence_score, tech_score=d.tech_score, context_score=d.context_score,
                plan=plan, candle_ts_ms=d.candle_ts_ms, rule_breakdown=rb, chart_overlays=d.chart_overlays,
                context_available=True,
            )
        )
    return out
