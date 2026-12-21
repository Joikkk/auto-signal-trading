"""tv_trial (TradingView SMC order block trial): structure port, look-ahead safety, dataset rows."""
from __future__ import annotations

import numpy as np

from engine.config_loader import load_strategy_params
from engine.research.build_sr_dataset import SR_COLUMNS, build_tv_rows
from engine.strategies.tv_trial import BEARISH, BULLISH, run_smc, scan_tv_setups, supertrend_dir
from engine.tests.test_sr_reaction import _df, _resample, _walk


def _zig(points: list[float], step: int = 4):
    path = []
    for a, b in zip(points[:-1], points[1:]):
        path += list(np.linspace(a, b, step, endpoint=False))
    path.append(points[-1])
    c = np.array(path)
    return c + 0.2, c - 0.2, c


def test_bos_choch_and_order_block():
    # up-swing (HH/HL) then a break below the last higher low -> bearish CHoCH + bearish OB
    h, l, c = _zig([100, 110, 105, 115, 108, 120, 112, 125, 100, 95], step=6)
    r = run_smc(h, l, c, swing_size=10, internal_size=3, atr_len=5)
    bulls = [t for t in r.bull_event if t]
    bears = [t for t in r.bear_event if t]
    assert "BOS" in bulls or "CHOCH" in bulls
    assert "CHOCH" in bears
    bear_obs = [o for o in r.order_blocks if o.bias == BEARISH]
    assert bear_obs and all(o.top >= o.bottom for o in r.order_blocks)
    # the bearish OB sits at the top of the rally (the highest candle before the break)
    assert max(o.top for o in bear_obs) >= 124
    assert r.internal_bias[-1] == BEARISH


def test_smc_is_causal_per_bar():
    e = _walk(3000, 900_000, 5)
    h, l, c = (np.array([getattr(x, k) for x in e]) for k in ("high", "low", "close"))
    full = run_smc(h, l, c)
    part = run_smc(h[:2000], l[:2000], c[:2000])
    assert full.bull_event[:2000] == part.bull_event
    assert [(o.created_idx, o.top, o.bottom, o.kind) for o in full.order_blocks if o.created_idx < 2000] == \
           [(o.created_idx, o.top, o.bottom, o.kind) for o in part.order_blocks]
    st = supertrend_dir(h, l, c)
    assert set(np.unique(st)) <= {-1, 0, 1}
    assert (supertrend_dir(h[:2000], l[:2000], c[:2000]) == st[:2000]).all()


def _cfg():
    cfg = dict(load_strategy_params()["tv_trial"]["common"])
    cfg["min_risk_pct"] = 0.0
    return cfg


def _key(s):
    return (s.t_idx, s.direction, round(s.entry, 8), round(s.stop, 8), s.room_r, s.ob.created_idx, s.ob.kind, s.confirm_tag)


def test_no_lookahead_truncation_invariance():
    step = 300_000
    e = _walk(20000, step, 5)
    loc = _resample(e, 12)
    full = list(scan_tv_setups(ltf=_df(e), ltf_tf_ms=step, htf=_df(loc), htf_tf_ms=12 * step, cfg=_cfg(), cooldown_bars=3))
    assert len(full) >= 5, "synthetic data produced too few setups"
    assert {s.direction for s in full} == {"LONG", "SHORT"}
    for s in full:
        assert (s.stop < s.entry) if s.direction == "LONG" else (s.stop > s.entry)
        assert s.touch_idx <= s.t_idx
    for cut in (6000, 12000, 17500):
        t_close = e[cut - 1].ts_ms + step
        loc_c = [c for c in loc if c.ts_ms + 12 * step <= t_close]
        part = list(scan_tv_setups(ltf=_df(e[:cut]), ltf_tf_ms=step, htf=_df(loc_c), htf_tf_ms=12 * step,
                                   cfg=_cfg(), cooldown_bars=3))
        assert [_key(s) for s in part] == [_key(s) for s in full if s.t_idx < cut]


def test_ob_only_used_after_htf_close():
    step = 300_000
    e = _walk(8000, step, 21)
    loc = _resample(e, 12)
    for s in scan_tv_setups(ltf=_df(e), ltf_tf_ms=step, htf=_df(loc), htf_tf_ms=12 * step, cfg=_cfg()):
        ob_known_ms = loc[s.ob.created_idx].ts_ms + 12 * step
        assert e[s.touch_idx].ts_ms >= ob_known_ms
        assert s.ob.bias == (BULLISH if s.direction == "LONG" else BEARISH)


def test_tv_rows_columns_and_fee_floor():
    params = load_strategy_params()
    params["sr_reaction"]["packages"]["tv_test"] = {
        "mode": "tv_smc", "bias": "4h", "location": "1h", "timing": "5m", "max_hold_minutes": 4320, "cooldown_minutes": 30,
    }
    step = 300_000
    e = _walk(20000, step, 5)
    rows = build_tv_rows(symbol="TESTUSDT", package="tv_test", timing=e, location=_resample(e, 12),
                         bias=_resample(e, 48), params=params)
    assert rows
    assert set(rows[0]) == set(SR_COLUMNS)
    assert {r["entry_mode"] for r in rows} == {"market", "limit"}
    for r in rows:
        assert r["fees_r"] <= 0.2 + 1e-6
        assert r["zone_source"] in {"smc_internal_ob", "smc_swing_ob"}
        assert r["supertrend_align"] in {"with", "counter", "neutral"}
