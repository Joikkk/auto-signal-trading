"""Deterministic v1.1 Vetoes (PLAN_V1.1 §6.5 V1–V9 & §6.7 C2)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class VetoResult:
    code: str  # "V2" | "V4" | "V5" | "V6" | "V7" | "V8"
    triggered: bool
    reason: str
    value: float | str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "triggered": self.triggered,
            "reason": self.reason,
            "value": self.value,
        }


def check_funding_veto(
    direction: str,
    *,
    latest_funding: float | None,
    funding_history_7d: list[float] | None,
    params: dict[str, Any],
) -> VetoResult:
    """
    V4 / C2: Crypto funding rate extreme veto (per 8h decimal):
    - LONG veto: (avg_7d > 0.0003 AND last 3 funding > 0) OR latest > 0.0005
    - SHORT veto: (avg_7d < -0.0002 AND last 3 funding < 0) OR latest < -0.0002
    """
    cfg = params.get("crypto_funding", {})
    if not bool(cfg.get("veto_enabled", True)):
        return VetoResult("V4", False, "disabled")

    overheated_long_avg = float(cfg.get("overheated_long_avg_7d", 0.0003))
    extreme_long_latest = float(cfg.get("extreme_long_latest", 0.0005))
    overheated_short_avg = float(cfg.get("overheated_short_avg_7d", -0.0002))
    extreme_short_latest = float(cfg.get("extreme_short_latest", -0.0002))

    hist = [float(x) for x in (funding_history_7d or []) if x is not None]
    avg_7d = (sum(hist) / len(hist)) if hist else None
    last3 = hist[-3:] if len(hist) >= 3 else []

    if direction == "LONG":
        if latest_funding is not None and latest_funding > extreme_long_latest:
            return VetoResult("V4", True, "extreme_positive_funding", round(latest_funding, 6))
        if avg_7d is not None and len(last3) == 3 and avg_7d > overheated_long_avg and all(x > 0 for x in last3):
            return VetoResult("V4", True, "overheated_7d_positive_funding", round(avg_7d, 6))
    else:
        if latest_funding is not None and latest_funding < extreme_short_latest:
            return VetoResult("V4", True, "extreme_negative_funding", round(latest_funding, 6))
        if avg_7d is not None and len(last3) == 3 and avg_7d < overheated_short_avg and all(x < 0 for x in last3):
            return VetoResult("V4", True, "overheated_7d_negative_funding", round(avg_7d, 6))

    return VetoResult("V4", False, "ok", round(latest_funding, 6) if latest_funding is not None else None)


def evaluate_vetoes(
    *,
    market: str,
    symbol: str,
    strategy_type: str,
    direction: str,
    exec_df: pd.DataFrame,
    setup_df: pd.DataFrame,
    params: dict[str, Any],
    btc_regime: str | None = None,
    ihsg_regime: str | None = None,
    latest_funding: float | None = None,
    funding_history_7d: list[float] | None = None,
) -> list[VetoResult]:
    """Evaluates V2, V4, V5, V6, V7, V8 and returns all veto records for rule_breakdown.vetoes."""
    vetoes_cfg = params.get("vetoes", {})
    regime_cfg = params.get("regime", {})
    results: list[VetoResult] = []

    last_exec = exec_df.iloc[-1]
    close_exec = float(last_exec["close"])
    atr_exec = float(last_exec["atr_14"]) if "atr_14" in exec_df.columns and pd.notna(last_exec["atr_14"]) else 0.0
    ema20_exec = float(last_exec["ema_20"]) if "ema_20" in exec_df.columns and pd.notna(last_exec["ema_20"]) else close_exec

    # V2: Overextended from EMA20_exec in trade direction
    v2_cfg = vetoes_cfg.get("overextended", {})
    if bool(v2_cfg.get("enabled", True)) and atr_exec > 0:
        max_atr = float(v2_cfg.get("max_atr_from_ema20", 3.0))
        dist_atr = (
            (close_exec - ema20_exec) / atr_exec
            if direction == "LONG"
            else (ema20_exec - close_exec) / atr_exec
        )
        results.append(
            VetoResult(
                "V2",
                dist_atr > max_atr,
                "overextended_from_ema20" if dist_atr > max_atr else "ok",
                round(dist_atr, 3),
            )
        )

    # V4: Crypto funding extreme (C2)
    if market == "crypto":
        results.append(
            check_funding_veto(
                direction,
                latest_funding=latest_funding,
                funding_history_7d=funding_history_7d,
                params=params,
            )
        )

    # V5: BTC regime brake (C4) — BTCUSDT itself is exempt
    if market == "crypto" and bool(regime_cfg.get("btc_brake_enabled", True)):
        sym_up = symbol.upper()
        if sym_up != "BTCUSDT" and btc_regime:
            blocked = (
                (direction == "LONG" and btc_regime == "STRONG_BEARISH")
                or (direction == "SHORT" and btc_regime == "STRONG_BULLISH")
            )
            results.append(
                VetoResult(
                    "V5",
                    blocked,
                    f"btc_regime_{btc_regime.lower()}" if blocked else "ok",
                    btc_regime,
                )
            )

    # V6: IHSG regime brake (I6)
    if market == "idx" and bool(regime_cfg.get("ihsg_brake_enabled", True)) and ihsg_regime:
        blocked = direction == "LONG" and ihsg_regime == "STRONG_BEARISH"
        results.append(
            VetoResult(
                "V6",
                blocked,
                "ihsg_strong_bearish" if blocked else "ok",
                ihsg_regime,
            )
        )

    # V7: IDX daily spike > 15%
    v7_cfg = vetoes_cfg.get("idx_daily_spike", {})
    if market == "idx" and bool(v7_cfg.get("enabled", True)) and len(exec_df) >= 2:
        max_chg = float(v7_cfg.get("max_daily_change_pct", 15.0))
        prev_close = float(exec_df["close"].iloc[-2])
        chg_pct = ((close_exec - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
        blocked = chg_pct > max_chg
        results.append(
            VetoResult(
                "V7",
                blocked,
                "idx_daily_spike_gt_max" if blocked else "ok",
                round(chg_pct, 2),
            )
        )

    # V8a: Breakout minimum ADX on Setup TF
    v8_adx_cfg = vetoes_cfg.get("breakout_min_adx", {})
    if strategy_type == "breakout" and bool(v8_adx_cfg.get("enabled", True)):
        min_adx = float(v8_adx_cfg.get("value", 18.0))
        adx_setup = (
            float(setup_df["adx_14"].iloc[-1])
            if "adx_14" in setup_df.columns and pd.notna(setup_df["adx_14"].iloc[-1])
            else 0.0
        )
        blocked = adx_setup < min_adx
        results.append(
            VetoResult(
                "V8_ADX",
                blocked,
                "breakout_adx_too_low" if blocked else "ok",
                round(adx_setup, 2),
            )
        )

    # V8b: Optional ATR% 250-bar percentile cap (default off)
    v8_pct_cfg = vetoes_cfg.get("max_atr_percentile", {})
    if bool(v8_pct_cfg.get("enabled", False)) and "atr_14" in setup_df.columns:
        max_pct = float(v8_pct_cfg.get("value", 95.0))
        tail = setup_df.tail(250)
        atr_pct = (tail["atr_14"] / tail["close"].replace(0.0, np.nan)).dropna()
        if len(atr_pct) >= 20:
            cur_atr_pct = float(atr_pct.iloc[-1])
            pct_rank = float((atr_pct <= cur_atr_pct).mean() * 100.0)
            blocked = pct_rank > max_pct
            results.append(
                VetoResult(
                    "V8_ATR_PCT",
                    blocked,
                    "atr_percentile_extreme" if blocked else "ok",
                    round(pct_rank, 1),
                )
            )

    return results
