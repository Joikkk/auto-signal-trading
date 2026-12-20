"""Unit tests for v1.1 Tahap B §6.1 foundations (B4–B8)."""
from __future__ import annotations

import pandas as pd

from engine.indicators.sr_detector import build_sr_zones
from engine.indicators.ta_core import add_core_indicators


def _make_stepped_pivot_df(atr_val: float = 10.0) -> pd.DataFrame:
    """Builds a synthetic OHLCV DataFrame with stepped swing highs spaced by 0.4 * ATR
    (which would chain into a > 2 ATR wide zone under last-element clustering)."""
    rows = []
    # Create 6 swing peaks at 100, 104, 108, 112, 116, 120 (0.4 ATR apart, total span 2.0 ATR)
    base = 90.0
    peaks = [100.0, 104.0, 108.0, 112.0, 116.0, 120.0]
    ts = 1_700_000_000_000
    for peak in peaks:
        # 5 bars leading up
        for _ in range(5):
            rows.append((ts, base, base + 2.0, base - 2.0, base, 1000.0, atr_val))
            ts += 3600_000
        # Peak bar
        rows.append((ts, base, peak, base - 1.0, base + 1.0, 1000.0, atr_val))
        ts += 3600_000
    # Trailing 6 bars so last peak is confirmed (window_n=5)
    for _ in range(6):
        rows.append((ts, base, base + 2.0, base - 2.0, base, 1000.0, atr_val))
        ts += 3600_000
    return pd.DataFrame(rows, columns=["ts_ms", "open", "high", "low", "close", "volume", "atr_14"])


def test_b4_sr_clustering_mean_and_max_width_atr():
    atr_val = 10.0
    df = _make_stepped_pivot_df(atr_val=atr_val)
    zones = build_sr_zones(df, window_n=5, merge_atr_mult=0.5, max_zone_width_atr=1.0)
    assert len(zones) >= 2, "Stepped pivots spanning 2 ATR must split into multiple zones"
    for z in zones:
        assert (z.high - z.low) <= 1.0 * atr_val + 1e-9, f"Zone width {z.high - z.low} exceeded 1 ATR"


def test_b6_vol_ma_20_excludes_current_candle():
    n = 25
    vols = [100.0] * (n - 1) + [200.0]
    df = pd.DataFrame(
        {
            "ts_ms": [1_700_000_000_000 + i * 3600_000 for i in range(n)],
            "open": [100.0] * n,
            "high": [101.0] * n,
            "low": [99.0] * n,
            "close": [100.5] * n,
            "volume": vols,
        }
    )
    out = add_core_indicators(df)
    assert pd.isna(out["vol_ma_20"].iloc[19]), "Need 20 prior candles before vol_ma_20 is valid"
    assert abs(float(out["vol_ma_20"].iloc[-1]) - 100.0) < 1e-9
    assert abs(float(out["vol_ratio"].iloc[-1]) - 2.0) < 1e-9


def test_b7_duplicate_candle_rejected_and_unique_violation_handled():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from engine.storage.supabase_repo import SupabaseRepo
    from engine.strategies.multi_strategy import SignalDraft
    from engine.strategies.risk_manager import TradePlan

    class _FakeTable:
        def __init__(self, rows, raise_unique=False):
            self._rows = rows
            self._raise_unique = raise_unique
            self._filters = []
            self._mode = "select"
            self._payload = None

        def select(self, *_a, **_kw):
            self._mode = "select"
            self._filters = []
            return self

        def insert(self, payload):
            self._mode = "insert"
            self._payload = payload
            return self

        def eq(self, col, val):
            self._filters.append(("eq", col, val))
            return self

        def in_(self, col, vals):
            self._filters.append(("in", col, vals))
            return self

        def gte(self, col, val):
            self._filters.append(("gte", col, val))
            return self

        def limit(self, _n):
            return self

        def execute(self):
            if self._mode == "insert":
                if self._raise_unique:
                    raise Exception('duplicate key value violates unique constraint "signals_one_per_candle" (23505)')
                row = dict(self._payload, id="sig-1")
                self._rows.append(row)
                return SimpleNamespace(data=[row])
            matched = []
            for r in self._rows:
                ok = True
                for op, col, val in self._filters:
                    if op == "eq" and r.get(col) != val:
                        ok = False
                    elif op == "in" and r.get(col) not in val:
                        ok = False
                    elif op == "gte" and str(r.get(col, "")) < str(val):
                        ok = False
                if ok:
                    matched.append(r)
            return SimpleNamespace(data=matched)

    class _FakeClient:
        def __init__(self, rows, raise_unique=False):
            self._rows = rows
            self._raise_unique = raise_unique

        def table(self, name):
            if name == "signals":
                return _FakeTable(self._rows, raise_unique=self._raise_unique)
            return _FakeTable([])

    ts_ms = 1_700_000_000_000
    candle_iso = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).isoformat()
    existing = [
        {
            "id": "existing-1",
            "asset_id": "asset-1",
            "strategy_type": "intraday",
            "direction": "LONG",
            "candle_time": candle_iso,
            "validity_status": "EXPIRED",
            "created_at": "2020-01-01T00:00:00+00:00",
        }
    ]
    repo = SupabaseRepo.__new__(SupabaseRepo)
    repo.client = _FakeClient(existing)
    assert repo.has_active_or_cooldown_signal("asset-1", "intraday", "LONG", 120, candle_ts_ms=ts_ms) is True
    assert repo.has_active_or_cooldown_signal("asset-1", "intraday", "LONG", 120, candle_ts_ms=ts_ms + 900_000) is False

    # Unique violation on insert returns None gracefully without raising
    repo_dup = SupabaseRepo.__new__(SupabaseRepo)
    repo_dup.client = _FakeClient([], raise_unique=True)
    draft = SignalDraft(
        market="crypto",
        symbol="BTCUSDT",
        strategy_type="intraday",
        direction="LONG",
        timeframe="15m",
        strategy_version="v1.1.0-dev.1",
        is_delayed_beta=False,
        tech_score=75.0,
        context_score=50.0,
        confidence_score=75.0,
        candle_ts_ms=ts_ms,
        plan=TradePlan(100.0, 99.0, 100.0, 98.0, 103.0, 105.0, 108.0, 1.5, 2.0, 2.0, 2.5),
        rule_breakdown={},
        chart_overlays={},
    )
    now = datetime.now(timezone.utc)
    res = repo_dup.insert_signal_with_perf(
        asset_id="asset-1",
        draft=draft,
        data_delay_seconds=0,
        expires_at=now,
        max_hold_until=now,
    )
    assert res is None


def test_b8_crypto_watchlist_tier_no_notifications_and_idx_skip():
    import asyncio
    from types import SimpleNamespace
    from engine.notifications.dispatcher import dispatch_new_signal_notifications
    from engine.runners.main import classify_crypto_tier, is_idx_eligible_for_eval
    from engine.strategies.multi_strategy import SignalDraft
    from engine.strategies.risk_manager import TradePlan

    assert classify_crypto_tier(4_999_999.0, 5_000_000.0) == "watchlist"
    assert classify_crypto_tier(5_000_000.0, 5_000_000.0) == "signal"
    assert classify_crypto_tier(None, 5_000_000.0) == "watchlist"

    # Watchlist tier must not trigger inbox or Telegram notifications
    called = {"inbox": 0, "prefs": 0}

    class _MockRepo:
        def fetch_all_user_preferences(self):
            called["prefs"] += 1
            return [{"user_id": "u1", "telegram_enabled": True, "telegram_chat_id": "123"}]

        def insert_inbox_notification(self, **_kw):
            called["inbox"] += 1

    wl_draft = SignalDraft(
        market="crypto",
        symbol="SMALLUSDT",
        strategy_type="intraday",
        direction="LONG",
        timeframe="15m",
        strategy_version="v1.1.0-dev.1",
        is_delayed_beta=False,
        tech_score=80.0,
        context_score=80.0,
        confidence_score=80.0,
        candle_ts_ms=1_700_000_000_000,
        plan=TradePlan(1.0, 0.99, 1.0, 0.95, 1.08, 1.13, 1.20, 1.6, 5.0, 0.05, 2.0),
        rule_breakdown={},
        chart_overlays={},
        tier="watchlist",
    )
    asyncio.run(
        dispatch_new_signal_notifications(
            repo=_MockRepo(),  # type: ignore[arg-type]
            asset_id="a1",
            signal_id="s1",
            draft=wl_draft,
            cooldown_minutes=60,
        )
    )
    assert called["prefs"] == 0 and called["inbox"] == 0

    idx_cfg = {"exclude_fca": True, "min_price_idr": 51, "min_avg_daily_value_20d_idr": 1_000_000_000}
    assert is_idx_eligible_for_eval(SimpleNamespace(is_fca=True, last_price=500, avg_daily_value=5e9), idx_cfg) is False
    assert is_idx_eligible_for_eval(SimpleNamespace(is_fca=False, last_price=50, avg_daily_value=5e9), idx_cfg) is False
    assert is_idx_eligible_for_eval(SimpleNamespace(is_fca=False, last_price=500, avg_daily_value=5e8), idx_cfg) is False
    assert is_idx_eligible_for_eval(SimpleNamespace(is_fca=False, last_price=500, avg_daily_value=2e9), idx_cfg) is True
