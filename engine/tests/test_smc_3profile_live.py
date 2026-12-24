from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from engine.config_loader import load_strategy_params
from engine.evaluation.candle_feed import evaluate_perf_on_candles
from engine.evaluation.smc_forward import is_smc_3profile_signal, step_smc_forward_test
from engine.providers.base import Candle
from engine.storage.local_ohlcv_cache import LocalDataCache
from engine.strategies.smc_profiles_live import (
    LIVE_SMC_TF_PAIRS,
    SMC_LIVE_PROFILES,
    SmcWatchlistItem,
    _build_profile_draft,
    is_full_ema_aligned,
    stage1_scan_htf_both_engines,
)
from engine.strategies.smc_ob import SmcSetupEvent


def _make_trend_df(n: int = 230, *, bullish: bool = True, tf_ms: int = 14_400_000) -> pd.DataFrame:
    ts = [1_700_000_000_000 + i * tf_ms for i in range(n)]
    if bullish:
        close = np.linspace(100.0, 220.0, n)
    else:
        close = np.linspace(220.0, 100.0, n)
    open_ = close - 0.3 if bullish else close + 0.3
    high = np.maximum(open_, close) + 0.6
    low = np.minimum(open_, close) - 0.6
    vol = np.full(n, 1000.0)
    return pd.DataFrame(
        {"ts_ms": ts, "open": open_, "high": high, "low": low, "close": close, "volume": vol}
    )


def test_config_coexistence_and_3profile_spec() -> None:
    params = load_strategy_params()
    # In v2.0.0-ob-radar (No Auto-Trade / No Calls), all call-emitting modes MUST be OFF
    assert params["ob_radar"]["enabled"] is True
    assert params["ob_radar"]["disable_all_signal_calls"] is True
    assert params["ob_radar"]["disable_auto_trade"] is True
    assert params["trend_live"]["enabled"] is False
    assert params["smc_ob"]["enabled"] is False
    assert params["legacy_intraday"]["enabled"] is False

    # 6-profile SMC spec constants remain intact (disabled for live calls)
    cfg3 = params["smc_3profile"]
    assert cfg3["enabled"] is False
    assert tuple(cfg3["tf_pairs"]) == ("D1_H1", "H4_M15")
    assert LIVE_SMC_TF_PAIRS == ("D1_H1", "H4_M15")
    assert cfg3["luxalgo_swing_length"] == 50
    assert cfg3["luxalgo_internal_length"] == 5
    assert cfg3["limit_ttl_bars"] == 15
    assert set(SMC_LIVE_PROFILES.keys()) == {
        "PIVOT_50_BEP",
        "LUX_100_OFF",
        "LUX_50_BEP",
        "LUX_50_BEP_V4L",
        "LUX_50_RR3_OFF_V4L",
        "LUX_100_RR3_ON_V4L",
    }


def test_ema21_normal_hard_filter_blocks_caution() -> None:
    assert is_full_ema_aligned(110.0, 105.0, 100.0) == "BULLISH"
    assert is_full_ema_aligned(90.0, 95.0, 100.0) == "BEARISH"
    # CAUTION: EMA50 > EMA200 but EMA21 < EMA50 -> strictly None (skipped)
    assert is_full_ema_aligned(102.0, 105.0, 100.0) is None
    # CAUTION bearish: EMA50 < EMA200 but EMA21 > EMA50 -> strictly None
    assert is_full_ema_aligned(98.0, 95.0, 100.0) is None


def test_stage1_prunes_on_body_close_or_ema_flip() -> None:
    df_bear = _make_trend_df(230, bullish=False)
    existing = [
        SmcWatchlistItem(
            symbol="BTCUSDT",
            tf_pair="H4_M15",
            engine="V1_Pivot",
            direction="BULLISH",
            htf_ob_high=150.0,
            htf_ob_low=140.0,
            htf_bos_swing=180.0,
            htf_ob_ts_ms=1_700_000_000_000,
        )
    ]
    kept, pruned = stage1_scan_htf_both_engines(
        symbol="BTCUSDT",
        tf_pair="H4_M15",
        htf_df=df_bear,
        existing_items=existing,
        cfg={"min_htf_ema_bars": 200},
    )
    assert existing[0].zone_key in pruned
    assert all(it.zone_key != existing[0].zone_key for it in kept)


def test_dual_luxalgo_profiles_emit_simultaneously() -> None:
    setup = SmcSetupEvent(
        symbol="ETHUSDT",
        tf_pair="H4_M15",
        track="B",
        direction="BULLISH",
        order_type="LIMIT",
        entry_price=2000.0,
        trigger_idx=50,
        trigger_ts_ms=1_700_000_000_000,
        ltf_ob_id="LUX_CHOCH_OB:1700000000000",
        swing_ref=1980.0,
        atr_ltf=10.0,
        ema21_flag="NORMAL",
        htf_ob_low=1970.0,
        htf_ob_high=2010.0,
        htf_bos_swing=2200.0,
        htf_ob_ts_ms=1_699_900_000_000,
        refined_low=1990.0,
        refined_high=2005.0,
        refined_source="LTF_OB",
        is_abnormal_candle=False,
        confirmation_kind="LUXALGO_CHOCH_OB",
        ttl_bars=15,
    )
    d_off = _build_profile_draft(
        spec=SMC_LIVE_PROFILES["LUX_100_OFF"], setup=setup, cur_c=2010.0, ltf_tf="15m", tick_size=0.01
    )
    d_bep = _build_profile_draft(
        spec=SMC_LIVE_PROFILES["LUX_50_BEP"], setup=setup, cur_c=2010.0, ltf_tf="15m", tick_size=0.01
    )
    assert d_off is not None and d_bep is not None
    assert d_off.strategy_version == "LUX_100_OFF"
    assert d_bep.strategy_version == "LUX_50_BEP"
    # LUX_100_OFF has wider SL (1.0x ATR) & BEP OFF; LUX_50_BEP has tighter SL (0.5x ATR) & BEP ON
    assert d_off.plan.stop_loss < d_bep.plan.stop_loss
    assert d_off.rule_breakdown["smc_profile"]["bep_enabled"] is False
    assert d_bep.rule_breakdown["smc_profile"]["bep_enabled"] is True
    assert d_bep.rule_breakdown["smc_profile"]["limit_ttl_minutes"] == 225  # 15 x 15m


def test_smc_forward_test_ttl_bep_tp_and_sl() -> None:
    t0 = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
    exp = t0 + timedelta(minutes=225)
    base_sig = {
        "id": "sig-1",
        "market": "crypto",
        "strategy_type": "smc_ob",
        "strategy_version": "LUX_50_BEP",
        "direction": "LONG",
        "entry_min": 100.0,
        "entry_max": 100.0,
        "stop_loss": 98.0,   # 1R = 2.0
        "tp1": 103.0,        # +1.5R trigger
        "tp2": 106.0,
        "tp3": 110.0,        # +5.0R TP
        "created_at": t0.isoformat(),
        "expires_at": exp.isoformat(),
        "rule_breakdown": {
            "smc_profile": {
                "profile_id": "LUX_50_BEP",
                "bep_enabled": True,
                "bep_trigger_r": 1.5,
                "bep_trigger_price": 103.0,
                "bep_sl_price": 100.08,
                "tp_fee_pct": 0.04,
                "sl_fee_pct": 0.08,
            }
        },
    }
    assert is_smc_3profile_signal(base_sig) is True

    # 1) TTL expiration -> NO_FILL (CANCELED)
    upd_ttl = step_smc_forward_test(
        base_sig,
        {"outcome": "PENDING"},
        candle_open=101.0,
        candle_high=102.0,
        candle_low=100.5,
        candle_close=101.5,
        now=exp + timedelta(minutes=5),
    )
    assert upd_ttl["outcome"] == "NO_FILL"

    # 2) Fill -> Hit +1.5R (BEP_ACTIVE) -> Retrace to BEP SL -> BEP with realized_r == 0.0
    perf = {"outcome": "PENDING"}
    upd_fill = step_smc_forward_test(
        base_sig, perf, candle_open=101.0, candle_high=101.5, candle_low=99.9, candle_close=100.8, now=t0 + timedelta(minutes=15)
    )
    assert upd_fill["outcome"] == "OPEN"
    perf.update(upd_fill)

    upd_bep_arm = step_smc_forward_test(
        base_sig, perf, candle_open=101.0, candle_high=103.5, candle_low=100.8, candle_close=103.0, now=t0 + timedelta(minutes=30)
    )
    assert "tp1_hit_at" in upd_bep_arm
    assert upd_bep_arm["trail_stop"] == 100.08
    perf.update(upd_bep_arm)

    upd_bep_hit = step_smc_forward_test(
        base_sig, perf, candle_open=102.5, candle_high=102.6, candle_low=99.5, candle_close=100.0, now=t0 + timedelta(minutes=45)
    )
    assert upd_bep_hit["outcome"] == "BEP"
    assert upd_bep_hit["realized_r"] == 0.0

    # 3) Direct TP 5R with realistic Track B fee (0.04% -> 0.04/2.0 = 0.02R)
    perf_tp = {"outcome": "OPEN", "fill_price": 100.0, "filled_at": t0.isoformat()}
    upd_tp = step_smc_forward_test(
        base_sig, perf_tp, candle_open=105.0, candle_high=110.5, candle_low=104.0, candle_close=110.0, now=t0 + timedelta(minutes=60)
    )
    assert upd_tp["outcome"] == "TP3"
    assert upd_tp["gross_r"] == 5.0
    assert upd_tp["fees_r"] == 0.02
    assert upd_tp["realized_r"] == 4.98

    # 4) Direct SL with realistic Track B fee (0.08% -> 0.08/2.0 = 0.04R)
    perf_sl = {"outcome": "OPEN", "fill_price": 100.0, "filled_at": t0.isoformat()}
    upd_sl = step_smc_forward_test(
        base_sig, perf_sl, candle_open=99.5, candle_high=99.8, candle_low=97.5, candle_close=97.8, now=t0 + timedelta(minutes=60)
    )
    assert upd_sl["outcome"] == "SL"
    assert upd_sl["realized_r"] == -1.04


def test_candle_feed_dispatches_smc_3profile_and_emits_bep_event() -> None:
    t0 = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
    t0_ms = int(t0.timestamp() * 1000)
    sig = {
        "id": "sig-cf-1",
        "market": "crypto",
        "strategy_type": "smc_ob",
        "strategy_version": "PIVOT_50_BEP",
        "direction": "LONG",
        "entry_min": 100.0,
        "entry_max": 100.0,
        "stop_loss": 98.0,
        "tp1": 103.0,
        "tp2": 106.0,
        "tp3": 110.0,
        "created_at": t0.isoformat(),
        "expires_at": (t0 + timedelta(minutes=225)).isoformat(),
        "rule_breakdown": {
            "smc_profile": {
                "profile_id": "PIVOT_50_BEP",
                "bep_enabled": True,
                "bep_trigger_r": 1.5,
                "bep_trigger_price": 103.0,
                "bep_sl_price": 100.08,
                "tp_fee_pct": 0.04,
                "sl_fee_pct": 0.08,
            }
        },
    }
    candles = [
        Candle(ts_ms=t0_ms, open=101.0, high=101.5, low=99.8, close=100.5, volume=100.0),
        Candle(ts_ms=t0_ms + 300_000, open=100.5, high=103.2, low=100.4, close=102.8, volume=100.0),
        Candle(ts_ms=t0_ms + 600_000, open=102.8, high=102.9, low=99.9, close=100.0, volume=100.0),
    ]
    upd, events = evaluate_perf_on_candles(sig, {"outcome": "PENDING"}, candles, timeframe="5m")
    assert upd is not None
    assert upd["outcome"] == "BEP"
    assert upd["realized_r"] == 0.0
    assert any(e[0] == "BEP" for e in events)


def test_local_cache_smc_watchlist_crud(tmp_path: Path) -> None:
    cache = LocalDataCache(tmp_path / "cache.sqlite")
    row = {
        "zone_key": "BTCUSDT:H4_M15:V2_LuxAlgo:BULLISH:1700000000000",
        "symbol": "BTCUSDT",
        "tf_pair": "H4_M15",
        "engine": "V2_LuxAlgo",
        "direction": "BULLISH",
        "htf_ob_high": 95000.0,
        "htf_ob_low": 94000.0,
        "htf_bos_swing": 99000.0,
        "status": "PREPARE_FOR_ENTRY",
        "entry_count": 0,
    }
    cache.upsert_smc_watchlist(row["zone_key"], row)
    found = cache.list_smc_watchlist(symbol="BTCUSDT", tf_pair="H4_M15", engine="V2_LuxAlgo")
    assert len(found) == 1
    assert found[0]["status"] == "PREPARE_FOR_ENTRY"
    deleted = cache.delete_smc_watchlist([row["zone_key"]])
    assert deleted == 1
    assert cache.list_smc_watchlist(symbol="BTCUSDT") == []


def test_v4l_conditional_cancel_tp_hit_and_htf_invalidation() -> None:
    t0 = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
    sig_v4l = {
        "id": "sig-v4l-1",
        "market": "crypto",
        "strategy_type": "smc_ob",
        "strategy_version": "LUX_50_RR3_OFF_V4L",
        "direction": "LONG",
        "entry_min": 100.0,
        "entry_max": 100.0,
        "stop_loss": 98.0,   # 1R = 2.0
        "tp1": 106.0,        # 3R TP
        "tp2": 106.0,
        "tp3": 106.0,
        "created_at": t0.isoformat(),
        "expires_at": (t0 + timedelta(minutes=225)).isoformat(),
        "rule_breakdown": {
            "smc_profile": {
                "profile_id": "LUX_50_RR3_OFF_V4L",
                "tf_pair": "H4_M15",
                "cancel_mode": "conditional",
                "multi_layer": True,
                "bep_enabled": False,
                "htf_ob_low": 97.0,
                "htf_ob_high": 102.0,
                "tp_fee_pct": 0.04,
                "sl_fee_pct": 0.08,
            }
        },
    }
    # 1) After 24h (well past old 15-bar TTL), untouched -> stays PENDING (None)
    upd_wait = step_smc_forward_test(
        sig_v4l,
        {"outcome": "PENDING"},
        candle_open=101.0,
        candle_high=102.0,
        candle_low=100.5,
        candle_close=101.5,
        now=t0 + timedelta(hours=24, minutes=5),
    )
    assert upd_wait is None

    # 2) Price hits TP (106.0) before touching entry (100.0) -> NO_FILL at exit_price = 106.0
    upd_tp_cancel = step_smc_forward_test(
        sig_v4l,
        {"outcome": "PENDING"},
        candle_open=103.0,
        candle_high=106.5,
        candle_low=102.5,
        candle_close=106.0,
        now=t0 + timedelta(hours=25, minutes=5),
    )
    assert upd_tp_cancel is not None
    assert upd_tp_cancel["outcome"] == "NO_FILL"
    assert upd_tp_cancel["exit_price"] == 106.0

    # 3) On 4H boundary close (04:00 UTC), body closes below htf_ob_low (97.0) -> NO_FILL
    upd_htf_inv = step_smc_forward_test(
        sig_v4l,
        {"outcome": "PENDING"},
        candle_open=101.0,
        candle_high=101.0,
        candle_low=96.0,
        candle_close=96.5,
        now=datetime(2026, 12, 20, 4, 0, tzinfo=timezone.utc),
    )
    assert upd_htf_inv is not None
    assert upd_htf_inv["outcome"] == "NO_FILL"
    assert upd_htf_inv["exit_price"] == 96.5

