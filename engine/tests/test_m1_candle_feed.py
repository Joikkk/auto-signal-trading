from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from engine.evaluation.candle_feed import (
    evaluate_perf_on_candles,
    filter_closed_candles,
    select_candles_for_signal,
)
from engine.providers.base import Candle

WIB = ZoneInfo("Asia/Jakarta")


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def test_m1_wick_touching_sl_while_close_above_triggers_sl() -> None:
    created = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    signal = {
        "id": "sig-1",
        "market": "crypto",
        "direction": "LONG",
        "entry_min": 99.5,
        "entry_max": 100.0,
        "stop_loss": 98.0,
        "tp1": 103.0,
        "tp2": 105.0,
        "tp3": 108.0,
        "created_at": created.isoformat(),
        "expires_at": (created + timedelta(hours=2)).isoformat(),
    }
    perf = {"outcome": "PENDING", "highest_r_reached": 0.0, "last_eval_candle_ts": None}

    candles = [
        # Bar 1 (10:00-10:05): fills at open 100.0
        Candle(_ms(created), 100.0, 100.8, 99.6, 100.5, 100.0),
        # Bar 2 (10:05-10:10): wick dips to 97.9 (<= SL 98.0), closes at 101.2 (above SL!)
        Candle(_ms(created + timedelta(minutes=5)), 100.5, 101.5, 97.9, 101.2, 120.0),
    ]

    upd, events = evaluate_perf_on_candles(signal, perf, candles, timeframe="5m")
    assert upd is not None
    assert upd["outcome"] == "SL"
    assert upd["last_eval_candle_ts"] == (created + timedelta(minutes=10)).isoformat()
    assert any(evt == "SL" for evt, _, _ in events)


def test_m1_candles_before_created_at_are_ignored() -> None:
    created = datetime(2026, 12, 20, 10, 10, tzinfo=timezone.utc)
    signal = {
        "id": "sig-2",
        "market": "crypto",
        "direction": "LONG",
        "entry_min": 99.5,
        "entry_max": 100.0,
        "stop_loss": 98.0,
        "tp1": 103.0,
        "tp2": 105.0,
        "tp3": 108.0,
        "created_at": created.isoformat(),
        "expires_at": (created + timedelta(hours=2)).isoformat(),
    }
    perf = {"outcome": "PENDING", "highest_r_reached": 0.0, "last_eval_candle_ts": None}

    candles = [
        # Before created_at (10:00 and 10:05): would have crashed through SL if mistakenly used
        Candle(_ms(created - timedelta(minutes=10)), 100.0, 100.2, 95.0, 96.0, 100.0),
        Candle(_ms(created - timedelta(minutes=5)), 96.0, 100.5, 95.5, 100.0, 100.0),
        # At created_at (10:10): fills cleanly and stays open
        Candle(_ms(created), 100.0, 101.0, 99.7, 100.8, 100.0),
    ]

    upd, events = evaluate_perf_on_candles(signal, perf, candles, timeframe="5m")
    assert upd is not None
    assert upd["outcome"] == "OPEN"
    assert upd["fill_price"] == 100.0
    assert events == []


def test_m1_idempotent_rerun_without_new_candle_changes_nothing() -> None:
    created = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    signal = {
        "id": "sig-3",
        "market": "crypto",
        "direction": "LONG",
        "entry_min": 99.5,
        "entry_max": 100.0,
        "stop_loss": 98.0,
        "tp1": 103.0,
        "tp2": 105.0,
        "tp3": 108.0,
        "created_at": created.isoformat(),
        "expires_at": (created + timedelta(hours=2)).isoformat(),
    }
    perf = {"outcome": "PENDING", "highest_r_reached": 0.0, "last_eval_candle_ts": None}
    candles = [Candle(_ms(created), 100.0, 101.0, 99.8, 100.6, 100.0)]

    upd1, _ = evaluate_perf_on_candles(signal, perf, candles, timeframe="5m")
    assert upd1 is not None and upd1["outcome"] == "OPEN"
    perf.update(upd1)

    # Re-run with exact same candles -> no changes
    upd2, events2 = evaluate_perf_on_candles(signal, perf, candles, timeframe="5m")
    assert upd2 is None
    assert events2 == []


def test_m1_filter_closed_candles_crypto_and_idx_1615_wib() -> None:
    # Crypto: 10:07 UTC -> 10:00 bar closed (10:05 <= 10:07), 10:05 bar still open (10:10 > 10:07)
    t_open_1 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    t_open_2 = datetime(2026, 12, 20, 10, 5, tzinfo=timezone.utc)
    now_crypto = datetime(2026, 12, 20, 10, 7, tzinfo=timezone.utc)
    closed_c = filter_closed_candles(
        [
            Candle(_ms(t_open_1), 1, 2, 1, 2, 10),
            Candle(_ms(t_open_2), 2, 3, 2, 3, 10),
        ],
        market="crypto",
        timeframe="5m",
        since_ts_ms=_ms(t_open_1),
        now_utc=now_crypto,
    )
    assert len(closed_c) == 1 and closed_c[0].ts_ms == _ms(t_open_1)

    # IDX 1d: today's bar excluded at 15:00 WIB, included at 16:15 WIB
    d_prev = datetime(2026, 12, 17, 9, 0, tzinfo=WIB)
    d_today = datetime(2026, 12, 18, 9, 0, tzinfo=WIB)
    idx_bars = [
        Candle(_ms(d_prev), 1000, 1020, 990, 1010, 1000),
        Candle(_ms(d_today), 1010, 1050, 1005, 1040, 1200),
    ]
    before_close = datetime(2026, 12, 18, 15, 0, tzinfo=WIB).astimezone(timezone.utc)
    after_close = datetime(2026, 12, 18, 16, 15, tzinfo=WIB).astimezone(timezone.utc)

    res_before = filter_closed_candles(idx_bars, market="idx", timeframe="1d", since_ts_ms=_ms(d_prev), now_utc=before_close)
    res_after = filter_closed_candles(idx_bars, market="idx", timeframe="1d", since_ts_ms=_ms(d_prev), now_utc=after_close)
    assert len(res_before) == 1
    assert len(res_after) == 2

    # IDX signal candle_time on 2026-12-17 -> only 2026-12-18 bar is eligible
    eligible_idx = select_candles_for_signal(
        res_after,
        market="idx",
        timeframe="1d",
        created_at_iso=datetime(2026, 12, 17, 17, 20, tzinfo=WIB).astimezone(timezone.utc).isoformat(),
        candle_time_iso=d_prev.astimezone(timezone.utc).isoformat(),
    )
    assert len(eligible_idx) == 1 and eligible_idx[0].ts_ms == _ms(d_today)
