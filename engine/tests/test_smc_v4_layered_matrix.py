from __future__ import annotations

import numpy as np

from engine.providers.base import Candle
from engine.research.backtest_smc_v4_layered_matrix import (
    compute_concurrent_layer_stats,
    find_htf_structural_invalidation_ts_ms,
    format_v4_layered_matrix_report,
    simulate_smc_v4_layered_trade,
    summarize_v4_layered_matrix,
)
from engine.strategies.smc_ob import SmcSetupEvent


def _make_setup(*, trigger_ts: int = 1_700_000_000_000, ltf_ob_id: str = "CHOCH_OB:1") -> SmcSetupEvent:
    return SmcSetupEvent(
        symbol="ETHUSDT",
        tf_pair="H4_M15",
        track="B",
        direction="BULLISH",
        order_type="LIMIT",
        entry_price=100.0,
        trigger_idx=50,
        trigger_ts_ms=trigger_ts,
        ltf_ob_id=ltf_ob_id,
        swing_ref=98.5,
        atr_ltf=1.0,
        ema21_flag="NORMAL",
        htf_ob_low=97.0,
        htf_ob_high=103.0,
        htf_bos_swing=115.0,
        htf_ob_ts_ms=trigger_ts - 14_400_000,
        refined_low=99.0,
        refined_high=101.0,
        refined_source="LTF_OB",
        is_abnormal_candle=False,
        confirmation_kind="CHOCH_OB",
        ttl_bars=15,
    )


def test_v4_layered_cancels_when_tp_hit_before_limit_fill() -> None:
    setup = _make_setup()
    step = 900_000
    t0 = setup.trigger_ts_ms + step
    # SL = 98.0 (1R = 2.0), TP 5R = 110.0. Price stays above 100 for 20 bars, then rallies to 110.5 -> CANCELED_TP_HIT
    candles = [
        Candle(ts_ms=t0 + i * step, open=102.0, high=103.0, low=101.0, close=102.5, volume=100.0)
        for i in range(20)
    ]
    candles.append(Candle(ts_ms=t0 + 20 * step, open=104.0, high=110.5, low=103.5, close=110.0, volume=100.0))
    # Even if price later drops back to 99.0, order must already be CANCELED_TP_HIT
    candles.append(Candle(ts_ms=t0 + 21 * step, open=109.0, high=109.5, low=99.0, close=99.5, volume=100.0))

    res = simulate_smc_v4_layered_trade(
        layer_id="V1:ETH:L0001",
        engine="V1_Pivot",
        setup=setup,
        sl_mode="SL_50_ATR",
        tp_mode="TP_RR_5",
        bep_mode="BEP_ON",
        future_candles=candles,
    )
    assert res is not None
    assert res.status == "CANCELED_TP_HIT"
    assert res.fill_price is None
    assert res.wait_bars == 20


def test_v4_layered_structural_invalidation_on_body_or_ema_flip() -> None:
    setup = _make_setup()
    htf_dur = 14_400_000
    t0 = setup.trigger_ts_ms
    # Bar 0: EMA aligned & close above OB -> still valid
    # Bar 1: EMA 50 < EMA 200 (trend flip) -> invalidated at bar 1 close
    inv_ts = find_htf_structural_invalidation_ts_ms(
        setup=setup,
        htf_ts=np.array([t0, t0 + htf_dur], dtype=np.int64),
        htf_close=np.array([101.0, 100.5], dtype=float),
        htf_ema50=np.array([105.0, 99.0], dtype=float),
        htf_ema200=np.array([100.0, 100.0], dtype=float),
        htf_dur_ms=htf_dur,
    )
    assert inv_ts == t0 + 2 * htf_dur


def test_v4_layered_multi_layer_concurrency_and_report() -> None:
    step = 900_000
    s1 = _make_setup(trigger_ts=1_700_000_000_000, ltf_ob_id="CHOCH_OB:1")
    s2 = _make_setup(trigger_ts=1_700_000_000_000 + 5 * step, ltf_ob_id="CHOCH_OB:2")

    # Both layers stay active overlapping in time; layer 1 fills at bar 20 -> TP, layer 2 fills at bar 15 -> BEP
    c1 = [Candle(ts_ms=s1.trigger_ts_ms + (i + 1) * step, open=102.0, high=102.5, low=101.0, close=102.0, volume=100.0) for i in range(20)]
    c1.append(Candle(ts_ms=s1.trigger_ts_ms + 21 * step, open=101.0, high=101.5, low=99.8, close=100.5, volume=100.0))
    c1.append(Candle(ts_ms=s1.trigger_ts_ms + 22 * step, open=100.5, high=110.5, low=100.2, close=110.0, volume=100.0))

    c2 = [Candle(ts_ms=s2.trigger_ts_ms + (i + 1) * step, open=102.0, high=102.5, low=101.0, close=102.0, volume=100.0) for i in range(15)]
    c2.append(Candle(ts_ms=s2.trigger_ts_ms + 16 * step, open=101.0, high=101.5, low=99.8, close=100.5, volume=100.0))
    c2.append(Candle(ts_ms=s2.trigger_ts_ms + 17 * step, open=100.5, high=103.5, low=100.2, close=103.0, volume=100.0))  # arms BEP +1.5R
    c2.append(Candle(ts_ms=s2.trigger_ts_ms + 18 * step, open=102.0, high=102.2, low=99.5, close=100.0, volume=100.0))   # hits BEP

    r1 = simulate_smc_v4_layered_trade(
        layer_id="L0001", engine="V2_LuxAlgo", setup=s1, sl_mode="SL_50_ATR", tp_mode="TP_RR_5", bep_mode="BEP_ON", future_candles=c1
    )
    r2 = simulate_smc_v4_layered_trade(
        layer_id="L0002", engine="V2_LuxAlgo", setup=s2, sl_mode="SL_50_ATR", tp_mode="TP_RR_5", bep_mode="BEP_ON", future_candles=c2
    )
    assert r1 is not None and r1.status == "CLOSED_TP"
    assert r2 is not None and r2.status == "CLOSED_BEP" and r2.realized_r == 0.0

    avg_l, max_l = compute_concurrent_layer_stats([r1, r2])
    assert max_l == 2
    assert avg_l > 1.0

    summary = summarize_v4_layered_matrix([r1, r2])
    assert len(summary) == 48
    report = format_v4_layered_matrix_report(summary, v3_summary_map={})
    assert "V4 LAYERED" in report
    assert "PIVOT_50_BEP" in report
    assert "LUX_50_BEP" in report
