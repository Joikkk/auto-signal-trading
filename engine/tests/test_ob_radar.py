from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from engine.indicators.ob_radar_indicators import (
    OB_SOURCE_BREAKER,
    OB_SOURCE_DETECTOR,
    OB_SOURCE_LUXALGO,
    DetectedOB,
    compute_adx_di,
    compute_ema_stack,
    compute_ichimoku,
    compute_stoch_rsi,
    detect_ob_breaker_blocks,
    detect_ob_smc_luxalgo,
    detect_ob_volume_detector,
)
from engine.notifications.telegram_bot import format_ob_radar_telegram_message
from engine.runners.main import _publish_drafts
from engine.strategies.ob_radar import (
    RADAR_TF_GROUPS,
    ObCluster,
    ObRadarItem,
    annotate_non_merged_ob_boxes,
    build_radar_alert_dedup_key,
    classify_ob_reaction,
    cluster_ob_zones,
    detect_ltf_choch_close_body,
    evaluate_ltf_choch_state_machine,
    filter_radar_items,
    group_radar_items_by_tf,
    make_detected_ob_id,
    select_first_hit_ob_lock,
    select_top_n_liquid_symbols,
    should_emit_radar_alert,
    sort_radar_items_for_group,
    split_active_hit_and_context_obs,
    trim_overlapping_ob,
)


def _make_df(closes: list[float], *, spread: float = 0.5, step_ms: int = 900_000, vols: list[float] | None = None) -> pd.DataFrame:
    n = len(closes)
    opens = [closes[0]] + closes[:-1]
    highs = [max(o, c) + spread for o, c in zip(opens, closes)]
    lows = [min(o, c) - spread for o, c in zip(opens, closes)]
    ts = [1_700_000_000_000 + i * step_ms for i in range(n)]
    v = vols if vols is not None else [1000.0] * n
    return pd.DataFrame(
        {"ts_ms": ts, "open": opens, "high": highs, "low": lows, "close": closes, "volume": v}
    )


def test_timeframe_groups_strictly_2h_h4_d1_without_h1_m5() -> None:
    assert set(RADAR_TF_GROUPS.keys()) == {"2H", "H4", "D1"}
    assert RADAR_TF_GROUPS["2H"] == ("2h", "15m")
    assert RADAR_TF_GROUPS["H4"] == ("4h", "15m")
    assert RADAR_TF_GROUPS["D1"] == ("1d", "1h")


def test_ob_scoring_caps_one_point_per_indicator_max_3_of_3() -> None:
    detected = [
        DetectedOB(source=OB_SOURCE_LUXALGO, direction="BULLISH", low=100.0, high=102.0, origin_ts_ms=1000, origin_idx=10, subtype="internal"),
        DetectedOB(source=OB_SOURCE_LUXALGO, direction="BULLISH", low=100.2, high=101.8, origin_ts_ms=1001, origin_idx=11, subtype="swing"),
        DetectedOB(source=OB_SOURCE_BREAKER, direction="BULLISH", low=100.5, high=102.3, origin_ts_ms=1002, origin_idx=12),
        DetectedOB(source=OB_SOURCE_DETECTOR, direction="BULLISH", low=99.8, high=101.5, origin_ts_ms=1003, origin_idx=13),
    ]
    clusters = cluster_ob_zones(detected, htf_atr=2.0, merge_tol_atr=0.5)
    assert len(clusters) == 1
    assert clusters[0].ob_score == 3
    assert clusters[0].sources == {OB_SOURCE_BREAKER, OB_SOURCE_DETECTOR, OB_SOURCE_LUXALGO}

    # Two SMC_LUXALGO OBs alone must score only 1/3 (never 2/3)
    lux_only = cluster_ob_zones(detected[:2], htf_atr=2.0, merge_tol_atr=0.5)
    assert len(lux_only) == 1
    assert lux_only[0].ob_score == 1


def test_two_stage_bounce_in_range_bounce_choch_and_broken() -> None:
    # Build an HTF dataframe where latest bar is healthy above bullish OB [100, 102]
    htf_df = _make_df([105.0 + i * 0.1 for i in range(40)], spread=0.4, step_ms=14_400_000)
    cl = ObCluster(
        direction="BULLISH",
        low=100.0,
        high=102.0,
        origin_ts_ms=1_700_000_000_000,
        sources={OB_SOURCE_BREAKER, OB_SOURCE_LUXALGO},
    )

    # 1) IN_RANGE: price inside [100, 102]
    ltf_in = _make_df([104.0] * 15 + [101.2], spread=0.3)
    st_in, _, _ = classify_ob_reaction(cl, htf_df=htf_df, ltf_df=ltf_in, last_price=101.2, htf_atr=1.5, ltf_atr=0.8)
    assert st_in == "IN_RANGE"

    # 2) Wick-only bounce (close body stays inside OB) must NOT become BOUNCE
    ltf_wick = _make_df([104.0] * 14 + [101.0, 101.8], spread=0.3)
    ltf_wick.loc[ltf_wick.index[-1], "high"] = 104.5  # long upper wick, close still 101.8 inside OB
    st_wick, _, _ = classify_ob_reaction(cl, htf_df=htf_df, ltf_df=ltf_wick, last_price=101.8, htf_atr=1.5, ltf_atr=0.8)
    assert st_wick == "IN_RANGE"

    # 3) BOUNCE (Stage 1): touched OB, close body exits >= 0.25 ATR above 102, NO CHoCH yet
    ltf_bounce = _make_df([106.0] * 12 + [103.5, 101.2, 102.8], spread=0.3)
    st_b, b_dist, ch_b = classify_ob_reaction(
        cl, htf_df=htf_df, ltf_df=ltf_bounce, last_price=102.8, htf_atr=1.5, ltf_atr=0.8, bounce_min_atr=0.25
    )
    assert st_b == "BOUNCE"
    assert b_dist is not None and b_dist >= 0.25
    assert ch_b.confirmed is False

    # 4) BOUNCE_WITH_CHOCH (Stage 2): downtrend into OB -> genuine 3L/3R swing high pivot (104.8) -> close body breaks pivot + ATR
    ltf_closes = [
        112.0, 110.0, 108.0, 106.5, 105.5, 104.2, 103.8, 103.4,
        103.0, 103.3, 104.8, 103.2, 102.4, 101.2,  # genuine pivot-3 high at idx 10 (104.8), touch OB at idx 13 (101.2)
        102.5, 103.6, 104.2, 106.5,                 # strong close body breakout above 104.8 + ATR
    ]
    ltf_choch = _make_df(ltf_closes, spread=0.25)
    st_c, _, ch_c = classify_ob_reaction(
        cl,
        htf_df=htf_df,
        ltf_df=ltf_choch,
        last_price=106.5,
        htf_atr=1.5,
        ltf_atr=0.8,
        bounce_min_atr=0.25,
        choch_min_atr=0.20,
    )
    assert st_c == "BOUNCE_WITH_CHOCH"
    assert ch_c.confirmed is True
    assert ch_c.choch_level is not None
    assert ch_c.choch_atr_dist is not None and ch_c.choch_atr_dist >= 0.20

    # 5) BROKEN: HTF body close breaks below OB low (or breaker flag set)
    htf_broken = htf_df.copy()
    htf_broken.loc[htf_broken.index[-1], "open"] = 100.5
    htf_broken.loc[htf_broken.index[-1], "close"] = 99.0
    st_brk, _, _ = classify_ob_reaction(cl, htf_df=htf_broken, ltf_df=ltf_bounce, last_price=99.0, htf_atr=1.5, ltf_atr=0.8)
    assert st_brk == "BROKEN"

    # Breaker flag from OB Source #1 forces BROKEN even if price retests
    cl_breaker = ObCluster(
        direction="BULLISH", low=100.0, high=102.0, origin_ts_ms=1_700_000_000_000,
        sources={OB_SOURCE_BREAKER}, is_breaker=True,
    )
    st_brkr, _, _ = classify_ob_reaction(cl_breaker, htf_df=htf_df, ltf_df=ltf_in, last_price=101.2, htf_atr=1.5, ltf_atr=0.8)
    assert st_brkr == "BROKEN"


def test_choch_atr_filter_rejects_micro_breakout() -> None:
    ltf_closes = [
        112.0, 111.0, 110.0, 109.0, 108.0, 107.0, 106.0, 105.0,
        104.0, 103.5, 104.8, 103.2, 102.4, 101.2,
        102.5, 103.6, 104.5, 105.08,  # barely above 105.05 high, < 0.20 * ATR(2.0) = 0.40
    ]
    df = _make_df(ltf_closes, spread=0.25)
    res = detect_ltf_choch_close_body(df, direction="BULLISH", touch_idx=13, ltf_atr=2.0, choch_min_atr=0.20)
    assert res.confirmed is False


def test_per_timeframe_grouping_and_pinning_order() -> None:
    def _mk(sym: str, group: str, state: str, score: int) -> ObRadarItem:
        htf, ltf = RADAR_TF_GROUPS[group]
        return ObRadarItem(
            radar_key=f"{sym}:{group}:BULLISH",
            ob_id=f"ob-{sym}-{group}",
            symbol=sym,
            tf_group=group,
            htf=htf,
            ltf=ltf,
            direction="BULLISH",
            ob_score=score,
            sources_hit=[OB_SOURCE_BREAKER][:score],
            reaction_state=state,
            is_breaker=(state == "BROKEN"),
            ob_low=100.0,
            ob_high=102.0,
            origin_ts_ms=1_700_000_000_000,
            last_price=101.0,
            htf_atr=1.0,
            ltf_atr=0.5,
            bounce_atr_dist=0.5,
            choch_level=103.0 if state == "BOUNCE_WITH_CHOCH" else None,
            choch_ts_ms=1_700_000_900_000 if state == "BOUNCE_WITH_CHOCH" else None,
            choch_atr_dist=0.4 if state == "BOUNCE_WITH_CHOCH" else None,
            trend_label="UP",
            ema_21=102.0,
            ema_50=101.0,
            ema_200=99.0,
            ema_alignment="BULL_FULL",
            adx=28.0,
            plus_di=30.0,
            minus_di=12.0,
            adx_regime="STRONG_TREND",
            ichimoku={"context": "Harga di atas Kumo hijau"},
            stoch_rsi_k=18.0,
            stoch_rsi_d=22.0,
            stoch_rsi_label="OVERSOLD",
            context_hint="Pantulan OB searah tren UP",
            updated_at=datetime.now(timezone.utc).isoformat(),
        )

    items = [
        _mk("AAA", "H4", "IN_RANGE", 1),
        _mk("BBB", "H4", "BOUNCE", 1),
        _mk("CCC", "H4", "BOUNCE_WITH_CHOCH", 2),
        _mk("DDD", "H4", "BOUNCE_WITH_CHOCH", 3),
        _mk("EEE", "H4", "BOUNCE", 3),
        _mk("FFF", "H4", "IN_RANGE", 3),
        _mk("GGG", "H4", "BROKEN", 3),
        _mk("HHH", "2H", "BOUNCE", 2),
        _mk("III", "D1", "BOUNCE_WITH_CHOCH", 3),
    ]
    grouped = group_radar_items_by_tf(items)
    assert [x.symbol for x in grouped["H4"]] == ["DDD", "CCC", "EEE", "BBB", "FFF", "AAA", "GGG"]
    assert [x.symbol for x in grouped["2H"]] == ["HHH"]
    assert [x.symbol for x in grouped["D1"]] == ["III"]

    # Telegram concise HTML format + footer check (with & without CHoCH)
    msg_2h = format_ob_radar_telegram_message(grouped["2H"][0], "https://app.example")
    msg_d1 = format_ob_radar_telegram_message(grouped["D1"][0], "https://app.example")
    assert "🔔 <b>HHH</b> · 2H · Bullish OB (<code>2/3</code> · Bounce)" in msg_2h
    assert "1/2" not in msg_2h and "2/2" not in msg_2h
    assert "Wait CHoCH LTF" in msg_2h
    assert "🔥 <b>III</b> · D1 · Bullish OB (<code>3/3</code> · CHoCH <code>1/2</code> ✅)" in msg_d1
    assert "CHoCH: <code>103</code> (+0.40 ATR)" in msg_d1
    assert "Stoch <code>18/22</code>" in msg_d1
    assert '<a href="https://app.example/chart/III' in msg_d1
    assert "&amp;obLow=" in msg_d1
    assert "<i>Bukan rekomendasi investasi.</i>" in msg_2h
    assert "<i>Bukan rekomendasi investasi.</i>" in msg_d1


def test_telegram_anti_spam_dedup_and_stage_transitions() -> None:
    now = 1_700_000_000.0
    # IN_RANGE -> BOUNCE emits
    assert should_emit_radar_alert(prev_state="IN_RANGE", new_state="BOUNCE", last_sent_ts=None, now_ts=now) is True
    # BOUNCE -> BOUNCE does NOT re-emit
    assert should_emit_radar_alert(prev_state="BOUNCE", new_state="BOUNCE", last_sent_ts=None, now_ts=now) is False
    # BOUNCE -> BOUNCE_WITH_CHOCH emits (stage 2 transition)
    assert should_emit_radar_alert(prev_state="BOUNCE", new_state="BOUNCE_WITH_CHOCH", last_sent_ts=None, now_ts=now) is True
    # Cooldown blocks duplicate alert within 240m
    assert should_emit_radar_alert(
        prev_state="IN_RANGE", new_state="BOUNCE", last_sent_ts=now - 600.0, now_ts=now, cooldown_minutes=240
    ) is False
    # After cooldown expires, allowed again
    assert should_emit_radar_alert(
        prev_state="IN_RANGE", new_state="BOUNCE", last_sent_ts=now - 241 * 60.0, now_ts=now, cooldown_minutes=240
    ) is True
    # IN_RANGE and BROKEN never trigger bounce Telegram alerts
    assert should_emit_radar_alert(prev_state=None, new_state="IN_RANGE", last_sent_ts=None, now_ts=now) is False
    assert should_emit_radar_alert(prev_state="IN_RANGE", new_state="BROKEN", last_sent_ts=None, now_ts=now) is False
    # Dedup key includes symbol + tf_group + ob_id + stage
    k1 = build_radar_alert_dedup_key("BTCUSDT", "H4", "abc123", "BOUNCE")
    k2 = build_radar_alert_dedup_key("BTCUSDT", "H4", "abc123", "BOUNCE_WITH_CHOCH")
    assert k1 != k2


def test_native_indicators_and_pine_ports_smoke() -> None:
    # 120-bar trending + oscillating series
    xs = [100.0 + i * 0.4 + 2.0 * np.sin(i / 4.0) for i in range(120)]
    vols = [1000.0 + (5000.0 if i % 13 == 0 else 0.0) for i in range(120)]
    df = _make_df(xs, spread=0.6, vols=vols)

    stoch = compute_stoch_rsi(df["close"])
    assert 0.0 <= stoch.k <= 100.0 and 0.0 <= stoch.d <= 100.0
    assert stoch.label in {"OVERSOLD", "OVERBOUGHT", "NEUTRAL"}

    ichi = compute_ichimoku(df)
    assert ichi.price_vs_kumo in {"ABOVE_KUMO", "INSIDE_KUMO", "BELOW_KUMO"}
    assert ichi.kumo_twist in {"BULLISH_TWIST", "BEARISH_TWIST", "NONE"}

    adx_s = compute_adx_di(df)
    assert adx_s.adx >= 0.0
    assert adx_s.regime in {"STRONG_TREND", "WEAK_TREND", "SIDEWAYS"}

    ema_s = compute_ema_stack(df["close"])
    assert ema_s.alignment == "BULL_FULL"

    # Smoke test all 3 OB detectors run causally without errors
    _ = detect_ob_breaker_blocks(df)
    _ = detect_ob_volume_detector(df)
    _ = detect_ob_smc_luxalgo(df)


def test_publish_drafts_hard_disabled_in_ob_radar_mode() -> None:
    class _DummyRepo:
        pass

    res = asyncio.run(
        _publish_drafts(
            repo=_DummyRepo(),  # type: ignore[arg-type]
            asset_id="asset-1",
            drafts=[object()],
            params={"ob_radar": {"disable_all_signal_calls": True}},
        )
    )
    assert res == 0


def test_ob_box_merging_3of3_partial_and_non_overlap() -> None:
    # 3/3 full/partial overlap -> MUST merge into 1 unified box with union range [min(low), max(high)]
    overlapping = [
        DetectedOB(source=OB_SOURCE_BREAKER, direction="BULLISH", low=100.0, high=102.0, origin_ts_ms=1000, origin_idx=10),
        DetectedOB(source=OB_SOURCE_DETECTOR, direction="BULLISH", low=101.2, high=103.5, origin_ts_ms=1005, origin_idx=11),
        DetectedOB(source=OB_SOURCE_LUXALGO, direction="BULLISH", low=99.5, high=101.0, origin_ts_ms=1002, origin_idx=12),
    ]
    merged_3 = cluster_ob_zones(overlapping, htf_atr=1.0, merge_tol_atr=0.25)
    assert len(merged_3) == 1
    assert merged_3[0].ob_score == 3
    assert merged_3[0].low == pytest.approx(99.5)
    assert merged_3[0].high == pytest.approx(103.5)

    # Partial overlap (2 sources) + separate non-overlapping box (1 source) -> MUST produce 2 distinct boxes
    mixed = [
        DetectedOB(source=OB_SOURCE_BREAKER, direction="BULLISH", low=100.0, high=102.0, origin_ts_ms=2000, origin_idx=20),
        DetectedOB(source=OB_SOURCE_DETECTOR, direction="BULLISH", low=101.8, high=103.0, origin_ts_ms=2001, origin_idx=21),
        DetectedOB(source=OB_SOURCE_LUXALGO, direction="BULLISH", low=120.0, high=122.0, origin_ts_ms=2002, origin_idx=22),
    ]
    merged_mixed = cluster_ob_zones(mixed, htf_atr=1.0, merge_tol_atr=0.25)
    assert len(merged_mixed) == 2
    by_low = sorted(merged_mixed, key=lambda c: c.low)
    assert by_low[0].ob_score == 2
    assert by_low[0].low == pytest.approx(100.0) and by_low[0].high == pytest.approx(103.0)
    assert by_low[1].ob_score == 1
    assert by_low[1].low == pytest.approx(120.0) and by_low[1].high == pytest.approx(122.0)


def test_ob_radar_db_payload_has_no_long_short_call_fields() -> None:
    item = ObRadarItem(
        radar_key="BTCUSDT:H4:BULLISH",
        ob_id="ob-test",
        symbol="BTCUSDT",
        tf_group="H4",
        htf="4h",
        ltf="15m",
        direction="BULLISH",
        ob_score=3,
        sources_hit=[OB_SOURCE_BREAKER, OB_SOURCE_DETECTOR, OB_SOURCE_LUXALGO],
        reaction_state="BOUNCE_WITH_CHOCH",
        is_breaker=False,
        ob_low=90000.0,
        ob_high=91000.0,
        origin_ts_ms=1_700_000_000_000,
        last_price=92000.0,
        htf_atr=800.0,
        ltf_atr=250.0,
        bounce_atr_dist=0.9,
        choch_level=91500.0,
        choch_ts_ms=1_700_003_600_000,
        choch_atr_dist=0.5,
        trend_label="UP",
        ema_21=91500.0,
        ema_50=90500.0,
        ema_200=88000.0,
        ema_alignment="BULL_FULL",
        adx=29.0,
        plus_di=32.0,
        minus_di=14.0,
        adx_regime="STRONG_TREND",
        ichimoku={"context": "Harga di atas Kumo hijau"},
        stoch_rsi_k=24.0,
        stoch_rsi_d=21.0,
        stoch_rsi_label="NEUTRAL",
        context_hint="Pantulan OB 3/3 + konfirmasi CHoCH LTF",
        updated_at=datetime.now(timezone.utc).isoformat(),
        ltf_ob={"low": 90200.0, "high": 90600.0, "direction": "BULLISH", "origin_ts_ms": 1_700_001_000_000, "ob_score": 1},
        htf_merged_obs=[{"low": 90000.0, "high": 91000.0, "direction": "BULLISH", "ob_score": 3}],
    )
    row = item.to_db_row()
    forbidden = {"entry_min", "entry_max", "stop_loss", "tp1", "tp2", "tp3", "initial_rr", "live_rr", "recommendation"}
    assert forbidden.isdisjoint(row.keys())
    assert forbidden.isdisjoint((row.get("checklist_json") or {}).keys())
    assert row["checklist_json"]["ltf_ob"]["low"] == 90200.0
    assert len(row["checklist_json"]["htf_merged_obs"]) == 1


def test_strict_multifaceted_filters_and_pinning_compliance() -> None:
    def _mk(sym: str, group: str, state: str, score: int, direction: str, trend: str) -> ObRadarItem:
        htf, ltf = RADAR_TF_GROUPS[group]
        return ObRadarItem(
            radar_key=f"{sym}:{group}:{direction}",
            ob_id=f"ob-{sym}",
            symbol=sym,
            tf_group=group,
            htf=htf,
            ltf=ltf,
            direction=direction,
            ob_score=score,
            sources_hit=[OB_SOURCE_BREAKER][:score],
            reaction_state=state,
            is_breaker=False,
            ob_low=100.0,
            ob_high=102.0,
            origin_ts_ms=1_700_000_000_000,
            last_price=101.0,
            htf_atr=1.0,
            ltf_atr=0.5,
            bounce_atr_dist=0.5,
            choch_level=None,
            choch_ts_ms=None,
            choch_atr_dist=None,
            trend_label=trend,
            ema_21=102.0,
            ema_50=101.0,
            ema_200=99.0,
            ema_alignment="BULL_FULL",
            adx=26.0,
            plus_di=28.0,
            minus_di=14.0,
            adx_regime="STRONG_TREND",
            ichimoku={},
            stoch_rsi_k=50.0,
            stoch_rsi_d=50.0,
            stoch_rsi_label="NEUTRAL",
            context_hint="non-call",
            updated_at=datetime.now(timezone.utc).isoformat(),
        )

    dataset = [
        _mk("PIN_SIDEWAYS", "H4", "BOUNCE_WITH_CHOCH", 3, "BULLISH", "SIDEWAYS"),  # pinned item, MUST be excluded by UP/DOWN & 1/3
        _mk("PIN_BEAR", "H4", "BOUNCE_WITH_CHOCH", 2, "BEARISH", "DOWN"),
        _mk("BULL_UP_1", "H4", "IN_RANGE", 1, "BULLISH", "UP"),
        _mk("BULL_UP_2", "H4", "BOUNCE", 2, "BULLISH", "UP"),
        _mk("BULL_UP_3", "H4", "IN_RANGE", 3, "BULLISH", "UP"),
        _mk("BULL_SW_2", "H4", "IN_RANGE", 2, "BULLISH", "SIDEWAYS"),
        _mk("BEAR_SW_1", "H4", "BOUNCE", 1, "BEARISH", "SIDEWAYS"),
        _mk("OTHER_TF", "D1", "BOUNCE_WITH_CHOCH", 1, "BULLISH", "UP"),
    ]

    # 1) Clicking 1/3 ONLY must NOT include 2/3 or 3/3 (nor pinned 3/3 item)
    only_1 = filter_radar_items(dataset, tf_group="H4", ob_scores=[1])
    assert [x.symbol for x in only_1] == ["BEAR_SW_1", "BULL_UP_1"]
    assert all(x.ob_score == 1 for x in only_1)

    # 2) Multi-select 1/3 + 2/3 uses OR within dimension, excludes 3/3
    one_or_two = filter_radar_items(dataset, tf_group="H4", ob_scores=[1, 2])
    assert all(x.ob_score in {1, 2} for x in one_or_two)
    assert "PIN_SIDEWAYS" not in {x.symbol for x in one_or_two}
    assert "BULL_UP_3" not in {x.symbol for x in one_or_two}

    # 3) Uptrend STRICTLY excludes SIDEWAYS and DOWN (even if BOUNCE_WITH_CHOCH!)
    up_only = filter_radar_items(dataset, tf_group="H4", trend_direction="UP")
    assert {x.symbol for x in up_only} == {"BULL_UP_1", "BULL_UP_2", "BULL_UP_3"}
    assert all(x.trend_label == "UP" for x in up_only)

    # 4) Downtrend STRICTLY excludes SIDEWAYS and UP
    down_only = filter_radar_items(dataset, tf_group="H4", trend_direction="DOWN")
    assert [x.symbol for x in down_only] == ["PIN_BEAR"]

    # 5) Combined AND: Bullish OB + Uptrend + 2/3
    combo = filter_radar_items(dataset, tf_group="H4", ob_scores=[2], ob_direction="BULLISH", trend_direction="UP")
    assert [x.symbol for x in combo] == ["BULL_UP_2"]

    # 6) Impossible combo returns empty list (no forced pin)
    empty = filter_radar_items(dataset, tf_group="H4", ob_scores=[3], ob_direction="BEARISH", trend_direction="UP")
    assert empty == []


def test_trump_usdt_4h_active_hit_scoring_prevents_mega_box() -> None:
    """
    Regression test for TRUMP/USDT 4H (~0.768):
    - Current price 0.768 is actively inside OB_BREAKER [0.764, 0.785] and SMC_LUXALGO
      (both internal [0.762, 0.780] and swing [0.760, 0.790] -> combined 1 point).
    - OB_DETECTOR has 3 non-hit boxes at upper [0.99, 1.11], mid [0.81, 0.86], lower [0.72, 0.75].
    Expected:
    - ob_score == 2 (2/3, NOT 3/3)
    - hit_clusters has 1 tight merged box (high <= 0.795, NEVER a mega-box 0.764-1.11)
    - SMC_LUXALGO subtypes preserve both internal & swing while counting as 1 point
    - context_clusters keeps the 3 non-hit OB_DETECTOR boxes separate
    """
    htf_df = _make_df([0.78 - i * 0.0003 for i in range(40)], spread=0.005, step_ms=14_400_000)
    # Keep latest HTF candle open/close near 0.768 (not breaking below 0.760)
    htf_df.loc[htf_df.index[-1], "open"] = 0.770
    htf_df.loc[htf_df.index[-1], "close"] = 0.768
    htf_df.loc[htf_df.index[-1], "high"] = 0.775
    htf_df.loc[htf_df.index[-1], "low"] = 0.765

    # Recent LTF candles oscillate tightly around 0.766 - 0.772 (never touching 0.75, 0.81, or 0.99)
    ltf_df = _make_df([0.771, 0.770, 0.769, 0.768, 0.767, 0.768] * 4, spread=0.002, step_ms=900_000)

    detected = [
        # Active hits at 0.768:
        DetectedOB(source=OB_SOURCE_BREAKER, direction="BULLISH", low=0.764, high=0.785, origin_ts_ms=1000, origin_idx=10),
        DetectedOB(source=OB_SOURCE_LUXALGO, direction="BULLISH", low=0.762, high=0.780, origin_ts_ms=1001, origin_idx=11, subtype="internal"),
        DetectedOB(source=OB_SOURCE_LUXALGO, direction="BULLISH", low=0.760, high=0.790, origin_ts_ms=1002, origin_idx=12, subtype="swing"),
        # Non-hit OB_DETECTOR zones (upper bearish resistance, mid bearish resistance, lower bullish support):
        DetectedOB(source=OB_SOURCE_DETECTOR, direction="BEARISH", low=0.99, high=1.11, origin_ts_ms=900, origin_idx=5),
        DetectedOB(source=OB_SOURCE_DETECTOR, direction="BEARISH", low=0.81, high=0.86, origin_ts_ms=950, origin_idx=7),
        DetectedOB(source=OB_SOURCE_DETECTOR, direction="BULLISH", low=0.72, high=0.75, origin_ts_ms=980, origin_idx=9),
    ]

    hit_clusters, context_clusters = split_active_hit_and_context_obs(
        detected,
        htf_df=htf_df,
        ltf_df=ltf_df,
        last_price=0.768,
        htf_atr=0.04,
        ltf_atr=0.01,
        hit_merge_tol_atr=0.15,
    )

    assert len(hit_clusters) == 1
    active = hit_clusters[0]
    assert active.ob_score == 2
    assert active.sources == {OB_SOURCE_BREAKER, OB_SOURCE_LUXALGO}
    assert f"{OB_SOURCE_LUXALGO}:internal" in active.subtypes
    assert f"{OB_SOURCE_LUXALGO}:swing" in active.subtypes
    assert active.low == pytest.approx(0.760)
    assert active.high == pytest.approx(0.790)
    assert active.high < 0.80  # No mega-box swallowing 0.81-0.86 or 0.99-1.11

    assert len(context_clusters) == 3
    ctx_ranges = sorted((round(c.low, 2), round(c.high, 2)) for c in context_clusters)
    assert ctx_ranges == [(0.72, 0.75), (0.81, 0.86), (0.99, 1.11)]
    assert all(c.sources == {OB_SOURCE_DETECTOR} for c in context_clusters)


def test_zro_usdt_2h_no_htf_mega_merge_and_overlap_labels() -> None:
    """
    Regression test for ZRO/USDT 2H (Foto 1, 3, 5):
    - Upper bearish OBs (~0.655-0.675, ~0.725-0.755, ~0.810-0.825) MUST remain 3 separate
      proportional boxes (NEVER mega-merged into a giant 0.707-0.816 box).
    - Overlapping lower bullish OBs (~0.585-0.618 and ~0.600-0.625) MUST remain separate boxes
      with explicit `overlap_note` annotations and `is_locked_first_hit` on the locked OB.
    """
    ob_bull_1 = DetectedOB(source=OB_SOURCE_BREAKER, direction="BULLISH", low=0.585, high=0.618, origin_ts_ms=1000, origin_idx=10)
    ob_bull_2 = DetectedOB(source=OB_SOURCE_LUXALGO, direction="BULLISH", low=0.600, high=0.625, origin_ts_ms=1010, origin_idx=12, subtype="internal")
    ob_bear_1 = DetectedOB(source=OB_SOURCE_DETECTOR, direction="BEARISH", low=0.655, high=0.675, origin_ts_ms=1020, origin_idx=15)
    ob_bear_2 = DetectedOB(source=OB_SOURCE_LUXALGO, direction="BEARISH", low=0.725, high=0.755, origin_ts_ms=1030, origin_idx=18, subtype="swing")
    ob_bear_3 = DetectedOB(source=OB_SOURCE_BREAKER, direction="BEARISH", low=0.810, high=0.825, origin_ts_ms=1040, origin_idx=20)

    lock_id = make_detected_ob_id(ob_bull_1, "ZROUSDT", "2H")
    boxes = annotate_non_merged_ob_boxes(
        [ob_bull_1, ob_bull_2, ob_bear_1, ob_bear_2, ob_bear_3],
        symbol="ZROUSDT",
        tf_group="2H",
        locked_ob_id=lock_id,
        prefix="HTF",
    )

    # All 5 boxes stay separate (no mega-merge!)
    assert len(boxes) == 5
    bear_boxes = sorted([b for b in boxes if b["direction"] == "BEARISH"], key=lambda x: x["low"])
    assert [(b["low"], b["high"]) for b in bear_boxes] == [(0.655, 0.675), (0.725, 0.755), (0.81, 0.825)]
    assert all(b["overlap_note"] == "" for b in bear_boxes)

    # Overlapping lower bullish boxes keep their exact coordinates + explicit Overlap annotation
    bull_boxes = sorted([b for b in boxes if b["direction"] == "BULLISH"], key=lambda x: x["low"])
    assert len(bull_boxes) == 2
    assert bull_boxes[0]["is_locked_first_hit"] is True
    assert bull_boxes[1]["is_locked_first_hit"] is False
    assert "Overlap:" in bull_boxes[0]["overlap_note"]
    assert "LuxSMC-Int" in bull_boxes[0]["overlap_note"]
    assert "OB&Brk" in bull_boxes[1]["overlap_note"]


def test_zro_usdt_2h_first_hit_ob_lock_persists_until_broken() -> None:
    """
    First-Hit OB Lock must stay locked to OB #1 (~0.585-0.618) across retests and newer OBs
    until HTF body close invalidates OB #1 (BROKEN).
    """
    htf_df = _make_df([0.65 - i * 0.0005 for i in range(40)], spread=0.005, step_ms=7_200_000)
    htf_df.loc[htf_df.index[-1], "open"] = 0.620
    htf_df.loc[htf_df.index[-1], "close"] = 0.628

    # LTF touches OB #1 first (idx 5 at 0.605), bounces, then touches newer OB #2 (idx 15 at 0.622)
    ltf_df = _make_df(
        [0.640, 0.635, 0.630, 0.625, 0.615, 0.605, 0.618, 0.635, 0.645, 0.640,
         0.635, 0.630, 0.628, 0.625, 0.623, 0.622, 0.626, 0.632],
        spread=0.003,
        step_ms=900_000,
    )
    ob_first = DetectedOB(source=OB_SOURCE_BREAKER, direction="BULLISH", low=0.585, high=0.618, origin_ts_ms=1000, origin_idx=10)
    ob_newer = DetectedOB(source=OB_SOURCE_DETECTOR, direction="BULLISH", low=0.620, high=0.630, origin_ts_ms=2000, origin_idx=25)

    first_id = make_detected_ob_id(ob_first, "ZROUSDT", "2H")
    chosen, chosen_id, _, sources, _ = select_first_hit_ob_lock(
        [ob_first, ob_newer],
        symbol="ZROUSDT",
        tf_group="2H",
        direction="BULLISH",
        htf_df=htf_df,
        ltf_df=ltf_df,
        last_price=0.632,
        htf_atr=0.02,
        ltf_atr=0.008,
        locked_ob_id=first_id,
    )
    assert chosen is not None
    assert chosen_id == first_id
    assert chosen.low == pytest.approx(0.585)
    assert OB_SOURCE_BREAKER in sources

    # Now HTF body closes below 0.585 -> OB #1 is BROKEN and lock must release
    htf_broken = htf_df.copy()
    htf_broken.loc[htf_broken.index[-1], "open"] = 0.590
    htf_broken.loc[htf_broken.index[-1], "close"] = 0.575
    chosen_after, chosen_id_after, _, _, _ = select_first_hit_ob_lock(
        [ob_first],
        symbol="ZROUSDT",
        tf_group="2H",
        direction="BULLISH",
        htf_df=htf_broken,
        ltf_df=ltf_df,
        last_price=0.575,
        htf_atr=0.02,
        ltf_atr=0.008,
        locked_ob_id=first_id,
    )
    assert chosen_after is None
    assert chosen_id_after is None


def test_zro_usdt_2h_choch_retention_and_bos_in_range_rearm() -> None:
    """
    Regression test for ZRO/USDT 2H <-> 15m CHoCH retention (Foto 1 & Foto 4):
    1) Price hits locked Bullish OB [0.585, 0.625] -> prints First CHoCH on 15m.
    2) Price pulls back and prints opposing bearish BOS WHILE staying inside [0.585, 0.625].
       -> Old CHoCH is archived (`RESET_BY_BOS_IN_RANGE`), OB lock stays intact, search re-arms.
    3) Price then prints a new valid 15m close-body CHoCH -> confirmed (`CONFIRMED_REARMED`).
    """
    closes = [
        # Downtrend into OB [0.585, 0.625] with genuine 3L/3R pivot-3 swing high at idx 5 (0.634)
        0.650, 0.640, 0.624, 0.625, 0.626, 0.634, 0.624, 0.618, 0.610,  # idx 8 touches OB [0.585, 0.625]
        # Bounce & First CHoCH above 0.636 (pivot-3 high + spread) -> idx 12 closes 0.646
        0.618, 0.626, 0.632, 0.646, 0.648, 0.638, 0.628,
        # Pullback creating genuine 3L/3R pivot-3 swing low at idx 16 (0.614), bounce, then BOS below 0.612 INSIDE OB [0.585, 0.625]
        0.614, 0.618, 0.622, 0.624, 0.617, 0.605,  # idx 21: close 0.605 < 0.612 (opposing BOS inside OB!)
        # Re-armed search: genuine 3L/3R pivot-3 swing high at idx 25 (0.622), pullback, then 2nd CHoCH breakout at idx 30 (0.636)
        0.610, 0.614, 0.617, 0.622, 0.616, 0.613, 0.611, 0.619, 0.636,
    ]
    ltf_df = _make_df(closes, spread=0.002, step_ms=900_000)

    # Check right after BOS in range (slice up to idx 22): old CHoCH archived, search re-armed!
    mid_res = evaluate_ltf_choch_state_machine(
        ltf_df.iloc[:23].reset_index(drop=True),
        direction="BULLISH",
        touch_idx=8,
        ob_low=0.585,
        ob_high=0.625,
        ltf_atr=0.008,
        choch_min_atr=0.20,
    )
    assert mid_res.first_choch is not None
    assert mid_res.rearmed_after_bos is True
    assert mid_res.bos_in_range_count >= 1
    assert len(mid_res.archived_chochs) >= 1
    assert mid_res.archived_chochs[0]["status"] == "RESET_BY_BOS_IN_RANGE"
    assert mid_res.choch_state == "REARMED_AFTER_BOS"
    assert mid_res.confirmed is False

    # Check full series after 2nd CHoCH: confirmed as CONFIRMED_REARMED while retaining first_choch & archive!
    full_res = evaluate_ltf_choch_state_machine(
        ltf_df,
        direction="BULLISH",
        touch_idx=8,
        ob_low=0.585,
        ob_high=0.625,
        ltf_atr=0.008,
        choch_min_atr=0.20,
    )
    assert full_res.confirmed is True
    assert full_res.choch_state == "CONFIRMED_REARMED"
    assert full_res.first_choch is not None
    assert len(full_res.archived_chochs) >= 1
    assert full_res.choch_ts_ms is not None and full_res.choch_ts_ms > full_res.first_choch["ts_ms"]


def test_telegram_alert_restricted_to_top_150_liquid_only() -> None:
    class _Asset:
        def __init__(self, symbol: str, vol: float) -> None:
            self.symbol = symbol
            self.avg_daily_value = vol

    # 180 coins: COIN_001 (highest volume) down to COIN_180 (lowest volume)
    universe = [_Asset(f"COIN_{i:03d}USDT", float(1_000_000 - i * 1000)) for i in range(1, 181)]
    allowed = select_top_n_liquid_symbols(universe, 150)
    assert allowed is not None
    assert len(allowed) == 150
    assert "COIN_001USDT" in allowed
    assert "COIN_150USDT" in allowed
    assert "COIN_151USDT" not in allowed
    assert "COIN_180USDT" not in allowed

    now = 1_700_000_000.0
    # Rank #1 & #150 pass Telegram alert eligibility
    assert should_emit_radar_alert(
        prev_state="IN_RANGE",
        new_state="BOUNCE",
        last_sent_ts=None,
        now_ts=now,
        symbol="COIN_001USDT",
        allowed_symbols=allowed,
    ) is True
    assert should_emit_radar_alert(
        prev_state="BOUNCE",
        new_state="BOUNCE_WITH_CHOCH",
        last_sent_ts=None,
        now_ts=now,
        symbol="COIN_150USDT",
        allowed_symbols=allowed,
    ) is True

    # Rank #151 & #180 are blocked from Telegram (even on BOUNCE_WITH_CHOCH)
    assert should_emit_radar_alert(
        prev_state="IN_RANGE",
        new_state="BOUNCE_WITH_CHOCH",
        last_sent_ts=None,
        now_ts=now,
        symbol="COIN_151USDT",
        allowed_symbols=allowed,
    ) is False
    assert should_emit_radar_alert(
        prev_state="IN_RANGE",
        new_state="BOUNCE",
        last_sent_ts=None,
        now_ts=now,
        symbol="COIN_180USDT",
        allowed_symbols=allowed,
    ) is False


def test_algo_usdt_2h_edge_trimmed_ob_1_2_3_indicators_and_keep_lock() -> None:
    """
    Regression test for ALGO/USDT 2H (Foto 1, 3, 5, 6):
    - Case 1 (1 indicator, no overlap): exact original coordinates preserved.
    - Case 2 (2 overlapping Bearish/Resistance OBs): trimmed from max(low) to max(high).
    - Case 3 (3 overlapping Bullish/Support OBs, 3/3): trimmed from min(low) to min(high)
      (Foto 5 -> Foto 6: [0.1050, 0.1070] + [0.1057, 0.1071] + [0.1057, 0.1078] -> [0.1050, 0.1070]).
    - Distant OB stays separate (no full-union mega-box), and `is_locked_first_hit` is retained.
    """
    # Case 1: Single non-overlapping OB
    single_ob = DetectedOB(source=OB_SOURCE_DETECTOR, direction="BULLISH", low=0.1093, high=0.1112, origin_ts_ms=500, origin_idx=5)
    res_1 = trim_overlapping_ob([single_ob], symbol="ALGOUSDT", tf_group="2H", prefix="HTF")
    assert len(res_1) == 1
    assert res_1[0]["low"] == pytest.approx(0.1093)
    assert res_1[0]["high"] == pytest.approx(0.1112)
    assert res_1[0]["ob_score"] == 1
    assert res_1[0]["trimmed"] is False

    # Case 2: 2 overlapping Bearish/Resistance OBs (ALGO/USDT 2H Foto 3)
    bear_a = DetectedOB(source=OB_SOURCE_DETECTOR, direction="BEARISH", low=0.11435, high=0.11730, origin_ts_ms=1000, origin_idx=10)
    bear_b = DetectedOB(source=OB_SOURCE_LUXALGO, direction="BEARISH", low=0.11230, high=0.11630, origin_ts_ms=1010, origin_idx=11, subtype="internal")
    bear_lock_id = make_detected_ob_id(bear_b, "ALGOUSDT", "2H")
    res_2 = trim_overlapping_ob([bear_a, bear_b], symbol="ALGOUSDT", tf_group="2H", locked_ob_id=bear_lock_id, prefix="HTF")
    assert len(res_2) == 1
    assert res_2[0]["low"] == pytest.approx(0.11435)   # max(low): batas overlap terakhir
    assert res_2[0]["high"] == pytest.approx(0.11730)  # max(high): batas paling atas
    assert res_2[0]["ob_score"] == 2
    assert res_2[0]["is_locked_first_hit"] is True
    assert res_2[0]["trimmed"] is True
    assert "Overlap:" in res_2[0]["overlap_note"]

    # Case 3: 3 overlapping Bullish/Support OBs (3/3, Foto 5 -> Foto 6) + distant OB (anti-mega-box)
    bull_1 = DetectedOB(source=OB_SOURCE_BREAKER, direction="BULLISH", low=0.1050, high=0.1070, origin_ts_ms=2000, origin_idx=20)
    bull_2 = DetectedOB(source=OB_SOURCE_DETECTOR, direction="BULLISH", low=0.1057, high=0.1071, origin_ts_ms=2010, origin_idx=21)
    bull_3 = DetectedOB(source=OB_SOURCE_LUXALGO, direction="BULLISH", low=0.1057, high=0.1078, origin_ts_ms=2020, origin_idx=22, subtype="internal")
    bull_far = DetectedOB(source=OB_SOURCE_BREAKER, direction="BULLISH", low=0.1200, high=0.1220, origin_ts_ms=2030, origin_idx=25)
    bull_lock_id = make_detected_ob_id(bull_1, "ALGOUSDT", "2H")

    res_3 = trim_overlapping_ob(
        [bull_1, bull_2, bull_3, bull_far],
        symbol="ALGOUSDT",
        tf_group="2H",
        locked_ob_id=bull_lock_id,
        prefix="HTF",
    )
    assert len(res_3) == 2
    by_low = sorted(res_3, key=lambda b: b["low"])
    trimmed_3of3 = by_low[0]
    distant = by_low[1]

    assert trimmed_3of3["low"] == pytest.approx(0.1050)   # min(low): batas paling bawah
    assert trimmed_3of3["high"] == pytest.approx(0.1070)  # min(high): batas overlap terakhir (tail 0.1070-0.1078 trimmed!)
    assert trimmed_3of3["ob_score"] == 3
    assert trimmed_3of3["is_locked_first_hit"] is True
    assert trimmed_3of3["trimmed"] is True
    assert "Overlap:" in trimmed_3of3["overlap_note"]

    assert distant["low"] == pytest.approx(0.1200)
    assert distant["high"] == pytest.approx(0.1220)
    assert distant["ob_score"] == 1
    assert distant["trimmed"] is False


def test_ltf_choch_pending_atr_confirms_on_bar_2_and_rejects_fakeout() -> None:
    """
    BIO/USDT 15M pattern:
    - Bar 1 closes thinly below pivot low (< 0.20 ATR) -> enters pending_break.
    - Bar 2 plunges strongly below pivot (>= 0.20 ATR) -> confirms CHoCH!
    - If instead Bar 2 closes back above pivot -> fakeout is cancelled (not confirmed).
    """
    from engine.strategies.ob_radar import evaluate_ltf_choch_state_machine

    # Uptrend into bearish OB at ~108, swing low at index 10 (~105.0 - 0.15 = 104.85)
    base_closes = [
        100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0,
        106.2, 105.6, 105.0, 106.0, 107.2, 108.0,  # idx 13 touches bearish OB [107.5, 109.0]
        106.5, 105.5,
    ]
    # Bar 16: closes thinly below swing low (104.80 vs ~104.85, dist=0.05 < 0.20*1.0=0.20)
    # Bar 17: plunges to 104.20 (dist=0.65 >= 0.20 ATR) -> should confirm!
    df_confirm = _make_df(base_closes + [104.80, 104.20], spread=0.15)
    res_ok = evaluate_ltf_choch_state_machine(
        df_confirm,
        direction="BEARISH",
        touch_idx=13,
        ltf_atr=1.0,
        ob_low=107.5,
        ob_high=109.0,
        choch_min_atr=0.20,
        pending_max_bars=3,
    )
    assert res_ok.confirmed is True
    assert res_ok.choch_atr_dist is not None and res_ok.choch_atr_dist >= 0.20

    # Fakeout: Bar 16 closes thinly below pivot (104.80), Bar 17 bounces back above pivot (105.40)
    df_fakeout = _make_df(base_closes + [104.80, 105.40], spread=0.15)
    res_fake = evaluate_ltf_choch_state_machine(
        df_fakeout,
        direction="BEARISH",
        touch_idx=13,
        ltf_atr=1.0,
        ob_low=107.5,
        ob_high=109.0,
        choch_min_atr=0.20,
        pending_max_bars=3,
    )
    assert res_fake.confirmed is False


def test_two_belt_choch_1of2_and_2of2_and_plain_bounce() -> None:
    """
    Order-agnostic 2-belt CHoCH:
    - 0/2 -> plain BOUNCE (choch_badge=None, no 1/2 or 2/2 in Telegram).
    - 1/2 (HTF_SMC only or LTF_ATR only) -> BOUNCE_WITH_CHOCH, badge '1/2'.
    - 2/2 (HTF_SMC + LTF_ATR) -> BOUNCE_WITH_CHOCH, badge '2/2' + 'HTF+LTF' in Telegram.
    """
    def _mk_item(state: str, choch_score: int, choch_sources: list[str]) -> ObRadarItem:
        return ObRadarItem(
            radar_key="BIOUSDT:2H:BEARISH",
            ob_id="ob-bio-2h",
            symbol="BIOUSDT",
            tf_group="2H",
            htf="2h",
            ltf="15m",
            direction="BEARISH",
            ob_score=2,
            sources_hit=[OB_SOURCE_DETECTOR, OB_SOURCE_LUXALGO],
            reaction_state=state,
            is_breaker=False,
            ob_low=0.01314,
            ob_high=0.01327,
            origin_ts_ms=1_700_000_000_000,
            last_price=0.01300,
            htf_atr=0.00025,
            ltf_atr=0.00010,
            bounce_atr_dist=0.56,
            choch_level=0.01305 if choch_score > 0 else None,
            choch_ts_ms=1_700_000_900_000 if choch_score > 0 else None,
            choch_atr_dist=0.35 if choch_score > 0 else None,
            trend_label="DOWN",
            ema_21=0.01310,
            ema_50=0.01320,
            ema_200=0.01350,
            ema_alignment="BEAR_FULL",
            adx=25.0,
            plus_di=14.0,
            minus_di=28.0,
            adx_regime="STRONG_TREND",
            ichimoku={"context": "Di bawah Kumo merah"},
            stoch_rsi_k=78.0,
            stoch_rsi_d=72.0,
            stoch_rsi_label="OVERBOUGHT",
            context_hint="Pantulan bearish OB",
            updated_at=datetime.now(timezone.utc).isoformat(),
            choch_score=choch_score,
            choch_sources=choch_sources,
        )

    item_bounce = _mk_item("BOUNCE", 0, [])
    row_bounce = item_bounce.to_db_row()
    assert row_bounce["checklist_json"]["choch_score"] == 0
    assert row_bounce["checklist_json"]["choch_badge"] is None
    msg_bounce = format_ob_radar_telegram_message(item_bounce, "https://app.example")
    assert "Bounce)" in msg_bounce
    assert "1/2" not in msg_bounce and "2/2" not in msg_bounce

    item_htf_only = _mk_item("BOUNCE_WITH_CHOCH", 1, ["HTF_SMC"])
    assert item_htf_only.to_db_row()["checklist_json"]["choch_badge"] == "1/2"
    msg_htf = format_ob_radar_telegram_message(item_htf_only, "https://app.example")
    assert "CHoCH <code>1/2</code> HTF ✅" in msg_htf

    item_both = _mk_item("BOUNCE_WITH_CHOCH", 2, ["HTF_SMC", "LTF_ATR"])
    assert item_both.to_db_row()["checklist_json"]["choch_badge"] == "2/2"
    msg_both = format_ob_radar_telegram_message(item_both, "https://app.example")
    assert "CHoCH <code>2/2</code> HTF+LTF ✅" in msg_both


def test_htf_internal_choch_catches_ob_forming_choch_after_retest() -> None:
    """
    Regression for BIO/USDT 2H:
    - Uptrend forms internal bullish bias, then a bearish internal CHoCH breaks below
      the internal low and creates the Bearish HTF OB (`origin_ts_ms`).
    - Price then spends 12+ bars retesting the OB before dropping again.
    - `detect_htf_internal_choch(..., origin_ts_ms=...)` MUST still detect that HTF CHoCH
      (previously missed due to `lookback_bars=12` and `range(htf_touch_idx + 1, n)`).
    """
    from engine.strategies.ob_radar import detect_htf_internal_choch
    from engine.strategies.smc_ob_luxalgo import run_luxalgo_structure

    # Construct 2H series matching BIO/USDT 2H (image_2):
    # up -> swing low -> internal high -> bullish internal break (bias=BULLISH)
    # -> rally to 0.01325 -> internal low at ~0.01280 -> bounce to 0.01322 -> bearish internal CHoCH!
    # -> 13-bar retest & drop back to 0.01276
    closes = [
        0.0120, 0.0121, 0.0122, 0.0124, 0.0126, 0.0128, 0.0129, 0.0127, 0.0125, 0.0123,
        0.0121, 0.0119, 0.0118, 0.0120, 0.0122, 0.0124, 0.0125, 0.0126, 0.0124, 0.0122,
        0.0121, 0.0120, 0.0121, 0.0123, 0.0128, 0.0130, 0.0132, 0.01325, 0.0131, 0.0129,
        0.0128, 0.01295, 0.01305, 0.01315, 0.01320, 0.01322, 0.01315,
        0.01260,  # bearish internal CHoCH!
        0.01280, 0.01295, 0.01305, 0.01310, 0.01302, 0.01300, 0.01304, 0.01308,
        0.01312, 0.01305, 0.01298, 0.01290, 0.01276,  # 13 bars after CHoCH
    ]
    htf_df = _make_df(closes, spread=0.00002, step_ms=7_200_000)
    # Make candle opens independent at pivot bars so leg(5) strict < / > triggers cleanly
    htf_df.loc[12, "low"] = 0.01170
    htf_df.loc[17, "high"] = 0.01270
    htf_df.loc[27, "high"] = 0.01335
    htf_df.loc[30, "low"] = 0.01272

    # Confirm LuxAlgo actually produced an internal BEARISH CHOCH on this series
    lux = run_luxalgo_structure(
        htf_df["high"].to_numpy(dtype=float),
        htf_df["low"].to_numpy(dtype=float),
        htf_df["close"].to_numpy(dtype=float),
        htf_df["ts_ms"].to_numpy(dtype=np.int64),
        swing_size=12,
        internal_size=5,
        atr_len=14,
    )
    bear_chochs = [
        ev
        for evs in lux.obs_by_created_idx.values()
        for ev in evs
        if ev.kind == "internal" and ev.tag == "CHOCH" and ev.direction == "BEARISH"
    ]
    assert len(bear_chochs) >= 1
    ob_ev = bear_chochs[-1]

    res = detect_htf_internal_choch(
        htf_df,
        direction="BEARISH",
        ob_low=ob_ev.low,
        ob_high=ob_ev.high,
        htf_atr=0.00025,
        origin_ts_ms=ob_ev.ob_ts_ms,
    )
    assert res is not None
    assert res["method"] == "htf_smc_internal"
    assert res["level"] == pytest.approx(ob_ev.pivot_level, rel=1e-4)








