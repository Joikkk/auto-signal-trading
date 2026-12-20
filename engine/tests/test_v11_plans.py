"""Unit tests for v1.1 Tahap B §6.4 trade plans (R1–R4) and I3 IDX cost-based SL."""
from __future__ import annotations

from engine.config_loader import load_strategy_params
from engine.indicators.sr_detector import SRZone
from engine.strategies.targets import build_trade_plan_v11, compute_idx_cost_pct


def test_r2_sl_out_of_bounds_rejected_not_clamped():
    params = load_strategy_params()
    # Intraday crypto sl_pct_max=3.0%. Close=100, zone_low=90 -> SL=89.5 -> 10.5% > 3.0% -> rejected!
    plan, meta = build_trade_plan_v11(
        market="crypto",
        direction="LONG",
        close_trigger=100.0,
        atr_exec=1.0,
        zone_low=90.0,
        zone_high=99.0,
        params=params,
        strategy_type="intraday",
        tick_size=0.01,
    )
    assert plan is None
    assert "sl_pct_out_of_bounds" in str(meta["reject_reason"])


def test_r3_dynamic_tp_headroom_and_blue_sky_cap():
    params = load_strategy_params()
    # Close=100, zone_low=98.5, ATR=1.0 -> SL=98.0 -> R=2.0 (2% in intraday [0.8, 3.0])
    # Resistance at 102.6 -> after front-run 0.25*1.0 = 102.35 -> headroom = 2.35/2.0 = 1.175R < 1.5R -> rejected
    res_close = SRZone(low=102.6, high=103.5, kind="RESISTANCE", touches=3, last_touch_idx=10, is_major=True)
    plan_rej, meta_rej = build_trade_plan_v11(
        market="crypto",
        direction="LONG",
        close_trigger=100.0,
        atr_exec=1.0,
        zone_low=98.5,
        zone_high=99.5,
        params=params,
        strategy_type="intraday",
        tick_size=0.01,
        opposing_sr_zones=[res_close],
    )
    assert plan_rej is None
    assert "r3_insufficient_headroom" in str(meta_rej["reject_reason"])

    # Blue sky (no opposing zones) -> headroom_known=False, TP1=1.5R (103), TP2=2.5R (105), TP3=4.0R (108)
    plan_sky, meta_sky = build_trade_plan_v11(
        market="crypto",
        direction="LONG",
        close_trigger=100.0,
        atr_exec=1.0,
        zone_low=98.5,
        zone_high=99.5,
        params=params,
        strategy_type="intraday",
        tick_size=0.01,
    )
    assert plan_sky is not None
    assert plan_sky.headroom_known is False
    assert abs(plan_sky.tp1 - 103.0) < 0.02
    assert abs(plan_sky.tp2 - 105.0) < 0.02
    assert abs(plan_sky.tp3 - 108.0) < 0.02
    assert meta_sky["rr_net"] < plan_sky.initial_rr  # fees deducted


def test_i3_idx_cost_based_min_sl():
    params = load_strategy_params()
    # Price 1000 -> tick=5 -> cost_pct = 0.15 + 0.25 + 2*1*5/1000*100 = 1.40% -> min SL = 3 * 1.40% = 4.20%
    cost = compute_idx_cost_pct(1000.0, params["fees"])
    assert abs(cost - 1.40) < 1e-6

    # SL 2% (980) at price 1000 -> rejected even though swing/breakout sl_pct_min is 1.0/3.0
    plan_rej, meta_rej = build_trade_plan_v11(
        market="idx",
        direction="LONG",
        close_trigger=1000.0,
        atr_exec=10.0,
        zone_low=985.0,
        zone_high=995.0,
        params=params,
        strategy_type="breakout",
    )
    assert plan_rej is None
    assert "sl_pct_out_of_bounds" in str(meta_rej["reject_reason"])

    # SL 5.0% (950) at price 1000 -> accepted for breakout (sl_pct_max=5.0%, rr_net=1.22 >= 1.15)
    plan_ok, meta_ok = build_trade_plan_v11(
        market="idx",
        direction="LONG",
        close_trigger=1000.0,
        atr_exec=10.0,
        zone_low=955.0,
        zone_high=995.0,
        params=params,
        strategy_type="breakout",
    )
    assert plan_ok is not None
    assert plan_ok.sl_distance_pct >= 4.2
    assert meta_ok["rr_net"] >= 1.15


def test_r4_after_tp1_management_variants():
    from engine.evaluation.simulator import simulate_signal_outcome
    from engine.providers.base import Candle

    # Fill at 100, SL=98 (R=2), TP1=103 (+1.5R), TP2=105, TP3=108
    # Bar 0 fills at 100 and hits TP1 (103.5)
    # Bar 1 dips to 99.5 (below BE=100, above minus_half_r=99.0 and initial SL=98.0), then Bar 2 hits TP3=108.5
    candles = [
        Candle(1000, 100.0, 103.5, 99.8, 103.0, 100.0),
        Candle(2000, 103.0, 103.0, 99.5, 101.0, 100.0),
        Candle(3000, 101.0, 108.5, 101.0, 108.0, 100.0),
    ]
    res_be = simulate_signal_outcome(
        market="crypto", direction="LONG", entry_min=99.5, entry_max=100.0,
        stop_loss=98.0, tp1=103.0, tp2=105.0, tp3=108.0,
        future_candles=candles, ttl_bars=3, max_hold_bars=10, apply_fees=False, after_tp1="breakeven",
    )
    assert res_be.outcome == "TP1_BE" and abs(res_be.gross_r - 0.5) < 1e-6

    res_half = simulate_signal_outcome(
        market="crypto", direction="LONG", entry_min=99.5, entry_max=100.0,
        stop_loss=98.0, tp1=103.0, tp2=105.0, tp3=108.0,
        future_candles=candles, ttl_bars=3, max_hold_bars=10, apply_fees=False, after_tp1="minus_half_r",
    )
    assert res_half.outcome == "TP3"

    res_none = simulate_signal_outcome(
        market="crypto", direction="LONG", entry_min=99.5, entry_max=100.0,
        stop_loss=98.0, tp1=103.0, tp2=105.0, tp3=108.0,
        future_candles=candles, ttl_bars=3, max_hold_bars=10, apply_fees=False, after_tp1="none",
    )
    assert res_none.outcome == "TP3"
