from __future__ import annotations

from engine.providers.base import Candle
from engine.research.backtest_smc_v4_nottl_matrix import (
    find_htf_ob_invalidation_ts_ms,
    format_v4_matrix_report,
    simulate_smc_v4_nottl_trade,
    summarize_v4_matrix,
)
from engine.strategies.smc_ob import SmcSetupEvent


def _make_limit_setup(*, direction: str = "BULLISH", trigger_ts: int = 1_700_000_000_000) -> SmcSetupEvent:
    return SmcSetupEvent(
        symbol="BTCUSDT",
        tf_pair="H4_M15",
        track="B",
        direction=direction,
        order_type="LIMIT",
        entry_price=100.0,
        trigger_idx=50,
        trigger_ts_ms=trigger_ts,
        ltf_ob_id="CHOCH_OB:1",
        swing_ref=98.5 if direction == "BULLISH" else 101.5,
        atr_ltf=1.0,
        ema21_flag="NORMAL",
        htf_ob_low=97.0,
        htf_ob_high=103.0,
        htf_bos_swing=115.0 if direction == "BULLISH" else 85.0,
        htf_ob_ts_ms=trigger_ts - 14_400_000,
        refined_low=99.0,
        refined_high=101.0,
        refined_source="LTF_OB",
        is_abnormal_candle=False,
        confirmation_kind="CHOCH_OB",
        ttl_bars=15,
    )


def test_v4_nottl_fills_after_bar_30_and_hits_tp() -> None:
    setup = _make_limit_setup(direction="BULLISH")
    step = 900_000
    t0 = setup.trigger_ts_ms + step
    # 30 bars hovering above entry (V3 would CANCELED at bar 15!), then fills on bar 30 and hits 5R TP on bar 32
    candles = [
        Candle(ts_ms=t0 + i * step, open=102.0, high=103.0, low=101.0, close=102.0, volume=100.0)
        for i in range(30)
    ]
    # SL = 98.5 - 0.5*1.0 = 98.0 -> 1R = 2.0 -> 5R TP = 110.0
    candles.append(Candle(ts_ms=t0 + 30 * step, open=101.0, high=101.5, low=99.8, close=100.5, volume=100.0))
    candles.append(Candle(ts_ms=t0 + 31 * step, open=100.5, high=104.0, low=100.2, close=103.5, volume=100.0))
    candles.append(Candle(ts_ms=t0 + 32 * step, open=103.5, high=110.5, low=103.0, close=110.0, volume=100.0))

    res = simulate_smc_v4_nottl_trade(
        engine="V1_Pivot",
        setup=setup,
        sl_mode="SL_50_ATR",
        tp_mode="TP_RR_5",
        bep_mode="BEP_ON",
        future_candles=candles,
    )
    assert res is not None
    assert res.outcome == "TP"
    assert res.wait_bars == 30
    assert res.gross_r == 5.0
    assert res.fees_r == 0.02  # 0.04% on 100 / 2.0R = 0.02R
    assert res.realized_r == 4.98


def test_v4_htf_body_close_invalidates_but_wick_does_not() -> None:
    setup = _make_limit_setup(direction="BULLISH")
    htf_dur = 14_400_000
    t0 = setup.trigger_ts_ms
    # HTF bar 1: wick pierces below 97.0 (low=96.0) but BODY CLOSES at 97.5 -> NOT invalidated!
    # HTF bar 2: BODY CLOSES at 96.5 (< 97.0) -> INVALIDATED at bar 2 close!
    htf_candles = [
        Candle(ts_ms=t0, open=99.0, high=100.0, low=96.0, close=97.5, volume=500.0),
        Candle(ts_ms=t0 + htf_dur, open=97.5, high=98.0, low=96.0, close=96.5, volume=500.0),
    ]
    inv_ts = find_htf_ob_invalidation_ts_ms(setup=setup, htf_candles=htf_candles, htf_dur_ms=htf_dur)
    assert inv_ts == t0 + 2 * htf_dur

    # Limit order untouched before inv_ts -> becomes INVALIDATED_HTF_OB
    future = [
        Candle(ts_ms=t0 + 900_000, open=102.0, high=103.0, low=101.0, close=102.0, volume=100.0),
        Candle(ts_ms=inv_ts, open=101.5, high=102.0, low=101.0, close=101.2, volume=100.0),
    ]
    res = simulate_smc_v4_nottl_trade(
        engine="V2_LuxAlgo",
        setup=setup,
        sl_mode="SL_100_ATR",
        tp_mode="TP_RR_5",
        bep_mode="BEP_OFF",
        future_candles=future,
        htf_invalidation_ts_ms=inv_ts,
    )
    assert res is not None
    assert res.outcome == "INVALIDATED_HTF_OB"


def test_v4_unfilled_and_report_v3_comparison() -> None:
    setup = _make_limit_setup(direction="BULLISH")
    t0 = setup.trigger_ts_ms + 900_000
    future = [
        Candle(ts_ms=t0 + i * 900_000, open=102.0, high=103.0, low=101.0, close=102.0, volume=100.0)
        for i in range(25)
    ]
    res = simulate_smc_v4_nottl_trade(
        engine="V2_LuxAlgo",
        setup=setup,
        sl_mode="SL_50_ATR",
        tp_mode="TP_RR_5",
        bep_mode="BEP_ON",
        future_candles=future,
    )
    assert res is not None
    assert res.outcome == "UNFILLED"

    summary = summarize_v4_matrix([res])
    assert len(summary) == 48
    report = format_v4_matrix_report(summary, v3_summary_map={})
    assert "PIVOT_50_BEP" in report
    assert "LUX_100_OFF" in report
    assert "LUX_50_BEP" in report
    assert "NO-TTL" in report
