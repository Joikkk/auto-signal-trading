from __future__ import annotations

import asyncio
from argparse import Namespace
from pathlib import Path

import pytest

from engine.providers.base import Candle
from engine.research.backtest_smc_v3_matrix import (
    V3_ALLOWED_TF_PAIRS,
    V3_MATRIX_COMBOS,
    V3_TP_MODES,
    _main_async,
    realistic_round_trip_fee_pct,
    simulate_smc_v3_trade,
)
from engine.strategies.smc_ob import SmcSetupEvent


def _make_setup(*, order_type: str = "MARKET", direction: str = "BULLISH", is_abnormal: bool = False) -> SmcSetupEvent:
    return SmcSetupEvent(
        symbol="BTCUSDT",
        tf_pair="H4_M15",
        track="A" if order_type == "MARKET" or is_abnormal else "B",
        direction=direction,
        order_type=order_type,
        entry_price=100.0,
        trigger_idx=50,
        trigger_ts_ms=1_700_000_000_000,
        ltf_ob_id="OB:1",
        swing_ref=98.0 if direction == "BULLISH" else 102.0,
        atr_ltf=2.0,
        ema21_flag="NORMAL",
        htf_ob_low=96.0,
        htf_ob_high=101.0,
        htf_bos_swing=116.0 if direction == "BULLISH" else 84.0,
        htf_ob_ts_ms=1_699_000_000_000,
        refined_low=98.0,
        refined_high=100.5,
        refined_source="LTF_OB",
        is_abnormal_candle=is_abnormal,
        confirmation_kind="STRONG_ENGULFING" if order_type == "MARKET" else "CHOCH_OB",
        ttl_bars=15 if order_type == "LIMIT" else 0,
    )


def test_v3_matrix_structure_and_realistic_fee_table() -> None:
    assert len(V3_MATRIX_COMBOS) == 48
    assert "TP_RR_2" not in V3_TP_MODES
    assert set(V3_ALLOWED_TF_PAIRS) == {"D1_H1", "H4_M15"}
    assert "H1_M5" not in V3_ALLOWED_TF_PAIRS

    # Exact Maker/Taker + 0.01% slippage table
    assert realistic_round_trip_fee_pct("MARKET", "TP") == pytest.approx(0.08)
    assert realistic_round_trip_fee_pct("MARKET", "SL") == pytest.approx(0.12)
    assert realistic_round_trip_fee_pct("LIMIT", "TP") == pytest.approx(0.04)
    assert realistic_round_trip_fee_pct("LIMIT", "SL") == pytest.approx(0.08)


def test_v3_bep_1_5r_and_realistic_fees_market_vs_limit() -> None:
    # Market Bullish: Entry=100, Swing=98, ATR=2 -> SL_100_ATR = 96.0, R = 4.0
    # +1.5R trigger = 106.0; TP_RR_3 = 112.0; BEP SL = 100 * 1.0012 = 100.12
    mkt_setup = _make_setup(order_type="MARKET", direction="BULLISH")
    candles = [
        Candle(ts_ms=1_700_000_900_000, open=100.0, high=106.5, low=99.5, close=105.0, volume=100.0),  # hits +1.5R
        Candle(ts_ms=1_700_001_800_000, open=105.0, high=105.5, low=100.10, close=101.0, volume=100.0),  # dips below 100.12
        Candle(ts_ms=1_700_002_700_000, open=101.0, high=102.0, low=95.5, close=96.0, volume=100.0),  # hits initial SL 96.0
    ]

    res_on = simulate_smc_v3_trade(
        engine="V2_LuxAlgo",
        setup=mkt_setup,
        sl_mode="SL_100_ATR",
        tp_mode="TP_RR_3",
        bep_mode="BEP_ON",
        future_candles=candles,
    )
    res_off = simulate_smc_v3_trade(
        engine="V2_LuxAlgo",
        setup=mkt_setup,
        sl_mode="SL_100_ATR",
        tp_mode="TP_RR_3",
        bep_mode="BEP_OFF",
        future_candles=candles,
    )
    assert res_on is not None and res_off is not None
    assert res_on.outcome == "BEP"
    assert res_on.realized_r == 0.0
    assert res_on.fees_r == pytest.approx(0.03, abs=1e-4)  # 0.12% of 100 / 4.0 = 0.03R
    assert res_off.outcome == "SL"
    assert res_off.realized_r == pytest.approx(-1.03, abs=1e-4)

    # Limit (Track A Abnormal Fibo 50% or Track B): Entry=100, SL=96, R=4 -> TP_RR_3=112
    # TP fee = 0.04% of 100 / 4.0 = 0.01R
    lim_setup = _make_setup(order_type="LIMIT", direction="BULLISH", is_abnormal=True)
    candles_tp = [
        Candle(ts_ms=1_700_000_900_000, open=101.0, high=101.5, low=99.8, close=100.5, volume=100.0),  # fills at 100.0
        Candle(ts_ms=1_700_001_800_000, open=100.5, high=112.5, low=100.2, close=112.0, volume=100.0),  # hits TP 112.0
    ]
    res_tp = simulate_smc_v3_trade(
        engine="V1_Pivot",
        setup=lim_setup,
        sl_mode="SL_100_ATR",
        tp_mode="TP_RR_3",
        bep_mode="BEP_ON",
        future_candles=candles_tp,
    )
    assert res_tp is not None
    assert res_tp.outcome == "TP"
    assert res_tp.fees_r == pytest.approx(0.01, abs=1e-4)
    assert res_tp.realized_r == pytest.approx(2.99, abs=1e-4)


def test_v3_48_combo_synthetic_and_preserves_v1_v2(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "smc_matrix_summary.csv").write_text("V1_OK\n", encoding="utf-8")
    (out_dir / "smc_luxalgo_matrix_summary.csv").write_text("V2_OK\n", encoding="utf-8")

    args = Namespace(
        tf_pairs="D1_H1,H4_M15",
        symbols="",
        top_n=3,
        years=1.0,
        workers=1,
        risk_pct=1.0,
        abnormal_atr=2.0,
        cache_dir=str(tmp_path / "cache"),
        no_cache=True,
        out_dir=str(out_dir),
        synthetic=True,
    )
    res = asyncio.run(_main_async(args))
    assert len(res["summary"]) == 48

    for fname in (
        "smc_v3_matrix_summary.csv",
        "smc_v3_matrix_by_tf.csv",
        "smc_v3_matrix_trades.csv",
        "smc_v3_matrix_report.txt",
    ):
        assert (out_dir / fname).exists(), f"Missing {fname}"

    report = (out_dir / "smc_v3_matrix_report.txt").read_text(encoding="utf-8")
    assert "[1] TOP 15 KOMBINASI KESELURUHAN" in report
    assert "[2] PERBANDINGAN LANGSUNG: TOP 5 BEP_OFF vs BEP_ON" in report
    assert "[3] TOP 5 KOMBINASI PER PASANGAN TIMEFRAME" in report
    assert "[D1_H1]" in report
    assert "[H4_M15]" in report

    # V1 and V2 sentinel files remain intact
    assert (out_dir / "smc_matrix_summary.csv").read_text(encoding="utf-8") == "V1_OK\n"
    assert (out_dir / "smc_luxalgo_matrix_summary.csv").read_text(encoding="utf-8") == "V2_OK\n"
