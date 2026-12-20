from __future__ import annotations

from typing import Any


def score_mtf(
    direction: str,
    bias_trend: str,
    confirm_trend: str,
    exec_trend: str,
    is_major_sr_reversal: bool = False,
) -> float:
    """PRD v1.1 Lampiran A.3 — S_MTF."""
    aligned = "UP" if direction == "LONG" else "DOWN"
    opposite = "DOWN" if direction == "LONG" else "UP"

    pts_bias = 40.0 if bias_trend == aligned else (20.0 if bias_trend == "NEUTRAL" else 0.0)
    pts_conf = 35.0 if confirm_trend == aligned else (17.0 if confirm_trend == "NEUTRAL" else 0.0)
    pts_exec = 25.0 if exec_trend == aligned else (12.0 if exec_trend == "NEUTRAL" else 0.0)
    total = pts_bias + pts_conf + pts_exec

    if bias_trend == opposite and not is_major_sr_reversal:
        total = min(total, 30.0)
    return min(100.0, total)


def score_sr_structure(
    at_supporting_or_breakout_zone: bool,
    within_1_atr_of_zone: bool,
    headroom_r: float,
    zone_touches: int,
) -> float:
    """PRD v1.1 Lampiran A.3 — S_SR_Structure."""
    pos_pts = 40.0 if at_supporting_or_breakout_zone else (25.0 if within_1_atr_of_zone else 0.0)
    headroom_pts = 40.0 if headroom_r >= 2.5 else (25.0 if headroom_r >= 1.5 else 0.0)
    touch_pts = 20.0 if zone_touches >= 3 else (10.0 if zone_touches == 2 else 0.0)
    return min(100.0, pos_pts + headroom_pts + touch_pts)


def score_momentum(
    direction: str,
    rsi_now: float,
    rsi_prev: float,
    macd_hist_now: float,
    macd_hist_prev: float,
    adx_now: float,
    adx_prev: float,
    is_box_breakout: bool = False,
    has_divergence: bool = False,
) -> float:
    """PRD v1.1 Lampiran A.3 — S_Momentum."""
    if direction == "LONG":
        rsi_rising = rsi_now > rsi_prev
        if (45 <= rsi_now <= 65 and rsi_rising) or (rsi_prev < 35 and rsi_rising):
            rsi_pts = 35.0
        elif 65 < rsi_now <= 75:
            rsi_pts = 15.0
        else:
            rsi_pts = 0.0
        macd_aligned = macd_hist_now > 0
        macd_strengthening = macd_hist_now > macd_hist_prev
        macd_weakening_opp = macd_hist_now <= 0 and macd_hist_now > macd_hist_prev
    else:
        rsi_falling = rsi_now < rsi_prev
        if (35 <= rsi_now <= 55 and rsi_falling) or (rsi_prev > 65 and rsi_falling):
            rsi_pts = 35.0
        elif 25 <= rsi_now < 35:
            rsi_pts = 15.0
        else:
            rsi_pts = 0.0
        macd_aligned = macd_hist_now < 0
        macd_strengthening = macd_hist_now < macd_hist_prev
        macd_weakening_opp = macd_hist_now >= 0 and macd_hist_now < macd_hist_prev

    if macd_aligned and macd_strengthening:
        macd_pts = 35.0
    elif macd_aligned:
        macd_pts = 20.0
    elif macd_weakening_opp:
        macd_pts = 15.0
    else:
        macd_pts = 0.0

    if adx_now >= 25:
        adx_pts = 30.0
    elif adx_now >= 20:
        adx_pts = 15.0
    elif is_box_breakout and adx_now > adx_prev:
        adx_pts = 20.0
    else:
        adx_pts = 0.0

    div_pts = 15.0 if has_divergence else 0.0
    return min(100.0, rsi_pts + macd_pts + adx_pts + div_pts)


def score_pattern(candle_strength: str | None, has_chart_pattern: bool) -> float:
    """PRD v1.1 Lampiran A.3 — S_Pattern."""
    c_pts = 60.0 if candle_strength == "STRONG" else (30.0 if candle_strength == "WEAK" else 0.0)
    p_pts = 40.0 if has_chart_pattern else 0.0
    return min(100.0, c_pts + p_pts)


def score_volume(vol_ratio: float, obv_slope_aligned: bool) -> float:
    """PRD v1.1 Lampiran A.3 — S_Volume."""
    if vol_ratio >= 2.0:
        v_pts = 70.0
    elif vol_ratio >= 1.5:
        v_pts = 50.0
    elif vol_ratio >= 1.2:
        v_pts = 30.0
    else:
        v_pts = 0.0
    return min(100.0, v_pts + (30.0 if obv_slope_aligned else 0.0))


def compute_technical_score(
    sub_scores: dict[str, float], weights: dict[str, float]
) -> float:
    total = (
        weights["mtf"] * sub_scores["mtf"]
        + weights["sr_structure"] * sub_scores["sr_structure"]
        + weights["momentum"] * sub_scores["momentum"]
        + weights["pattern"] * sub_scores["pattern"]
        + weights["volume"] * sub_scores["volume"]
    )
    return round(total, 2)


def is_crypto_context_available(data: dict[str, Any] | None) -> bool:
    """B2: Crypto context requires funding_rate AND (oi_change_24h_pct OR long_short_ratio)."""
    if not data:
        return False
    has_funding = data.get("funding_rate") is not None
    has_oi_or_ls = (data.get("oi_change_24h_pct") is not None) or (
        data.get("long_short_ratio") is not None
    )
    return has_funding and has_oi_or_ls


def score_crypto_sentiment(
    direction: str,
    *,
    funding_rate: float | None = None,
    price_change_24h_pct: float | None = None,
    oi_change_24h_pct: float | None = None,
    long_short_ratio: float | None = None,
    fear_greed_index: int | None = None,
    weights: dict[str, float] | None = None,
) -> tuple[float, dict[str, float | None]]:
    """PRD v1.1 Lampiran A.4 — Crypto Sentiment Score (null-safe weight normalization)."""
    w = weights or {"funding": 0.35, "oi_flow": 0.30, "long_short": 0.20, "fear_greed": 0.15}
    subs: dict[str, float | None] = {
        "funding": None,
        "oi_flow": None,
        "long_short": None,
        "fear_greed": None,
    }

    if funding_rate is not None:
        fr_pct = funding_rate * 100.0  # convert 0.0001 -> 0.01%
        if direction == "LONG":
            if -0.03 <= fr_pct <= 0.01:
                subs["funding"] = 100.0
            elif 0.01 < fr_pct <= 0.03:
                subs["funding"] = 70.0
            elif 0.03 < fr_pct <= 0.08:
                subs["funding"] = 40.0
            elif fr_pct > 0.08:
                subs["funding"] = 0.0
            else:
                subs["funding"] = 80.0
        else:
            if -0.01 <= fr_pct <= 0.03:
                subs["funding"] = 100.0
            elif -0.03 <= fr_pct < -0.01:
                subs["funding"] = 70.0
            elif -0.08 <= fr_pct < -0.03:
                subs["funding"] = 40.0
            elif fr_pct < -0.08:
                subs["funding"] = 0.0
            else:
                subs["funding"] = 80.0

    if price_change_24h_pct is not None and oi_change_24h_pct is not None:
        p_state = "UP" if price_change_24h_pct > 1.0 else ("DOWN" if price_change_24h_pct < -1.0 else "FLAT")
        oi_up = oi_change_24h_pct > 0
        if direction == "LONG":
            if p_state == "UP" and oi_up:
                subs["oi_flow"] = 100.0
            elif p_state == "FLAT" and oi_up:
                subs["oi_flow"] = 50.0
            elif p_state == "UP" and not oi_up:
                subs["oi_flow"] = 40.0
            elif p_state == "DOWN" and oi_up:
                subs["oi_flow"] = 0.0
            else:
                subs["oi_flow"] = 50.0
        else:
            if p_state == "DOWN" and oi_up:
                subs["oi_flow"] = 100.0
            elif p_state == "FLAT" and oi_up:
                subs["oi_flow"] = 50.0
            elif p_state == "DOWN" and not oi_up:
                subs["oi_flow"] = 40.0
            elif p_state == "UP" and oi_up:
                subs["oi_flow"] = 0.0
            else:
                subs["oi_flow"] = 50.0

    if long_short_ratio is not None:
        ls = long_short_ratio
        if direction == "LONG":
            subs["long_short"] = 100.0 if ls < 1.0 else (70.0 if ls <= 1.5 else (40.0 if ls <= 2.5 else 10.0))
        else:
            subs["long_short"] = 100.0 if ls > 2.5 else (70.0 if ls >= 1.5 else (40.0 if ls >= 1.0 else 10.0))

    if fear_greed_index is not None:
        fg = fear_greed_index
        if direction == "LONG":
            subs["fear_greed"] = 100.0 if 20 <= fg <= 60 else (80.0 if fg < 20 else (50.0 if fg <= 75 else 20.0))
        else:
            subs["fear_greed"] = 100.0 if 40 <= fg <= 80 else (80.0 if fg > 80 else (50.0 if fg >= 25 else 20.0))

    avail_weight = sum(w[k] for k, v in subs.items() if v is not None)
    if avail_weight <= 0:
        return 50.0, subs
    score = sum((w[k] / avail_weight) * float(v) for k, v in subs.items() if v is not None)
    return round(score, 2), subs


def score_idx_fundamental(
    metrics: dict[str, Any],
    sector: str | None = None,
    weights: dict[str, float] | None = None,
) -> tuple[float, float, dict[str, Any]]:
    """
    PRD v1.1 Lampiran A.5 — IDX Fundamental Score.
    Returns (score, completeness_ratio, sub_scores_dict).
    Banking/Financial sector exempts DER penalty.
    """
    w = weights or {"valuation": 0.30, "profitability": 0.30, "growth": 0.20, "health_div": 0.20}
    is_bank = bool(sector and any(k in sector.lower() for k in ("bank", "financial")))

    def _avg(vals: list[float | None]) -> float | None:
        present = [v for v in vals if v is not None]
        return sum(present) / len(present) if present else None

    per = metrics.get("per")
    pbv = metrics.get("pbv")
    roe = metrics.get("roe_pct")
    npm = metrics.get("npm_pct")
    eps_g = metrics.get("eps_growth_yoy_pct")
    rev_g = metrics.get("revenue_growth_yoy_pct")
    der = None if is_bank else metrics.get("der")
    div = metrics.get("dividend_yield_pct")

    s_per = None if per is None else (100.0 if 0 < per <= 15 else (60.0 if 15 < per <= 25 else (25.0 if per > 25 else 0.0)))
    s_pbv = None if pbv is None else (100.0 if pbv <= 2.0 else (50.0 if pbv <= 4.0 else 20.0))
    s_roe = None if roe is None else (100.0 if roe >= 12 else (60.0 if roe >= 8 else (30.0 if roe >= 0 else 0.0)))
    s_npm = None if npm is None else (100.0 if npm >= 15 else (70.0 if npm >= 8 else (40.0 if npm >= 0 else 0.0)))
    s_eps = None if eps_g is None else (100.0 if eps_g >= 20 else (80.0 if eps_g >= 10 else (50.0 if eps_g >= 0 else 10.0)))
    s_rev = None if rev_g is None else (100.0 if rev_g >= 15 else (70.0 if rev_g >= 5 else (40.0 if rev_g >= 0 else 10.0)))
    s_der = None if der is None else (100.0 if der <= 1.0 else (50.0 if der <= 2.0 else 10.0))
    s_div = None if div is None else (100.0 if div >= 4 else (70.0 if div >= 2 else (40.0 if div > 0 else 20.0)))

    total_expected = 7 if is_bank else 8
    raw_items = [s_per, s_pbv, s_roe, s_npm, s_eps, s_rev, s_div] + ([] if is_bank else [s_der])
    present_count = sum(1 for x in raw_items if x is not None)
    completeness = round(present_count / total_expected, 3)

    groups: dict[str, float | None] = {
        "valuation": _avg([s_per, s_pbv]),
        "profitability": _avg([s_roe, s_npm]),
        "growth": _avg([s_eps, s_rev]),
        "health_div": _avg([s_der, s_div]),
    }
    avail_w = sum(w[k] for k, v in groups.items() if v is not None)
    if avail_w <= 0:
        final_score = 50.0
    else:
        final_score = round(
            sum((w[k] / avail_w) * float(v) for k, v in groups.items() if v is not None), 2
        )

    return final_score, completeness, {**groups, "completeness": f"{present_count}/{total_expected}"}


def combine_scores(
    tech_score: float,
    context_score: float,
    strategy_cfg: dict[str, Any],
    market: str,
) -> float:
    w_tech, w_ctx = strategy_cfg["combined_weights"][market]
    return round(float(w_tech) * tech_score + float(w_ctx) * context_score, 2)
