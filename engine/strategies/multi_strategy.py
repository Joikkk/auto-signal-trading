from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import pandas as pd

from engine.indicators.candlestick_patterns import detect_candlestick_patterns
from engine.indicators.chart_patterns import detect_chart_patterns
from engine.indicators.mtf_analyzer import get_tf_trend_status
from engine.indicators.sr_detector import SRZone, build_sr_zones, nearest_confirmed_swing
from engine.indicators.ta_core import add_core_indicators, linear_slope
from engine.strategies.risk_manager import TradePlan, build_trade_plan
from engine.strategies.scorer import (
    combine_scores,
    compute_technical_score,
    is_crypto_context_available,
    score_crypto_sentiment,
    score_idx_fundamental,
    score_momentum,
    score_mtf,
    score_pattern,
    score_sr_structure,
    score_volume,
)


@dataclass(frozen=True)
class SignalDraft:
    market: str
    symbol: str
    strategy_type: str
    direction: str
    timeframe: str
    strategy_version: str
    is_delayed_beta: bool
    confidence_score: float
    tech_score: float
    context_score: float
    plan: TradePlan
    candle_ts_ms: int
    rule_breakdown: dict[str, Any]
    chart_overlays: dict[str, Any]
    context_available: bool = False
    tier: str = "signal"


def evaluate_strategy(
    *,
    market: str,
    symbol: str,
    strategy_type: str,
    exec_df: pd.DataFrame,
    confirm_df: pd.DataFrame | None,
    bias_df: pd.DataFrame | None,
    params: dict[str, Any],
    tick_size: float | None = None,
    sentiment_data: dict[str, Any] | None = None,
    fundamental_data: dict[str, Any] | None = None,
    sector: str | None = None,
) -> list[SignalDraft]:
    """
    Evaluates one strategy on the latest CLOSED candle of `exec_df`.
    Returns 0, 1, or 2 SignalDrafts (IDX is LONG-only; Crypto evaluates LONG & SHORT).
    """
    if len(exec_df) < 40:
        return []

    strat_cfg = params["strategies"][strategy_type]
    gen_cfg = params["general"]
    ind_cfg = params["indicators"]
    tf_cfg = strat_cfg["crypto_tf"] if market == "crypto" else strat_cfg["idx_tf"]
    exec_tf = str(tf_cfg["exec"])
    is_delayed_beta = bool(tf_cfg.get("delayed_beta", False))

    edf = add_core_indicators(exec_df)
    cdf = add_core_indicators(confirm_df) if confirm_df is not None and len(confirm_df) >= 20 else edf
    bdf = add_core_indicators(bias_df) if bias_df is not None and len(bias_df) >= 20 else cdf

    last = edf.iloc[-1]
    prev = edf.iloc[-2]
    close_price = float(last["close"])
    atr_val = float(last["atr_14"])
    vol_ratio = float(last["vol_ratio"]) if pd.notna(last["vol_ratio"]) else 0.0
    if pd.isna(atr_val) or atr_val <= 0:
        return []

    # Gate 1: Minimum volume ratio per strategy
    if vol_ratio < float(strat_cfg["min_volume_ratio"]):
        return []

    win_n = int(ind_cfg["pivot_window_n"])
    merge_mult = float(ind_cfg["sr_merge_atr_mult"])
    max_width_atr = float(ind_cfg.get("sr_max_zone_width_atr", 1.0))
    major_touches = int(ind_cfg["major_sr_min_touches"])

    exec_zones = build_sr_zones(
        edf.tail(300), win_n, merge_mult, major_touches, is_higher_tf=False, max_zone_width_atr=max_width_atr
    )
    higher_zones = build_sr_zones(
        cdf.tail(300), win_n, merge_mult, major_touches, is_higher_tf=True, max_zone_width_atr=max_width_atr
    )
    all_zones = higher_zones + exec_zones
    major_zones = [z for z in higher_zones if z.is_major]

    exec_trend = get_tf_trend_status(edf)
    confirm_trend = get_tf_trend_status(cdf)
    use_long_proxy = str(tf_cfg.get("bias", "")) == "1d_ema50_200"
    bias_trend = get_tf_trend_status(bdf, long_term=use_long_proxy)

    chart_matches = detect_chart_patterns(edf.tail(120), window_n=win_n)
    obv_slope = linear_slope(edf["obv"], int(ind_cfg["obv_slope_bars"]))

    directions = ["LONG"] if market == "idx" else ["LONG", "SHORT"]
    drafts: list[SignalDraft] = []

    for direction in directions:
        sup_kind = "SUPPORT" if direction == "LONG" else "RESISTANCE"
        opp_kind = "RESISTANCE" if direction == "LONG" else "SUPPORT"
        near_zones = [z for z in all_zones if z.kind == sup_kind]
        opp_zones = [z for z in all_zones if z.kind == opp_kind]

        at_zone = any(z.low - 0.25 * atr_val <= close_price <= z.high + 0.25 * atr_val for z in near_zones)
        within_1atr = any(abs(close_price - z.mid) <= atr_val for z in near_zones)
        best_touches = max((z.touches for z in near_zones if abs(close_price - z.mid) <= atr_val), default=1)

        # Breakout-specific check: close breaks prior resistance/support with strong body >= 60% range
        is_breakout_trigger = False
        if strategy_type == "breakout":
            body = abs(close_price - float(last["open"]))
            rng = max(float(last["high"]) - float(last["low"]), 1e-12)
            strong_body = (body / rng) >= float(strat_cfg.get("min_body_range_ratio", 0.60))
            prior_high = float(edf["high"].iloc[-21:-1].max())
            prior_low = float(edf["low"].iloc[-21:-1].min())
            broke_level = (close_price > prior_high) if direction == "LONG" else (close_price < prior_low)
            if not (strong_body and broke_level):
                continue
            is_breakout_trigger = True

        pat_cfg = params.get("patterns", {})
        candle_matches = [
            m
            for m in detect_candlestick_patterns(
                edf,
                at_sr_zone=at_zone,
                marubozu_min_body_atr=float(pat_cfg.get("marubozu_min_body_atr", 0.5)),
                engulfing_min_body_atr=float(pat_cfg.get("engulfing_min_body_atr", 0.3)),
            )
            if m.direction == direction
        ]
        dir_chart_matches = [m for m in chart_matches if m.direction == direction]

        # Strategy-specific trigger gates (technical setup always mandatory)
        if strategy_type == "scalping":
            ema9, ema21 = float(last["ema_9"]), float(last["ema_21"])
            pullback_ok = (
                (ema9 > ema21 and float(last["low"]) <= ema21 + 0.3 * atr_val and close_price > ema9)
                if direction == "LONG"
                else (ema9 < ema21 and float(last["high"]) >= ema21 - 0.3 * atr_val and close_price < ema9)
            )
            if not (pullback_ok or (at_zone and candle_matches)):
                continue
        elif strategy_type == "intraday":
            trend_ok = (exec_trend == "UP") if direction == "LONG" else (exec_trend == "DOWN")
            if not (trend_ok and (at_zone or within_1atr or candle_matches or dir_chart_matches)):
                continue
        elif strategy_type == "swing":
            if not (at_zone or within_1atr or dir_chart_matches or candle_matches):
                continue

        swing_level = nearest_confirmed_swing(edf, direction, window_n=win_n)
        if swing_level is None:
            # Fallback to recent 10-bar low/high if no confirmed pivot yet
            swing_level = (
                float(edf["low"].tail(10).min())
                if direction == "LONG"
                else float(edf["high"].tail(10).max())
            )

        plan = build_trade_plan(
            market=market,
            direction=direction,
            close_price=close_price,
            atr_value=atr_val,
            swing_level=swing_level,
            strategy_cfg=strat_cfg,
            general_cfg=gen_cfg,
            major_zones=major_zones,
            tick_size=tick_size,
        )
        if plan is None:
            continue

        # Compute deterministic sub-scores (Lampiran A.3)
        s_mtf = score_mtf(direction, bias_trend, confirm_trend, exec_trend, is_major_sr_reversal=at_zone and best_touches >= 3)
        s_sr = score_sr_structure(
            at_supporting_or_breakout_zone=(at_zone or is_breakout_trigger),
            within_1_atr_of_zone=within_1atr,
            headroom_r=plan.headroom_r,
            zone_touches=best_touches,
        )
        s_mom = score_momentum(
            direction=direction,
            rsi_now=float(last["rsi_14"]),
            rsi_prev=float(prev["rsi_14"]),
            macd_hist_now=float(last["macd_hist"]),
            macd_hist_prev=float(prev["macd_hist"]),
            adx_now=float(last["adx_14"]),
            adx_prev=float(prev["adx_14"]),
            is_box_breakout=any("Box" in m.name for m in dir_chart_matches),
        )
        best_candle_strength = (
            "STRONG"
            if any(m.strength == "STRONG" for m in candle_matches)
            else ("WEAK" if candle_matches else None)
        )
        s_pat = score_pattern(best_candle_strength, has_chart_pattern=bool(dir_chart_matches))
        obv_aligned = (obv_slope > 0) if direction == "LONG" else (obv_slope < 0)
        s_vol = score_volume(vol_ratio, obv_aligned)

        tech_subs = {
            "mtf": s_mtf,
            "sr_structure": s_sr,
            "momentum": s_mom,
            "pattern": s_pat,
            "volume": s_vol,
        }
        tech_score = compute_technical_score(tech_subs, params["scoring_weights"]["technical"])

        w_tech, w_ctx = strat_cfg["combined_weights"][market]
        tw = params["scoring_weights"]["technical"]
        checks = [
            {
                "group": "MTF",
                "label": f"Bias {bias_trend} / Confirm {confirm_trend} / Exec {exec_trend}",
                "passed": s_mtf >= 60,
                "weight_in_combined": round(w_tech * tw["mtf"] * 100, 1),
            },
            {
                "group": "S&R",
                "label": f"Headroom {plan.headroom_r}R, SL {plan.sl_distance_pct}%",
                "passed": s_sr >= 60,
                "weight_in_combined": round(w_tech * tw["sr_structure"] * 100, 1),
            },
            {
                "group": "Momentum",
                "label": f"RSI {float(last['rsi_14']):.1f}, ADX {float(last['adx_14']):.1f}",
                "passed": s_mom >= 50,
                "weight_in_combined": round(w_tech * tw["momentum"] * 100, 1),
            },
            {
                "group": "Pattern",
                "label": ", ".join([m.name for m in candle_matches] + [m.name for m in dir_chart_matches]) or "Setup struktur",
                "passed": s_pat > 0,
                "weight_in_combined": round(w_tech * tw["pattern"] * 100, 1),
            },
            {
                "group": "Volume",
                "label": f"Volume {vol_ratio:.2f}x MA20, OBV {'searah' if obv_aligned else 'berlawanan'}",
                "passed": s_vol >= 50,
                "weight_in_combined": round(w_tech * tw["volume"] * 100, 1),
            },
            {
                "group": "Sentimen" if market == "crypto" else "Fundamental",
                "label": "Konteks tidak tersedia (pakai teknikal)",
                "passed": False,
                "weight_in_combined": round(w_ctx * 100, 1),
            },
        ]

        support_overlays = [z.to_overlay_dict() for z in all_zones if z.kind == "SUPPORT"][:4]
        res_overlays = [z.to_overlay_dict() for z in all_zones if z.kind == "RESISTANCE"][:4]
        pattern_pts = dir_chart_matches[0].points if dir_chart_matches else []

        base_draft = SignalDraft(
            market=market,
            symbol=symbol,
            strategy_type=strategy_type,
            direction=direction,
            timeframe=exec_tf,
            strategy_version=str(params["strategy_version"]),
            is_delayed_beta=is_delayed_beta,
            confidence_score=tech_score,
            tech_score=tech_score,
            context_score=50.0,
            context_available=False,
            plan=plan,
            candle_ts_ms=int(last["ts_ms"]),
            rule_breakdown={
                "strategy_version": str(params["strategy_version"]),
                "context_available": False,
                "method_scores": {
                    "technical": tech_score,
                    "context": 50.0,
                    "combined": tech_score,
                },
                "technical_sub_scores": tech_subs,
                "context_sub_scores": {},
                "checks": checks,
            },
            chart_overlays={
                "support_zones": support_overlays,
                "resistance_zones": res_overlays,
                "signal_candle_ts": int(last["ts_ms"]),
                "pattern_points": pattern_pts,
            },
        )

        ctx_data = sentiment_data if market == "crypto" else fundamental_data
        enriched = apply_context(base_draft, ctx_data, params, sector=sector)

        min_score = float(gen_cfg["min_board_score"])
        gate_score = (
            max(enriched.tech_score, enriched.context_score, enriched.confidence_score)
            if enriched.context_available
            else enriched.tech_score
        )
        if gate_score < min_score:
            continue

        drafts.append(enriched)

    return drafts


def passes_board_gate(draft: SignalDraft, params: dict[str, Any]) -> bool:
    """SC2 final gate: confidence_score (combined when context is available, else tech) >= min_board_score."""
    min_board = float(params.get("general", {}).get("min_board_score", 65.0))
    return float(draft.confidence_score) >= min_board


def apply_context(
    draft: SignalDraft,
    data: dict[str, Any] | None,
    params: dict[str, Any],
    *,
    sector: str | None = None,
) -> SignalDraft:
    """
    B2: Applies sentiment (crypto) or fundamental (idx) context separately from technical evaluation.
    - [KRIPTO]: available iff funding_rate AND (oi_change_24h_pct OR long_short_ratio) are present.
    - [IDX]: available iff fundamental completeness_ratio >= 0.5.
    - When unavailable: confidence_score = tech_score, context_score = 50.0, context_available = False.
    """
    strat_cfg = params["strategies"][draft.strategy_type]
    if draft.market == "crypto":
        if is_crypto_context_available(data):
            sd = data or {}
            ctx_score, ctx_subs = score_crypto_sentiment(
                draft.direction,
                funding_rate=sd.get("funding_rate"),
                price_change_24h_pct=sd.get("price_change_24h_pct"),
                oi_change_24h_pct=sd.get("oi_change_24h_pct"),
                long_short_ratio=sd.get("long_short_ratio"),
                fear_greed_index=sd.get("fear_greed_index"),
                weights=params["scoring_weights"]["crypto_sentiment"],
            )
            ctx_avail = True
            combined = combine_scores(draft.tech_score, ctx_score, strat_cfg, draft.market)
        else:
            ctx_score = 50.0
            ctx_subs = {}
            ctx_avail = False
            combined = draft.tech_score
    else:
        f_score, completeness, f_subs = score_idx_fundamental(
            data or {},
            sector=sector,
            weights=params["scoring_weights"]["idx_fundamental"],
        )
        if completeness >= 0.5:
            ctx_score = f_score
            ctx_subs = f_subs
            ctx_avail = True
            combined = combine_scores(draft.tech_score, ctx_score, strat_cfg, draft.market)
        else:
            ctx_score = 50.0
            ctx_subs = f_subs
            ctx_avail = False
            combined = draft.tech_score

    rb = dict(draft.rule_breakdown)
    rb["context_available"] = ctx_avail
    rb["method_scores"] = {
        "technical": draft.tech_score,
        "context": ctx_score,
        "combined": combined,
    }
    rb["context_sub_scores"] = ctx_subs
    checks = [dict(c) for c in rb.get("checks", [])]
    ctx_group = "Sentimen" if draft.market == "crypto" else "Fundamental"
    for chk in checks:
        if chk.get("group") == ctx_group:
            chk["label"] = (
                f"Skor konteks {ctx_score}/100"
                if ctx_avail
                else "Konteks tidak tersedia (pakai teknikal)"
            )
            chk["passed"] = ctx_avail and ctx_score >= 60
    rb["checks"] = checks

    return replace(
        draft,
        confidence_score=combined,
        context_score=ctx_score,
        context_available=ctx_avail,
        rule_breakdown=rb,
    )
