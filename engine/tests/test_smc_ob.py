from __future__ import annotations

import asyncio
from argparse import Namespace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from engine.providers.base import Candle
from engine.research.backtest_smc_matrix import (
    _main_async,
    format_matrix_report,
    summarize_matrix,
)
from engine.storage.local_ohlcv_cache import LocalDataCache
from engine.strategies.smc_ob import (
    SL_MODES,
    SMC_MATRIX_COMBOS,
    TF_PAIRS,
    TP_MODES,
    SmcSetupEvent,
    WatchlistZone,
    check_engulfing_bar,
    check_weak_engulfing_continuation,
    compute_sl_tp,
    evaluate_htf_ema_filter,
    has_fvg_at,
    is_htf_ob_body_invalidated,
    refine_ltf_zone,
    scan_symbol_smc_setups,
    should_prune_watchlist_zone,
    simulate_smc_trade,
)


def test_smc_tf_pairs_and_16_matrix_combos() -> None:
    assert set(TF_PAIRS.keys()) == {"D1_H1", "H4_M15", "H1_M5"}
    assert "M15_M1" not in TF_PAIRS
    assert len(SMC_MATRIX_COMBOS) == 16
    assert len(SL_MODES) == 2
    assert len(TP_MODES) == 4


def test_htf_ema_hard_filter_and_caution_flag() -> None:
    # Full bullish alignment
    assert evaluate_htf_ema_filter(110.0, 105.0, 100.0) == ("BULLISH", "NORMAL")
    # Bullish trend but EMA21 below EMA50 -> CAUTION
    assert evaluate_htf_ema_filter(103.0, 105.0, 100.0) == ("BULLISH", "CAUTION")
    # Full bearish alignment
    assert evaluate_htf_ema_filter(90.0, 95.0, 100.0) == ("BEARISH", "NORMAL")
    # Bearish trend but EMA21 above EMA50 -> CAUTION
    assert evaluate_htf_ema_filter(97.0, 95.0, 100.0) == ("BEARISH", "CAUTION")
    # Flat EMA50 == EMA200 -> no direction
    assert evaluate_htf_ema_filter(100.0, 100.0, 100.0)[0] is None


def test_watchlist_pruning_body_close_vs_wick_and_limits() -> None:
    z = WatchlistZone(
        symbol="BTCUSDT",
        tf_pair="H4_M15",
        direction="BULLISH",
        htf_ob_high=102.0,
        htf_ob_low=100.0,
        htf_bos_swing=112.0,
        ema21_flag="NORMAL",
        status="WATCHLIST",
        entry_count=0,
    )
    # Wick dipped below 100.0, but HTF body closed at 100.5 -> MUST NOT invalidate!
    assert is_htf_ob_body_invalidated(z, htf_close=100.5) is False
    prune, reason = should_prune_watchlist_zone(z, htf_close=100.5, htf_trend_dir="BULLISH", max_entries=2)
    assert prune is False and reason is None

    # HTF body close below 100.0 -> MUST prune
    assert is_htf_ob_body_invalidated(z, htf_close=99.8) is True
    prune, reason = should_prune_watchlist_zone(z, htf_close=99.8, htf_trend_dir="BULLISH", max_entries=2)
    assert prune is True and reason == "htf_body_close_invalidated"

    # EMA 50/200 flipped bearish -> MUST prune
    prune, reason = should_prune_watchlist_zone(z, htf_close=101.0, htf_trend_dir="BEARISH", max_entries=2)
    assert prune is True and reason == "ema_trend_flipped"

    # entry_count reached 2 -> MUST prune
    z.entry_count = 2
    prune, reason = should_prune_watchlist_zone(z, htf_close=101.0, htf_trend_dir="BULLISH", max_entries=2)
    assert prune is True and reason == "max_entries_reached"


def test_fvg_and_ltf_refinement_with_mid50_fallback() -> None:
    # Bullish FVG: low[2] > high[0]
    highs = np.array([100.0, 103.0, 105.0])
    lows = np.array([98.0, 99.5, 101.0])
    assert has_fvg_at(highs, lows, 2, "BULLISH") is True
    assert has_fvg_at(highs, lows, 2, "BEARISH") is False

    z = WatchlistZone(
        symbol="ETHUSDT",
        tf_pair="H4_M15",
        direction="BULLISH",
        htf_ob_high=104.0,
        htf_ob_low=100.0,
        htf_bos_swing=115.0,
        ema21_flag="NORMAL",
        htf_ob_ts_ms=1_000_000,
        htf_bos_ts_ms=1_000_000 + 4 * 3_600_000,
    )

    # Case 1: Valid unmitigated LTF OB + FVG inside [100, 104] -> picks LTF_OB
    ltf_o = np.array([102.0, 101.5, 102.0, 103.5, 106.0, 107.0])
    ltf_c = np.array([101.2, 102.2, 103.8, 105.5, 106.5, 106.8])  # bar 0 bearish OB inside [100, 104]
    ltf_h = np.array([102.2, 102.5, 104.0, 105.8, 107.0, 107.5])
    ltf_l = np.array([100.8, 101.3, 102.5, 103.2, 105.5, 106.0])  # bar 2 low 102.5 > bar 0 high 102.2 => FVG!
    ltf_ts = np.array([1_000_000 + i * 900_000 for i in range(6)], dtype=np.int64)
    ref = refine_ltf_zone(
        zone=z,
        ltf_opens=ltf_o,
        ltf_highs=ltf_h,
        ltf_lows=ltf_l,
        ltf_closes=ltf_c,
        ltf_ts=ltf_ts,
        htf_dur_ms=4 * 3_600_000,
        current_ltf_idx=5,
    )
    assert ref.source == "LTF_OB"
    assert ref.low == pytest.approx(100.8)
    assert ref.high == pytest.approx(102.2)

    # Case 2: No LTF FVG -> falls back to 50% HTF OB (102.0)
    ltf_l_no_fvg = np.array([100.8, 101.3, 101.5, 101.8, 105.5, 106.0])
    ref_fb = refine_ltf_zone(
        zone=z,
        ltf_opens=ltf_o,
        ltf_highs=ltf_h,
        ltf_lows=ltf_l_no_fvg,
        ltf_closes=ltf_c,
        ltf_ts=ltf_ts,
        htf_dur_ms=4 * 3_600_000,
        current_ltf_idx=5,
    )
    assert ref_fb.source == "HTF_MID_50"
    assert ref_fb.mid == pytest.approx(102.0)


def test_track_a_strong_and_weak_engulfing_rules() -> None:
    # Bar 0 bearish: O=102, H=103, L=99, C=100
    # Bar 1 strong bullish: O=100, H=104, L=99.5, C=103.5 (> H[0]=103) -> STRONG
    o = np.array([102.0, 100.0])
    h = np.array([103.0, 104.0])
    l = np.array([99.0, 99.5])
    c = np.array([100.0, 103.5])
    assert check_engulfing_bar(o, h, l, c, 1, "BULLISH") == "STRONG"

    # Weak engulfing: C=102.5 (> O[0]=102 but <= H[0]=103), followed by continuation C=103.8 (> H[1]=103.2)
    o2 = np.array([102.0, 100.0, 102.5])
    h2 = np.array([103.0, 103.2, 104.0])
    l2 = np.array([99.0, 99.8, 102.1])
    c2 = np.array([100.0, 102.5, 103.8])
    assert check_engulfing_bar(o2, h2, l2, c2, 1, "BULLISH") == "WEAK"
    assert check_weak_engulfing_continuation(o2, h2, l2, c2, 2, "BULLISH") is True


def test_sl_tp_modes_and_limit_ttl_15_canceled() -> None:
    setup = SmcSetupEvent(
        symbol="BTCUSDT",
        tf_pair="H4_M15",
        track="A",
        direction="BULLISH",
        order_type="LIMIT",
        entry_price=102.0,
        trigger_idx=50,
        trigger_ts_ms=1_700_000_000_000,
        ltf_ob_id="LTF_OB:1",
        swing_ref=100.0,
        atr_ltf=2.0,
        ema21_flag="NORMAL",
        htf_ob_low=99.0,
        htf_ob_high=103.0,
        htf_bos_swing=119.0,
        htf_ob_ts_ms=1_699_000_000_000,
        refined_low=100.0,
        refined_high=102.0,
        refined_source="LTF_OB",
        is_abnormal_candle=True,
        confirmation_kind="STRONG_ENGULFING",
        ttl_bars=15,
    )

    # SL_50_ATR: 100 - 0.5*2 = 99.0 -> risk = 3.0 -> TP_RR_2 = 108.0, TP_RR_3 = 111.0, TP_RR_5 = 117.0
    sl50, tp2, rr2 = compute_sl_tp(setup=setup, sl_mode="SL_50_ATR", tp_mode="TP_RR_2", tick_size=0.01) or (0, 0, 0)
    assert sl50 == pytest.approx(99.0)
    assert tp2 == pytest.approx(108.0)
    assert rr2 == pytest.approx(2.0)

    # SL_100_ATR: 100 - 1.0*2 = 98.0 -> risk = 4.0 -> TP_RR_3 = 114.0
    sl100, tp3, rr3 = compute_sl_tp(setup=setup, sl_mode="SL_100_ATR", tp_mode="TP_RR_3", tick_size=0.01) or (0, 0, 0)
    assert sl100 == pytest.approx(98.0)
    assert tp3 == pytest.approx(114.0)
    assert rr3 == pytest.approx(3.0)

    # TP_FIBO_786: 99.0 + 0.786 * (119.0 - 99.0) = 114.72
    _, tp_fib, _ = compute_sl_tp(setup=setup, sl_mode="SL_50_ATR", tp_mode="TP_FIBO_786", tick_size=0.01) or (0, 0, 0)
    assert tp_fib == pytest.approx(114.72, abs=0.02)

    # Limit order NOT touched within 15 LTF bars -> CANCELED even if bar 16 touches 101.0
    future_miss = [
        Candle(ts_ms=1_700_000_000_000 + (i + 1) * 900_000, open=104.0, high=105.0, low=103.0, close=104.5, volume=100.0)
        for i in range(15)
    ] + [
        Candle(ts_ms=1_700_000_000_000 + 16 * 900_000, open=103.0, high=109.0, low=101.0, close=108.5, volume=100.0)
    ]
    res_cancel = simulate_smc_trade(
        setup=setup, sl_mode="SL_50_ATR", tp_mode="TP_RR_2", future_candles=future_miss, fees_cfg={"crypto_perp_taker_pct": 0.05, "crypto_slippage_pct": 0.02}
    )
    assert res_cancel is not None and res_cancel.outcome == "CANCELED"

    # Limit order touched on bar 3 -> hits TP on bar 5 -> TP with fee deducted
    future_hit = [
        Candle(ts_ms=1_700_000_000_000 + 1 * 900_000, open=103.5, high=104.0, low=102.5, close=103.0, volume=100.0),
        Candle(ts_ms=1_700_000_000_000 + 2 * 900_000, open=103.0, high=103.2, low=101.8, close=102.8, volume=100.0),
        Candle(ts_ms=1_700_000_000_000 + 3 * 900_000, open=102.8, high=108.5, low=102.5, close=108.2, volume=100.0),
    ]
    res_tp = simulate_smc_trade(
        setup=setup, sl_mode="SL_50_ATR", tp_mode="TP_RR_2", future_candles=future_hit, fees_cfg={"crypto_perp_taker_pct": 0.05, "crypto_slippage_pct": 0.02}
    )
    assert res_tp is not None
    assert res_tp.outcome == "TP"
    assert res_tp.fees_r > 0
    assert res_tp.realized_r == pytest.approx(res_tp.gross_r - res_tp.fees_r, abs=1e-4)


def test_sqlite_ob_watchlist_storage_roundtrip(tmp_path: Path) -> None:
    cache = LocalDataCache(tmp_path / "cache.db")
    z = WatchlistZone(
        symbol="SOLUSDT",
        tf_pair="H1_M5",
        direction="BULLISH",
        htf_ob_high=152.0,
        htf_ob_low=150.0,
        htf_bos_swing=165.0,
        ema21_flag="CAUTION",
        status="WATCHLIST",
        entry_count=0,
        htf_ob_ts_ms=1_700_000_000_000,
    )
    cache.upsert_ob_watchlist(z.zone_key, {**z.to_storage_dict(), "zone_key": z.zone_key})
    rows = cache.list_ob_watchlist(symbol="SOLUSDT", tf_pair="H1_M5")
    assert len(rows) == 1
    assert rows[0]["ema21_flag"] == "CAUTION"
    assert rows[0]["status"] == "WATCHLIST"

    z.status = "PREPARE_FOR_ENTRY"
    z.refined_ob_low = 150.5
    z.refined_ob_high = 151.2
    z.refined_source = "LTF_OB"
    cache.upsert_ob_watchlist(z.zone_key, {**z.to_storage_dict(), "zone_key": z.zone_key})
    prep = cache.list_ob_watchlist(status="PREPARE_FOR_ENTRY")
    assert len(prep) == 1
    assert prep[0]["refined_source"] == "LTF_OB"

    assert cache.delete_ob_watchlist([z.zone_key]) == 1
    assert cache.list_ob_watchlist(symbol="SOLUSDT") == []


def test_backtest_smc_matrix_16_combos_synthetic(tmp_path: Path) -> None:
    args = Namespace(
        tf_pairs="H4_M15,H1_M5",
        symbols="",
        top_n=3,
        years=1.0,
        workers=1,
        risk_pct=1.0,
        abnormal_atr=2.0,
        cache_dir=str(tmp_path / "cache"),
        no_cache=True,
        out_dir=str(tmp_path / "out"),
        synthetic=True,
    )
    res = asyncio.run(_main_async(args))
    summary = res["summary"]
    assert len(summary) == 16
    assert (tmp_path / "out" / "smc_matrix_summary.csv").exists()
    assert (tmp_path / "out" / "smc_matrix_by_tf.csv").exists()
    assert (tmp_path / "out" / "smc_matrix_trades.csv").exists()
    assert (tmp_path / "out" / "smc_matrix_report.txt").exists()
    for row in summary:
        for k in (
            "combo_name", "total_trades", "win_rate_pct", "total_r", "net_pnl_pct",
            "max_dd_pct", "profit_factor", "canceled_orders",
            "normal_trades", "normal_win_rate_pct", "normal_total_r",
            "caution_trades", "caution_win_rate_pct", "caution_total_r",
        ):
            assert k in row
    txt = format_matrix_report(summary)
    assert "TrackA_SL_50_ATR_TP_RR_2" in txt
    assert "TrackB_SL_100_ATR_TP_FIBO_786" in txt
