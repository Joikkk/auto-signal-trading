"""Unit tests for C5 correlation cap, I1 partial 1D drop, I4 W-FRI resample, and I7 IDX sector cap."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd

from engine.indicators.resample import drop_partial_idx_1d_bar, resample_weekly
from engine.strategies.caps import apply_crypto_correlation_cap, apply_idx_sector_cap

WIB = ZoneInfo("Asia/Jakarta")


def test_c5_fourth_same_direction_signal_skipped():
    drafts = [
        SimpleNamespace(symbol=f"C{i}USDT", direction="LONG", confidence_score=80.0 - i, tier="signal")
        for i in range(5)
    ]
    accepted, skipped = apply_crypto_correlation_cap(
        drafts, existing_counts_1h={"LONG": 1}, max_per_hour_per_direction=3, enabled=True
    )
    # 1 already in DB + 2 accepted = 3 total -> 3 skipped
    assert len(accepted) == 2
    assert [d.symbol for d in accepted] == ["C0USDT", "C1USDT"]
    assert len(skipped) == 3


def test_i7_third_same_sector_signal_skipped_including_unknown():
    items = [
        (SimpleNamespace(symbol="BBCA.JK", confidence_score=90.0), "Financials"),
        (SimpleNamespace(symbol="BBRI.JK", confidence_score=85.0), "Financials"),
        (SimpleNamespace(symbol="BMRI.JK", confidence_score=80.0), "Financials"),
        (SimpleNamespace(symbol="UNKN1.JK", confidence_score=88.0), None),
        (SimpleNamespace(symbol="UNKN2.JK", confidence_score=84.0), ""),
        (SimpleNamespace(symbol="UNKN3.JK", confidence_score=79.0), None),
    ]
    accepted, skipped = apply_idx_sector_cap(items, max_per_sector=2, enabled=True)
    acc_syms = [d.symbol for d, _ in accepted]
    skip_syms = [d.symbol for d, _ in skipped]
    assert "BBCA.JK" in acc_syms and "BBRI.JK" in acc_syms and "BMRI.JK" in skip_syms
    assert "UNKN1.JK" in acc_syms and "UNKN2.JK" in acc_syms and "UNKN3.JK" in skip_syms


def test_i1_partial_idx_1d_bar_dropped_before_1615_wib():
    # Wednesday 2026-01-07 14:00 WIB -> today's bar must be dropped; at 16:30 WIB -> kept
    d1 = int(datetime(2026, 1, 6, 9, 0, tzinfo=WIB).astimezone(timezone.utc).timestamp() * 1000)
    d2 = int(datetime(2026, 1, 7, 9, 0, tzinfo=WIB).astimezone(timezone.utc).timestamp() * 1000)
    df = pd.DataFrame(
        {
            "ts_ms": [d1, d2],
            "open": [1000.0, 1010.0],
            "high": [1020.0, 1030.0],
            "low": [990.0, 1005.0],
            "close": [1010.0, 1025.0],
            "volume": [1000.0, 500.0],
        }
    )
    before_close = drop_partial_idx_1d_bar(df, now_wib=datetime(2026, 1, 7, 14, 0, tzinfo=WIB))
    assert len(before_close) == 1
    after_close = drop_partial_idx_1d_bar(df, now_wib=datetime(2026, 1, 7, 16, 30, tzinfo=WIB))
    assert len(after_close) == 2


def test_i4_resample_weekly_only_completed_weeks():
    # Week 1: Mon 2026-01-05 .. Fri 2026-01-09 (completed)
    # Week 2: Mon 2026-01-12 .. Wed 2026-01-14 (in progress when now_wib = Wed 2026-01-14 18:00 WIB)
    dates = [
        datetime(2026, 1, 5, 9, 0, tzinfo=WIB),
        datetime(2026, 1, 6, 9, 0, tzinfo=WIB),
        datetime(2026, 1, 7, 9, 0, tzinfo=WIB),
        datetime(2026, 1, 8, 9, 0, tzinfo=WIB),
        datetime(2026, 1, 9, 9, 0, tzinfo=WIB),
        datetime(2026, 1, 12, 9, 0, tzinfo=WIB),
        datetime(2026, 1, 13, 9, 0, tzinfo=WIB),
        datetime(2026, 1, 14, 9, 0, tzinfo=WIB),
    ]
    df = pd.DataFrame(
        {
            "ts_ms": [int(d.astimezone(timezone.utc).timestamp() * 1000) for d in dates],
            "open": [100, 102, 104, 103, 105, 110, 112, 114],
            "high": [103, 105, 108, 106, 109, 113, 115, 118],
            "low": [99, 101, 102, 100, 104, 109, 111, 113],
            "close": [102, 104, 103, 105, 108, 112, 114, 117],
            "volume": [10, 20, 30, 40, 50, 15, 25, 35],
        }
    )
    w_mid = resample_weekly(df, now_wib=datetime(2026, 1, 14, 18, 0, tzinfo=WIB))
    assert len(w_mid) == 1, "In-progress week must NOT be emitted"
    assert float(w_mid["open"].iloc[0]) == 100.0
    assert float(w_mid["high"].iloc[0]) == 109.0
    assert float(w_mid["low"].iloc[0]) == 99.0
    assert float(w_mid["close"].iloc[0]) == 108.0
    assert float(w_mid["volume"].iloc[0]) == 150.0
