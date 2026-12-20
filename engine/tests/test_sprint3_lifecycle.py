from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from engine.evaluation.forward_test import step_forward_test
from engine.evaluation.trade_monitor import evaluate_active_trade
from engine.evaluation.validity import add_idx_trading_days, evaluate_signal_validity

WIB = ZoneInfo("Asia/Jakarta")


def test_validity_golden_sol_usdt_section_6_2() -> None:
    """
    Golden test using exact PRD v1.1 Section 6.2 numbers:
    SOL/USDT LONG: E_min=142.20, E_max=143.10, SL=139.40 (R=3.70), TP1=148.65 (1.5R).
    M = 143.10 + 0.45 * (148.65 - 143.10) = 145.5975.
    Near-SL threshold = 139.40 + 0.35 * (142.20 - 139.40) = 140.38.
    """
    now = datetime(2026, 12, 19, 14, 5, tzinfo=timezone.utc)
    exp = now + timedelta(hours=4)
    common = dict(
        direction="LONG",
        entry_min=142.20,
        entry_max=143.10,
        stop_loss=139.40,
        tp1=148.65,
        now=now,
        expires_at=exp,
    )

    # IDEAL across entire Entry Zone with Live R:R >= 1.5
    for px in (142.20, 142.65, 143.10):
        res = evaluate_signal_validity(**common, current_price=px, candle_high=px, candle_low=px)
        assert res.status == "IDEAL"
        assert res.live_rr >= 1.5
        assert res.near_sl_warning is False

    # Near SL warning: DB status stays IDEAL, flag True
    near_sl = evaluate_signal_validity(**common, current_price=140.10, candle_high=140.50, candle_low=140.00)
    assert near_sl.status == "IDEAL"
    assert near_sl.near_sl_warning is True

    # LATE / CHASING between E_max (143.10) and M (145.5975)
    late = evaluate_signal_validity(**common, current_price=144.20, candle_high=144.30, candle_low=143.50)
    assert late.status == "LATE"
    assert late.price_deviation_pct > 0
    assert late.live_rr < 1.5

    # MISSED via candle high wick >= 145.5975
    missed = evaluate_signal_validity(**common, current_price=144.00, candle_high=145.65, candle_low=143.50)
    assert missed.status == "MISSED"

    # INVALIDATED via candle low wick <= 139.40
    inv = evaluate_signal_validity(**common, current_price=142.50, candle_high=143.00, candle_low=139.40)
    assert inv.status == "INVALIDATED"

    # EXPIRED when now > expires_at
    expired = evaluate_signal_validity(
        **{**common, "now": exp + timedelta(seconds=1)},
        current_price=142.50,
        candle_high=142.80,
        candle_low=142.20,
    )
    assert expired.status == "EXPIRED"


def test_idx_trading_days_skips_weekends_and_holidays() -> None:
    # Friday 2026-12-18 + 1 trading day, with Monday 2026-12-21 as holiday -> Tuesday 2026-12-22
    fri = datetime(2026, 12, 18, 17, 15, tzinfo=WIB)
    next_day = add_idx_trading_days(fri, 1, holiday_dates={"2026-12-21"})
    assert next_day.strftime("%Y-%m-%d") == "2026-12-22"


def test_active_trade_monitor_tp_sl_and_reversal_warning() -> None:
    trade = {
        "market": "idx",
        "direction": "LONG",
        "status": "OPEN",
        "actual_entry_price": 1000.0,
        "locked_sl": 960.0,
        "locked_tp1": 1060.0,
        "locked_tp2": 1100.0,
        "locked_tp3": 1160.0,
    }
    # TP1 hit -> stays running (HIT_TP1), Exit Warning attached without altering locked numbers
    u1 = evaluate_active_trade(
        trade,
        candle_high=1065.0,
        candle_low=995.0,
        candle_close=1055.0,
        idx_bearish_at_resistance=True,
    )
    assert u1.new_status == "HIT_TP1"
    assert u1.close_price is None
    assert u1.has_reversal_warning is True
    assert "Exit Warning" in (u1.reversal_note or "")

    # Same-candle SL + TP3 -> conservative SL wins
    u_sl = evaluate_active_trade(trade, candle_high=1170.0, candle_low=955.0, candle_close=1000.0)
    assert u_sl.new_status == "HIT_SL"
    assert u_sl.close_price == 960.0
    assert u_sl.realized_pnl_pct == pytest.approx(-4.0)


def test_incremental_forward_test_matches_section_5_7() -> None:
    now = datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc)
    signal = {
        "market": "crypto",
        "direction": "LONG",
        "entry_min": 99.5,
        "entry_max": 100.0,
        "stop_loss": 98.0,
        "tp1": 103.0,
        "tp2": 105.0,
        "tp3": 108.0,
        "expires_at": (now + timedelta(hours=4)).isoformat(),
    }
    perf = {
        "outcome": "PENDING",
        "max_hold_until": (now + timedelta(days=5)).isoformat(),
        "highest_r_reached": 0.0,
    }

    # Step 1: Fill at 100.0 (R_plan = 2.0)
    u1 = step_forward_test(signal, perf, candle_open=100.0, candle_high=101.0, candle_low=99.8, candle_close=100.5, now=now)
    assert u1 is not None and u1["outcome"] == "OPEN" and u1["fill_price"] == 100.0
    assert u1["r_plan"] == pytest.approx(2.0)
    assert u1["lowest_r_reached"] == pytest.approx(0.0)
    perf.update(u1)

    # Step 2: Dip to 99.4 (MAE = -0.30R) then hit TP1 (103.0)
    u2 = step_forward_test(signal, perf, candle_open=100.5, candle_high=103.2, candle_low=99.4, candle_close=102.8, now=now + timedelta(minutes=15))
    assert u2 is not None and "tp1_hit_at" in u2
    assert u2["lowest_r_reached"] == pytest.approx(-0.30, abs=1e-3)
    perf.update(u2)

    # Step 3: Return to break-even (100.0) -> TP1_BE (+0.50R gross minus fees, normalized by R_plan=2.0)
    u3 = step_forward_test(signal, perf, candle_open=102.8, candle_high=102.9, candle_low=99.9, candle_close=100.1, now=now + timedelta(minutes=30))
    assert u3 is not None
    assert u3["outcome"] == "TP1_BE"
    assert u3["r_plan"] == pytest.approx(2.0)
    assert u3["lowest_r_reached"] == pytest.approx(-0.30, abs=1e-3)
    assert u3["gross_r"] == pytest.approx(0.50, abs=1e-3)
    assert u3["realized_r"] == pytest.approx(u3["gross_r"] - u3["fees_r"], abs=1e-4)

    # Step 4 (M3): Gap-down fill near SL (fill=98.2, SL=98.0, R_plan=2.0) -> SL loss is -0.10R, not -1.0R
    perf_gap = {"outcome": "OPEN", "fill_price": 98.2, "highest_r_reached": 0.0, "lowest_r_reached": 0.0}
    u_gap = step_forward_test(signal, perf_gap, candle_open=98.2, candle_high=98.3, candle_low=97.9, candle_close=98.0, now=now + timedelta(minutes=45))
    assert u_gap is not None and u_gap["outcome"] == "SL"
    assert u_gap["gross_r"] == pytest.approx(-0.10, abs=1e-3)
    assert u_gap["lowest_r_reached"] == pytest.approx(-0.15, abs=1e-3)


def test_forward_test_timeout_closes_at_max_hold() -> None:
    from engine.evaluation.simulator import simulate_signal_outcome
    from engine.providers.base import Candle

    now = datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc)
    max_hold = now + timedelta(hours=24)
    for market in ("crypto", "idx"):
        signal = {
            "market": market,
            "direction": "LONG",
            "entry_min": 99.5,
            "entry_max": 100.0,
            "stop_loss": 98.0,
            "tp1": 103.0,
            "tp2": 105.0,
            "tp3": 108.0,
            "expires_at": (now + timedelta(hours=4)).isoformat(),
        }
        perf = {
            "outcome": "OPEN",
            "fill_price": 100.0,
            "max_hold_until": max_hold.isoformat(),
            "highest_r_reached": 0.0,
        }
        # Before max_hold_until -> stays OPEN
        u_before = step_forward_test(
            signal,
            perf,
            candle_open=100.2,
            candle_high=101.0,
            candle_low=99.5,
            candle_close=100.5,
            now=max_hold - timedelta(minutes=5),
        )
        assert u_before is None or u_before.get("outcome") is None

        # At/after max_hold_until -> closes as TIMEOUT at candle_close (101.0 = +0.5R gross)
        u_timeout = step_forward_test(
            signal,
            perf,
            candle_open=100.5,
            candle_high=101.2,
            candle_low=100.0,
            candle_close=101.0,
            now=max_hold,
        )
        assert u_timeout is not None
        assert u_timeout["outcome"] == "TIMEOUT"
        assert u_timeout["gross_r"] == pytest.approx(0.50, abs=1e-3)
        assert u_timeout["realized_r"] == pytest.approx(u_timeout["gross_r"] - u_timeout["fees_r"], abs=1e-4)

    # Simulator TIMEOUT after max_hold_bars
    sim_out = simulate_signal_outcome(
        market="crypto",
        direction="LONG",
        entry_min=99.5,
        entry_max=100.0,
        stop_loss=98.0,
        tp1=103.0,
        tp2=105.0,
        tp3=108.0,
        future_candles=[
            Candle(1, 100.0, 101.0, 99.6, 100.5, 100),
            Candle(2, 100.5, 101.2, 99.8, 101.0, 100),
            Candle(3, 101.0, 109.0, 100.5, 108.5, 100),  # beyond max_hold_bars=2
        ],
        ttl_bars=2,
        max_hold_bars=2,
        apply_fees=False,
    )
    assert sim_out.outcome == "TIMEOUT"
    assert sim_out.gross_r == pytest.approx(0.50, abs=1e-3)


