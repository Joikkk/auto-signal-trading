from __future__ import annotations

import pandas as pd
import pytest

from engine.backtest.cli import run_backtest_on_candles
from engine.config_loader import load_strategy_params
from engine.evaluation.simulator import simulate_signal_outcome, summarize_outcomes
from engine.indicators.candlestick_patterns import detect_candlestick_patterns
from engine.indicators.sr_detector import SRZone, detect_confirmed_pivots
from engine.providers.base import Candle
from engine.strategies.risk_manager import build_trade_plan, get_idx_tick_size, round_market_price
from engine.strategies.scorer import (
    combine_scores,
    score_crypto_sentiment,
    score_idx_fundamental,
    score_mtf,
)


def test_bei_fraksi_harga_and_conservative_rounding() -> None:
    assert get_idx_tick_size(150) == 1.0
    assert get_idx_tick_size(350) == 2.0
    assert get_idx_tick_size(1200) == 5.0
    assert get_idx_tick_size(3500) == 10.0
    assert get_idx_tick_size(9500) == 25.0

    # Conservative rounding
    assert round_market_price(9512, "idx", "up") == 9525.0
    assert round_market_price(9512, "idx", "down") == 9500.0
    assert round_market_price(143.13, "crypto", "down", tick_size=0.10) == 143.10
    assert round_market_price(143.13, "crypto", "up", tick_size=0.10) == 143.20


def test_risk_manager_worst_entry_rr_and_rejections() -> None:
    params = load_strategy_params()
    gen = params["general"]
    breakout_cfg = params["strategies"]["breakout"]  # SL bounds 1.0% - 5.0%

    # Valid LONG plan: close 100, ATR 1.0, swing low 97.5 -> raw SL = 97.0 (3.0% <= 5.0%)
    plan = build_trade_plan(
        market="crypto",
        direction="LONG",
        close_price=100.0,
        atr_value=1.0,
        swing_level=97.5,
        strategy_cfg=breakout_cfg,
        general_cfg=gen,
        tick_size=0.01,
    )
    assert plan is not None
    assert plan.entry_max == 100.0
    assert plan.entry_min == 99.75
    assert plan.stop_loss == 97.0
    assert plan.risk_r == pytest.approx(3.0)
    assert plan.tp1 == pytest.approx(104.5)  # 100 + 1.5 * 3.0
    assert plan.tp2 == pytest.approx(107.5)  # 100 + 2.5 * 3.0
    assert plan.tp3 == pytest.approx(112.0)  # 100 + 4.0 * 3.0
    assert plan.initial_rr >= 1.5

    # Reject if SL is outside strategy max bound (8% > 5.0% for breakout — never clamped!)
    rejected_sl = build_trade_plan(
        market="crypto",
        direction="LONG",
        close_price=100.0,
        atr_value=1.0,
        swing_level=92.5,
        strategy_cfg=breakout_cfg,
        general_cfg=gen,
        tick_size=0.01,
    )
    assert rejected_sl is None

    # Reject if opposing Major Resistance sits between E_max (100) and TP1 (104.5)
    blocking_res = SRZone(low=102.0, high=102.5, kind="RESISTANCE", touches=4, last_touch_idx=50, is_major=True)
    rejected_sr = build_trade_plan(
        market="crypto",
        direction="LONG",
        close_price=100.0,
        atr_value=1.0,
        swing_level=97.5,
        strategy_cfg=breakout_cfg,
        general_cfg=gen,
        major_zones=[blocking_res],
        tick_size=0.01,
    )
    assert rejected_sr is None

    # B1: IDX close 1000, swing low 955, ATR 20 -> SL 945, R=55, raw TP1 1082.5 -> 1080 (R:R ~1.455) accepted
    idx_plan = build_trade_plan(
        market="idx",
        direction="LONG",
        close_price=1000.0,
        atr_value=20.0,
        swing_level=955.0,
        strategy_cfg=params["strategies"]["swing"],
        general_cfg=gen,
        major_zones=[],
    )
    assert idx_plan is not None
    assert idx_plan.tp1 == 1080.0
    assert idx_plan.initial_rr == pytest.approx(1.455, abs=0.01)
    assert idx_plan.headroom_known is False

    # B3: Reject LONG if price (E_max=100) is inside Major Resistance [99.0, 101.0]
    inside_res = SRZone(low=99.0, high=101.0, kind="RESISTANCE", touches=4, last_touch_idx=50, is_major=True)
    rejected_inside_res = build_trade_plan(
        market="crypto",
        direction="LONG",
        close_price=100.0,
        atr_value=1.0,
        swing_level=97.5,
        strategy_cfg=breakout_cfg,
        general_cfg=gen,
        major_zones=[inside_res],
        tick_size=0.01,
    )
    assert rejected_inside_res is None

    # B3: Reject SHORT if price (E_min=100) is inside Major Support [99.0, 101.0]
    inside_sup = SRZone(low=99.0, high=101.0, kind="SUPPORT", touches=4, last_touch_idx=50, is_major=True)
    rejected_inside_sup = build_trade_plan(
        market="crypto",
        direction="SHORT",
        close_price=100.0,
        atr_value=1.0,
        swing_level=102.5,
        strategy_cfg=breakout_cfg,
        general_cfg=gen,
        major_zones=[inside_sup],
        tick_size=0.01,
    )
    assert rejected_inside_sup is None

    # B3: Clear opposing zone above TP1 sets headroom_known = True
    far_res = SRZone(low=115.0, high=116.0, kind="RESISTANCE", touches=4, last_touch_idx=50, is_major=True)
    plan_with_far_res = build_trade_plan(
        market="crypto",
        direction="LONG",
        close_price=100.0,
        atr_value=1.0,
        swing_level=97.5,
        strategy_cfg=breakout_cfg,
        general_cfg=gen,
        major_zones=[far_res],
        tick_size=0.01,
    )
    assert plan_with_far_res is not None
    assert plan_with_far_res.headroom_known is True


def test_anti_lookahead_pivot_confirmation() -> None:
    # Construct a clear V-bottom at index 10 with window_n = 5
    prices = [110 - abs(10 - i) * 2 for i in range(25)]
    # Invert so index 10 is the lowest point
    lows = [90 + abs(10 - i) * 2 for i in range(25)]
    df = pd.DataFrame(
        {
            "ts_ms": [i * 3600_000 for i in range(25)],
            "open": lows,
            "high": [p + 2 for p in lows],
            "low": lows,
            "close": [p + 1 for p in lows],
            "volume": [1000] * 25,
        }
    )
    # At len=15 (bars 0..14), only 4 bars after index 10 have closed -> pivot MUST NOT be visible
    pivots_before = detect_confirmed_pivots(df.iloc[:15], window_n=5)
    assert not any(p.index == 10 and p.kind == "LOW" for p in pivots_before)

    # At len=16 (bars 0..15), 5 bars after index 10 have closed -> pivot IS confirmed
    pivots_after = detect_confirmed_pivots(df.iloc[:16], window_n=5)
    assert any(p.index == 10 and p.kind == "LOW" for p in pivots_after)


def test_candlestick_patterns_engulfing_and_marubozu() -> None:
    df = pd.DataFrame(
        {
            "ts_ms": [1, 2, 3],
            "open": [105.0, 102.0, 99.5],
            "high": [106.0, 102.5, 104.0],
            "low": [101.0, 99.5, 99.4],
            "close": [102.0, 100.0, 103.9],
            "volume": [100, 100, 200],
            "atr_14": [2.0, 2.0, 2.0],
        }
    )
    names = {m.name for m in detect_candlestick_patterns(df)}
    assert "Bullish Engulfing" in names
    assert "Bullish Marubozu" in names

    # B5: tiny Marubozu (body = 0.2 ATR < 0.5 ATR) and tiny Engulfing (< 0.3 ATR) must be rejected
    tiny_df = pd.DataFrame(
        {
            "ts_ms": [1, 2, 3],
            "open": [101.0, 100.2, 99.95],
            "high": [101.5, 100.3, 100.35],
            "low": [99.8, 99.9, 99.95],
            "close": [100.2, 100.0, 100.35],  # body = 0.40 on ATR = 2.0 -> 0.20 ATR
            "volume": [100, 100, 200],
            "atr_14": [2.0, 2.0, 2.0],
        }
    )
    tiny_names = {m.name for m in detect_candlestick_patterns(tiny_df)}
    assert "Bullish Marubozu" not in tiny_names
    assert "Bullish Engulfing" not in tiny_names

    # B5: Hammer STRONG only when at_sr_zone AND after opposite (downward) move
    hammer_after_up = pd.DataFrame(
        {
            "ts_ms": [1, 2, 3],
            "open": [100.0, 101.0, 103.0],
            "high": [101.5, 103.5, 103.2],
            "low": [99.5, 100.8, 100.0],
            "close": [101.0, 103.0, 103.1],
            "volume": [100, 100, 100],
            "atr_14": [2.0, 2.0, 2.0],
        }
    )
    h_up = [m for m in detect_candlestick_patterns(hammer_after_up, at_sr_zone=True) if m.name == "Hammer / Pin Bar"]
    assert h_up and h_up[0].strength == "WEAK"

    hammer_after_down = pd.DataFrame(
        {
            "ts_ms": [1, 2, 3],
            "open": [105.0, 103.0, 101.0],
            "high": [105.5, 103.2, 101.2],
            "low": [102.5, 100.8, 98.0],
            "close": [103.0, 101.0, 101.1],
            "volume": [100, 100, 100],
            "atr_14": [2.0, 2.0, 2.0],
        }
    )
    h_down = [m for m in detect_candlestick_patterns(hammer_after_down, at_sr_zone=True) if m.name == "Hammer / Pin Bar"]
    assert h_down and h_down[0].strength == "STRONG"


def test_scoring_rubrics_and_idx_banking_der_exemption() -> None:
    # MTF opposite bias caps at 30 unless major SR reversal
    assert score_mtf("LONG", "DOWN", "UP", "UP", is_major_sr_reversal=False) == 30.0
    assert score_mtf("LONG", "DOWN", "UP", "UP", is_major_sr_reversal=True) == 60.0

    # Crypto sentiment null-safe normalization (only Fear & Greed = 45 -> score 100)
    s_score, _ = score_crypto_sentiment("LONG", fear_greed_index=45)
    assert s_score == 100.0

    # IDX fundamental: banking sector ignores high DER (e.g. 5.5) and expects 7 metrics
    bank_metrics = {
        "per": 14.0,
        "pbv": 1.8,
        "roe_pct": 18.0,
        "npm_pct": 25.0,
        "eps_growth_yoy_pct": 15.0,
        "revenue_growth_yoy_pct": 12.0,
        "der": 6.5,
        "dividend_yield_pct": 4.5,
    }
    f_bank, comp_bank, _ = score_idx_fundamental(bank_metrics, sector="Financial Services / Bank")
    f_nonbank, comp_nonbank, _ = score_idx_fundamental(bank_metrics, sector="Consumer Cyclical")
    assert comp_bank == 1.0
    assert comp_nonbank == 1.0
    assert f_bank > f_nonbank  # Bank not penalized for DER=6.5

    params = load_strategy_params()
    assert combine_scores(80.0, 60.0, params["strategies"]["swing"], "idx") == 72.0


def test_b2_context_available_and_apply_context() -> None:
    from engine.strategies.multi_strategy import SignalDraft, apply_context
    from engine.strategies.risk_manager import TradePlan
    from engine.strategies.scorer import is_crypto_context_available

    params = load_strategy_params()
    dummy_plan = TradePlan(
        signal_close_price=100.0,
        entry_min=99.5,
        entry_max=100.0,
        stop_loss=97.0,
        tp1=104.5,
        tp2=107.5,
        tp3=112.0,
        risk_r=3.0,
        initial_rr=1.5,
        sl_distance_pct=3.0,
        headroom_r=5.0,
    )

    crypto_draft = SignalDraft(
        market="crypto",
        symbol="BTCUSDT",
        strategy_type="swing",
        direction="LONG",
        timeframe="4H",
        strategy_version=params["strategy_version"],
        is_delayed_beta=False,
        confidence_score=78.0,
        tech_score=78.0,
        context_score=50.0,
        plan=dummy_plan,
        candle_ts_ms=1700000000000,
        rule_breakdown={"checks": [{"group": "Sentimen", "label": "old", "passed": False}]},
        chart_overlays={},
        context_available=False,
    )

    # Crypto without derivatives (only Fear & Greed) -> unavailable, combined == tech
    assert not is_crypto_context_available({"fear_greed_index": 55})
    assert not is_crypto_context_available({"funding_rate": 0.0001})
    no_deriv = apply_context(crypto_draft, {"fear_greed_index": 55}, params)
    assert no_deriv.context_available is False
    assert no_deriv.context_score == 50.0
    assert no_deriv.confidence_score == 78.0

    # Crypto with funding + long_short_ratio -> available, combined uses weighted score
    with_deriv_data = {
        "funding_rate": -0.0001,
        "long_short_ratio": 0.9,
        "fear_greed_index": 45,
    }
    assert is_crypto_context_available(with_deriv_data)
    with_deriv = apply_context(crypto_draft, with_deriv_data, params)
    assert with_deriv.context_available is True
    assert with_deriv.confidence_score == combine_scores(
        78.0, with_deriv.context_score, params["strategies"]["swing"], "crypto"
    )

    # IDX with completeness < 0.5 -> unavailable, combined == tech
    idx_draft = SignalDraft(
        market="idx",
        symbol="BBCA.JK",
        strategy_type="swing",
        direction="LONG",
        timeframe="1D",
        strategy_version=params["strategy_version"],
        is_delayed_beta=False,
        confidence_score=74.0,
        tech_score=74.0,
        context_score=50.0,
        plan=dummy_plan,
        candle_ts_ms=1700000000000,
        rule_breakdown={"checks": [{"group": "Fundamental", "label": "old", "passed": False}]},
        chart_overlays={},
        context_available=False,
    )
    sparse_idx = apply_context(idx_draft, {"per": 12.0, "pbv": 1.5}, params, sector="Consumer Cyclical")
    assert sparse_idx.context_available is False
    assert sparse_idx.context_score == 50.0
    assert sparse_idx.confidence_score == 74.0


def test_evaluation_simulator_golden_table_5_7() -> None:
    """
    Verifies exact PRD v1.1 Section 5.7 Table outcomes (fill at E_max=100, SL=98 -> R=2,
    TP1=103 (+1.5R), TP2=105 (+2.5R), TP3=108 (+4.0R), before fees):
      SL = -1.00R | TP1_BE = +0.50R | TP2_BE = +1.3333R | TP3 = +2.6667R
    """
    base = dict(
        market="crypto",
        direction="LONG",
        entry_min=99.5,
        entry_max=100.0,
        stop_loss=98.0,
        tp1=103.0,
        tp2=105.0,
        tp3=108.0,
        ttl_bars=3,
        max_hold_bars=10,
        apply_fees=False,
    )

    # 1. SL hit directly -> -1.00R
    out_sl = simulate_signal_outcome(
        **base,
        future_candles=[
            Candle(1, 100.0, 101.0, 99.5, 100.5, 100),
            Candle(2, 100.5, 100.8, 97.9, 98.2, 100),
        ],
    )
    assert out_sl.outcome == "SL"
    assert out_sl.gross_r == pytest.approx(-1.0)

    # 2. TP1 hit then back to fill (BE) -> +0.50R
    out_tp1 = simulate_signal_outcome(
        **base,
        future_candles=[
            Candle(1, 100.0, 103.2, 99.8, 102.8, 100),
            Candle(2, 102.8, 103.0, 99.9, 100.1, 100),
        ],
    )
    assert out_tp1.outcome == "TP1_BE"
    assert out_tp1.gross_r == pytest.approx(0.50, abs=1e-3)

    # 3. TP1 -> TP2 -> back to BE -> +1.3333R
    out_tp2 = simulate_signal_outcome(
        **base,
        future_candles=[
            Candle(1, 100.0, 103.2, 99.8, 103.0, 100),
            Candle(2, 103.0, 105.2, 102.5, 104.8, 100),
            Candle(3, 104.8, 104.9, 99.8, 100.2, 100),
        ],
    )
    assert out_tp2.outcome == "TP2_BE"
    assert out_tp2.gross_r == pytest.approx(1.3333, abs=1e-3)

    # 4. TP1 -> TP2 -> TP3 -> +2.6667R
    out_tp3 = simulate_signal_outcome(
        **base,
        future_candles=[
            Candle(1, 100.0, 103.2, 99.8, 103.0, 100),
            Candle(2, 103.0, 105.2, 102.5, 105.0, 100),
            Candle(3, 105.0, 108.5, 104.5, 108.1, 100),
        ],
    )
    assert out_tp3.outcome == "TP3"
    assert out_tp3.gross_r == pytest.approx(2.6667, abs=1e-3)

    # 5. Same-candle SL + TP1 -> conservative SL first
    out_same = simulate_signal_outcome(
        **base,
        future_candles=[
            Candle(1, 100.0, 104.0, 97.5, 102.0, 100),
        ],
    )
    assert out_same.outcome == "SL"

    # 6. MISSED before fill -> NO_FILL
    out_miss = simulate_signal_outcome(
        **base,
        future_candles=[
            Candle(1, 100.5, 102.0, 100.4, 101.8, 100),  # > 101.35 missed level
        ],
    )
    assert out_miss.outcome == "NO_FILL"

    # 7. Fees subtracted cleanly (normalized by R_plan = 2.0)
    out_fees = simulate_signal_outcome(
        **{**base, "apply_fees": True},
        future_candles=[
            Candle(1, 100.0, 103.2, 99.8, 103.0, 100),
            Candle(2, 103.0, 105.2, 102.5, 105.0, 100),
            Candle(3, 105.0, 108.5, 104.5, 108.1, 100),
        ],
    )
    assert out_fees.r_plan == pytest.approx(2.0)
    assert out_fees.lowest_r_reached == pytest.approx(-0.1, abs=1e-3)
    assert out_fees.fees_r > 0
    assert out_fees.realized_r == pytest.approx(out_fees.gross_r - out_fees.fees_r, abs=1e-4)

    # 8. M3: Gap-down fill inside zone near SL (fill=99.0, SL=98.0, R_plan=2.0) -> R stays bounded
    out_gap_sl = simulate_signal_outcome(
        **base,
        future_candles=[
            Candle(1, 99.0, 99.6, 98.5, 99.2, 100),
            Candle(2, 99.2, 99.3, 97.8, 98.1, 100),
        ],
    )
    assert out_gap_sl.outcome == "SL"
    assert out_gap_sl.r_plan == pytest.approx(2.0)
    assert out_gap_sl.gross_r == pytest.approx(-0.50, abs=1e-3)  # (98 - 99) / 2.0
    assert out_gap_sl.lowest_r_reached == pytest.approx(-0.60, abs=1e-3)  # (97.8 - 99) / 2.0

    summary = summarize_outcomes([out_sl, out_tp1, out_tp2, out_tp3, out_miss])
    assert summary["total_signals"] == 5
    assert summary["filled_signals"] == 4
    assert summary["win_rate_pct"] == 75.0


def test_backtest_cli_runs_deterministically_on_synthetic_series() -> None:
    params = load_strategy_params()
    candles: list[Candle] = []
    price = 100.0
    for i in range(90):
        # Consolidation then clean breakout with volume surge
        if i < 60:
            price = 100.0 + (1.0 if i % 2 == 0 else -1.0)
            vol = 1000.0
            o, h, l, c = price - 0.5, price + 1.0, price - 1.0, price + 0.3
        elif i == 60:
            o, h, l, c = 101.0, 103.6, 100.9, 103.5
            vol = 3000.0
        else:
            price = 103.5 + (i - 60) * 0.4
            o, h, l, c = price - 0.2, price + 0.6, price - 0.4, price + 0.3
            vol = 1200.0
        candles.append(Candle(ts_ms=1700000000000 + i * 3600_000, open=o, high=h, low=l, close=c, volume=vol))

    results, summary = run_backtest_on_candles(
        market="crypto",
        symbol="SYNTHUSDT",
        strategy_type="breakout",
        candles=candles,
        params=params,
        mode="technical",
        tick_size=0.01,
    )
    assert isinstance(summary["total_signals"], int)
    assert len(results) == summary["total_signals"]
