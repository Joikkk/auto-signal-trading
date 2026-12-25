from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import os
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from engine.config_loader import get_data_dir, load_env, load_strategy_params
from engine.evaluation.candle_feed import (
    IDX_CLOSE_WIB,
    evaluate_perf_on_candles,
    fetch_closed_candles,
    fetch_idx_closed_candles_batch,
    select_candles_for_signal,
)
from engine.evaluation.trade_monitor import evaluate_active_trade
from engine.evaluation.validity import (
    compute_signal_deadlines,
    effective_missed_ratio,
    entry_style_of,
    evaluate_signal_validity,
)
from engine.indicators.regime import evaluate_regime_series, update_regime_with_hysteresis
from engine.indicators.resample import drop_partial_idx_1d_bar, resample_weekly
from engine.indicators.ta_core import candles_to_df
from engine.providers.binance_futures_provider import BinanceFuturesProvider
from engine.providers.sentiment_provider import CryptoSentimentProvider
from engine.providers.yfinance_idx import YFinanceIdxProvider, get_idx_session_status
from engine.runners.maintenance import run_daily_maintenance, run_weekly_pg_dump
from engine.storage.local_ohlcv_cache import LocalDataCache
from engine.storage.supabase_repo import SupabaseRepo
from engine.strategies.caps import apply_crypto_correlation_cap, apply_idx_sector_cap
from engine.strategies.multi_strategy import apply_context, evaluate_strategy, passes_board_gate
from engine.strategies.pipeline_v11 import evaluate_strategy_v11
from engine.strategies.shadow_versions import (
    board_gate_of,
    is_shadow_signal,
    params_for_version,
    shadow_version_labels,
    variant_params,
)
from engine.strategies.trend_live import evaluate_trend_signal
from engine.strategies.legacy_intraday import evaluate_legacy_intraday
from engine.strategies.smc_ob import (
    TF_PAIRS as SMC_TF_PAIRS,
    WatchlistZone,
    price_touches_zone,
    stage1_update_htf_watchlist,
    stage2_and_3_evaluate_zone_live,
)
from engine.strategies.smc_profiles_live import (
    LIVE_SMC_TF_PAIRS,
    SmcWatchlistItem,
    stage1_scan_htf_both_engines,
    stage2_and_3_evaluate_live_item,
)
from engine.strategies.ob_radar import (
    RADAR_TF_GROUPS,
    ObRadarItem,
    build_radar_alert_dedup_key,
    evaluate_ob_radar_group,
    group_radar_items_by_tf,
    select_top_n_liquid_symbols,
    should_emit_radar_alert,
)
from engine.strategies.scorer import score_crypto_sentiment, score_idx_fundamental
from engine.strategies.vetoes import check_funding_veto

from engine.notifications.dispatcher import (
    dispatch_active_trade_telegram,
    dispatch_new_signal_notifications,
    dispatch_ob_radar_transition_alert,
    dispatch_signal_outcome_notifications,
    run_idx_next_day_email_digest,
)

logging.basicConfig(
    level=os.getenv("ENGINE_LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("engine.runner")
WIB = ZoneInfo("Asia/Jakarta")


async def _publish_drafts(
    *,
    repo: SupabaseRepo,
    asset_id: str,
    drafts: list[Any],
    params: dict[str, Any],
    holiday_dates: set[str] | None = None,
    is_next_day_plan: bool = False,
    notify: bool = True,
) -> int:
    if bool((params.get("ob_radar") or {}).get("disable_all_signal_calls", False)):
        return 0
    published = 0
    now = datetime.now(timezone.utc)
    ks_enabled = bool(params.get("kill_switch", {}).get("enabled", True))
    for draft in drafts:
        if ks_enabled and repo.is_strategy_paused(draft.market, draft.strategy_type, draft.direction):
            logger.info("Kill switch paused [%s %s %s] — signal skipped", draft.market, draft.strategy_type, draft.direction)
            continue
        strat_cfg = params["strategies"][draft.strategy_type]
        cd_min = int(strat_cfg.get("cooldown_minutes", 120))
        smc_prof_meta = (getattr(draft, "rule_breakdown", None) or {}).get("smc_profile")
        is_multi_layer = isinstance(smc_prof_meta, dict) and bool(smc_prof_meta.get("multi_layer", False))
        if repo.has_active_or_cooldown_signal(
            asset_id,
            draft.strategy_type,
            draft.direction,
            cd_min,
            candle_ts_ms=draft.candle_ts_ms,
            strategy_version=draft.strategy_version,
            multi_layer=is_multi_layer,
        ):
            continue
        candle_dt = datetime.fromtimestamp(draft.candle_ts_ms / 1000.0, tz=timezone.utc)
        delay_sec = max(0, int((now - candle_dt).total_seconds()))
        eff_strat_cfg = strat_cfg
        if isinstance(smc_prof_meta, dict) and smc_prof_meta.get("limit_ttl_minutes"):
            eff_strat_cfg = {**strat_cfg, "ttl_minutes_crypto": int(smc_prof_meta["limit_ttl_minutes"])}
        expires_at, max_hold = compute_signal_deadlines(
            market=draft.market,
            strategy_type=draft.strategy_type,
            created_at=now,
            strategy_cfg=eff_strat_cfg,
            holiday_dates=holiday_dates,
        )
        sig_id = repo.insert_signal_with_perf(
            asset_id=asset_id,
            draft=draft,
            data_delay_seconds=delay_sec,
            expires_at=expires_at,
            max_hold_until=max_hold,
            is_next_day_plan=is_next_day_plan,
        )
        if sig_id:
            published += 1
            if not notify:
                logger.info(
                    "Shadow signal %s [%s %s %s %s] %s", sig_id[:8], draft.market.upper(), draft.symbol,
                    draft.strategy_type, draft.direction, draft.strategy_version,
                )
                continue
            await dispatch_new_signal_notifications(
                repo=repo,
                asset_id=asset_id,
                signal_id=sig_id,
                draft=draft,
                cooldown_minutes=cd_min,
            )
            logger.info(
                "Published signal %s [%s %s %s %s] skor=%.1f",
                sig_id[:8],
                draft.market.upper(),
                draft.symbol,
                draft.strategy_type,
                draft.direction,
                draft.confidence_score,
            )
    return published


def classify_crypto_tier(avg_daily_value: float | None, min_quote_volume_usd: float) -> str:
    """B8: coins with 24h quote volume below threshold are scanned as tier='watchlist'."""
    if avg_daily_value is not None and float(avg_daily_value) >= float(min_quote_volume_usd):
        return "signal"
    return "watchlist"


def is_idx_eligible_for_eval(asset: Any, idx_cfg: dict[str, Any]) -> bool:
    """B8: IDX assets that are FCA, below min_price_idr, or below min_avg_daily_value_20d_idr are skipped."""
    if bool(idx_cfg.get("exclude_fca", True)) and bool(getattr(asset, "is_fca", False)):
        return False
    min_price = float(idx_cfg.get("min_price_idr", 51))
    min_val = float(idx_cfg.get("min_avg_daily_value_20d_idr", 1_000_000_000))
    last_price = getattr(asset, "last_price", None)
    avg_val = getattr(asset, "avg_daily_value", None)
    if last_price is None or float(last_price) < min_price:
        return False
    if avg_val is None or float(avg_val) < min_val:
        return False
    return True


def _update_persisted_regime(
    cache: LocalDataCache, key: str, df: Any, params: dict[str, Any]
) -> str:
    """C4/I6: Updates and persists regime state with 2-bar hysteresis in local SQLite."""
    if df is None or len(df) < 20:
        return "NEUTRAL"
    snap = evaluate_regime_series(df, params)
    prev = cache.get_state(key)
    exit_bars = int(params.get("regime", {}).get("exit_bars", 2))
    if isinstance(prev, dict) and int(prev.get("last_ts_ms", 0)) == snap.last_ts_ms:
        return str(prev.get("status", snap.status))
    if isinstance(prev, dict) and prev.get("status"):
        status, streak = update_regime_with_hysteresis(
            str(prev["status"]), int(prev.get("non_match_streak", 0)), snap.raw_status, exit_bars=exit_bars
        )
    else:
        status, streak = snap.status, snap.non_match_streak
    cache.set_state(key, {"status": status, "non_match_streak": streak, "last_ts_ms": snap.last_ts_ms})
    return status


async def _fetch_cached_htf_candles(
    provider: BinanceFuturesProvider,
    cache: LocalDataCache,
    symbol: str,
    timeframe: str,
    limit: int,
) -> list[Any]:
    """C3: Cache 1d (limit 250) and 1w (limit 120) in LocalDataCache, refreshing after UTC close."""
    now_utc = datetime.now(timezone.utc)
    state_key = f"htf_refresh:{symbol}:{timeframe}"
    period_tag = (
        now_utc.strftime("%Y-%m-%d")
        if timeframe == "1d"
        else f"{now_utc.isocalendar().year}-W{now_utc.isocalendar().week:02d}"
    )
    cached = cache.get_candles("crypto", symbol, timeframe, limit=limit)
    if cached and len(cached) >= min(60, limit // 2) and cache.get_state(state_key) == period_tag:
        return cached
    fresh = await provider.fetch_ohlcv(symbol, timeframe, limit=limit)
    if fresh:
        closed = fresh[:-1] if len(fresh) > 1 else fresh
        cache.upsert_candles("crypto", symbol, timeframe, closed)
        cache.set_state(state_key, period_tag)
        return closed
    return cached


async def _publish_trend_drafts(
    *,
    repo: SupabaseRepo,
    params: dict[str, Any],
    trend_pairs: list[tuple[str, Any, float]],
) -> int:
    """
    Trend forward test publishing: one open position per (coin, strategy) like the research backtest,
    and at most `max_new_per_day_per_direction` new signals per strategy/direction per rolling 24h
    (most liquid coins first). A DB error (e.g. migration 20261222000001_trend.sql not applied yet)
    is logged and never breaks the v1.1 cycle.
    """
    if not trend_pairs:
        return 0
    cap_raw = (params.get("trend_live") or {}).get("max_new_per_day_per_direction")
    cap = None if cap_raw is None else int(cap_raw)
    try:
        open_keys = {
            (str((p.get("signals") or {}).get("asset_id")), str((p.get("signals") or {}).get("strategy_type")))
            for p in repo.fetch_open_signal_performances()
        }
    except Exception as exc:
        logger.warning("Trend: cannot read open positions (%r) - skipping trend publish this cycle", exc)
        return 0
    used: dict[tuple[str, str], int] = {}
    published = 0
    for aid, d, _vol in sorted(trend_pairs, key=lambda x: x[2], reverse=True):
        if (aid, d.strategy_type) in open_keys:
            logger.info("TREND skip %s %s: posisi masih terbuka", d.symbol, d.strategy_type)
            continue
        key = (d.strategy_type, d.direction)
        if getattr(d, "tier", "signal") == "watchlist":
            try:
                n = await _publish_drafts(repo=repo, asset_id=aid, drafts=[d], params=params)
            except Exception as exc:
                logger.error("Trend signal insert failed for %s %s (%r)", d.symbol, d.strategy_type, exc)
                continue
            published += n
            if n:
                open_keys.add((aid, d.strategy_type))
            continue
        if cap is not None and key not in used:
            used[key] = repo.count_recent_signals_for_strategy("crypto", d.strategy_type, hours=24).get(d.direction, 0)
        if cap is not None and used[key] >= cap:
            logger.info("TREND_CAP [%s %s %s] batas %d/24 jam", d.symbol, d.strategy_type, d.direction, cap)
            continue
        try:
            n = await _publish_drafts(repo=repo, asset_id=aid, drafts=[d], params=params)
        except Exception as exc:
            logger.error(
                "Trend signal insert failed for %s %s (%r). Sudah jalankan migration "
                "supabase/migrations/20261222000001_trend.sql di Supabase?", d.symbol, d.strategy_type, exc,
            )
            continue
        if n:
            if cap is not None:
                used[key] += n
            published += n
            open_keys.add((aid, d.strategy_type))
    return published


async def run_ob_radar_cycle(
    params: dict[str, Any],
    cache: LocalDataCache,
    repo: SupabaseRepo,
) -> int:
    """
    Deterministic OB Radar & Screener cycle (No Auto-Trade / No Calls).
    Scans ALL crypto perpetual pairs independently across:
      - Group 2H: 2h (HTF/OB) <-> 15m (LTF/CHoCH)
      - Group H4: 4h (HTF/OB) <-> 15m (LTF/CHoCH)
      - Group D1: 1d (HTF/OB) <-> 1h  (LTF/CHoCH)
    Upserts active items (IN_RANGE, BOUNCE, BOUNCE_WITH_CHOCH, BROKEN) to `public.ob_radar_items`
    and dispatches per-group Telegram alerts on transitions into BOUNCE or BOUNCE_WITH_CHOCH.
    """
    cfg = params["stage1_filters"]["crypto"]
    radar_cfg = params.get("ob_radar") or {}
    min_quote_vol = float(cfg["min_quote_volume_24h_usd"])
    tf_groups = [
        str(g) for g in radar_cfg.get("tf_groups", list(RADAR_TF_GROUPS.keys()))
        if str(g) in RADAR_TF_GROUPS
    ]
    if not tf_groups:
        tf_groups = list(RADAR_TF_GROUPS.keys())

    provider = BinanceFuturesProvider(
        min_quote_volume_usd=min_quote_vol,
        exclude_bases=set(cfg["exclude_bases"]),
        max_candidates=None,
        include_illiquid=True,
    )
    candidates = await provider.fetch_universe()
    repo.upsert_assets(candidates)

    needed_tfs: set[str] = set()
    for g in tf_groups:
        htf, ltf = RADAR_TF_GROUPS[g]
        needed_tfs.update((htf, ltf))

    sem = asyncio.Semaphore(8)

    async def _scan_one_radar(asset: Any) -> list[ObRadarItem]:
        tf_dfs: dict[str, Any] = {}
        async with sem:
            try:
                for tf in needed_tfs:
                    if tf == "1d":
                        candles = await _fetch_cached_htf_candles(provider, cache, asset.symbol, "1d", limit=250)
                        tf_dfs[tf] = candles_to_df(candles)
                    else:
                        lim = 250 if tf in {"2h", "4h"} else 180
                        candles = await provider.fetch_ohlcv(asset.symbol, tf, limit=lim)
                        tf_dfs[tf] = candles_to_df(candles[:-1]) if len(candles) > 1 else candles_to_df(candles)
            except Exception:
                return []

        cur_px = float(asset.last_price) if asset.last_price is not None else None
        out: list[ObRadarItem] = []
        for g in tf_groups:
            htf, ltf = RADAR_TF_GROUPS[g]
            hdf = tf_dfs.get(htf)
            ldf = tf_dfs.get(ltf)
            if hdf is None or ldf is None or hdf.empty or ldf.empty:
                continue
            locked_ids: dict[str, str] = {}
            for d in ("BULLISH", "BEARISH"):
                lk = cache.get_state(f"ob_radar_lock:{asset.symbol}:{g}:{d}")
                if isinstance(lk, str) and lk:
                    locked_ids[d] = lk
            try:
                out.extend(
                    evaluate_ob_radar_group(
                        symbol=asset.symbol,
                        tf_group=g,
                        htf_df=hdf,
                        ltf_df=ldf,
                        last_price=cur_px,
                        cfg=radar_cfg,
                        locked_ob_ids_by_dir=locked_ids,
                    )
                )
            except Exception as exc:
                logger.debug("OB Radar eval failed %s %s: %r", asset.symbol, g, exc)
        return out

    results = await asyncio.gather(*[_scan_one_radar(a) for a in candidates])
    all_items: list[ObRadarItem] = []
    for batch in results:
        all_items.extend(batch)

    # Persist to Supabase and prune stale entries
    db_rows = [it.to_db_row() for it in all_items]
    active_keys = {it.radar_key for it in all_items}
    repo.upsert_ob_radar_items(db_rows)
    repo.prune_stale_ob_radar_items(active_keys)

    # Transition-based Telegram alerts ONLY for Top-N most liquid coins (default 150);
    # all coins are still scanned & persisted to Supabase so they remain visible in the web UI.
    # + First-Hit OB Lock state persistence (cleared only when BROKEN)
    now_ts = datetime.now(timezone.utc).timestamp()
    cd_min = int(radar_cfg.get("telegram_cooldown_minutes", 240))
    tg_top_n_raw = radar_cfg.get("telegram_top_n_liquid", 150)
    tg_top_n = int(tg_top_n_raw) if tg_top_n_raw is not None else 150
    tg_allowed_symbols = select_top_n_liquid_symbols(candidates, tg_top_n)
    alerts_sent = 0
    for it in all_items:
        lock_key = f"ob_radar_lock:{it.symbol}:{it.tf_group}:{it.direction}"
        if it.reaction_state == "BROKEN":
            cache.set_state(lock_key, "")
        elif it.first_hit_ob_id or it.ob_id:
            cache.set_state(lock_key, it.first_hit_ob_id or it.ob_id)

        state_key = f"ob_radar_state:{it.radar_key}"
        prev_state = cache.get_state(state_key)
        dedup_key = build_radar_alert_dedup_key(it.symbol, it.tf_group, it.ob_id, it.reaction_state)
        last_sent_ts = cache.get_state(dedup_key)

        if should_emit_radar_alert(
            prev_state=str(prev_state) if prev_state is not None else None,
            new_state=it.reaction_state,
            last_sent_ts=float(last_sent_ts) if last_sent_ts is not None else None,
            now_ts=now_ts,
            cooldown_minutes=cd_min,
            symbol=it.symbol,
            allowed_symbols=tg_allowed_symbols,
        ):
            sent = await dispatch_ob_radar_transition_alert(repo=repo, item=it)
            if sent > 0:
                cache.set_state(dedup_key, now_ts)
                alerts_sent += sent
        cache.set_state(state_key, it.reaction_state)

    grouped = group_radar_items_by_tf(all_items)
    summary = " | ".join(
        f"{g}: total={len(grouped[g])} "
        f"(choch={sum(1 for x in grouped[g] if x.reaction_state == 'BOUNCE_WITH_CHOCH')}, "
        f"bounce={sum(1 for x in grouped[g] if x.reaction_state == 'BOUNCE')}, "
        f"in_range={sum(1 for x in grouped[g] if x.reaction_state == 'IN_RANGE')}, "
        f"broken={sum(1 for x in grouped[g] if x.reaction_state == 'BROKEN')})"
        for g in tf_groups
    )
    logger.info(
        "OB Radar cycle selesai: %d koin dipindai, %d zona aktif, %d alert Telegram (top-%d liquid) | %s",
        len(candidates),
        len(all_items),
        alerts_sent,
        tg_top_n,
        summary,
    )
    return len(all_items)


async def run_crypto_cycle(
    params: dict[str, Any],
    cache: LocalDataCache,
    repo: SupabaseRepo,
) -> int:
    radar_cfg = params.get("ob_radar") or {}
    if bool(radar_cfg.get("enabled", False)) and bool(radar_cfg.get("disable_all_signal_calls", False)):
        return await run_ob_radar_cycle(params, cache, repo)

    cfg = params["stage1_filters"]["crypto"]
    min_quote_vol = float(cfg["min_quote_volume_24h_usd"])
    pipeline_mode = str(params.get("engine", {}).get("pipeline", "v1_0"))
    provider = BinanceFuturesProvider(
        min_quote_volume_usd=min_quote_vol,
        exclude_bases=set(cfg["exclude_bases"]),
        max_candidates=None,
        include_illiquid=True,
    )
    candidates = await provider.fetch_universe()
    repo.upsert_assets(candidates)
    assets_map = repo.fetch_assets_map("crypto")

    sentiment = CryptoSentimentProvider()
    fng = await sentiment.fetch_fear_greed()
    batch_funding = await sentiment.fetch_all_premium_index()

    # C4: BTC regime brake on 4h (intraday/breakout) and 1d (swing)
    btc_regime_4h = "NEUTRAL"
    btc_regime_1d = "NEUTRAL"
    try:
        btc_4h = await provider.fetch_ohlcv("BTCUSDT", "4h", limit=120)
        if len(btc_4h) > 20:
            btc_regime_4h = _update_persisted_regime(cache, "regime:btc:4h", candles_to_df(btc_4h[:-1]), params)
        btc_1d = await _fetch_cached_htf_candles(provider, cache, "BTCUSDT", "1d", limit=250)
        if len(btc_1d) > 20:
            btc_regime_1d = _update_persisted_regime(cache, "regime:btc:1d", candles_to_df(btc_1d), params)
    except Exception as exc:
        logger.warning("Failed to update BTC regime: %s", exc)

    legacy_cfg = params.get("legacy_intraday") or {}
    legacy_on = bool(legacy_cfg.get("enabled"))
    legacy_version = str(legacy_cfg.get("version", "v1.0.0-intraday"))
    # When legacy_intraday is enabled the MAIN intraday call uses the frozen v1.0 algorithm;
    # v1.1 intraday is then evaluated only for the shadow versions (dev.1/dev.2, no notifications).
    active_strategies = ("intraday", "breakout", "swing")
    needed_tfs: set[str] = set()
    for st in active_strategies:
        tf_cfg = params["strategies"][st]["crypto_tf"]
        needed_tfs.update((str(tf_cfg["exec"]), str(tf_cfg["confirm"]), str(tf_cfg["bias"])))
    trend_cfg = params.get("trend_live") or {}
    trend_strats: tuple[str, ...] = (
        tuple(str(x) for x in trend_cfg.get("strategies", [])) if trend_cfg.get("enabled") else ()
    )
    for st in trend_strats:
        tf_cfg = params["strategies"][st]["crypto_tf"]
        needed_tfs.update((str(tf_cfg["exec"]), str(tf_cfg["bias"])))
    smc_cfg = params.get("smc_ob") or {}
    smc_on = bool(smc_cfg.get("enabled", False))
    smc_tf_pairs: tuple[str, ...] = (
        tuple(str(p) for p in smc_cfg.get("tf_pairs", list(SMC_TF_PAIRS.keys())) if str(p) in SMC_TF_PAIRS)
        if smc_on
        else ()
    )
    smc3_cfg = params.get("smc_3profile") or {}
    smc3_on = bool(smc3_cfg.get("enabled", False))
    smc3_tf_pairs: tuple[str, ...] = (
        tuple(str(p) for p in smc3_cfg.get("tf_pairs", list(LIVE_SMC_TF_PAIRS)) if str(p) in LIVE_SMC_TF_PAIRS)
        if smc3_on
        else ()
    )
    # Trend 4h & SMC OB HTFs need >=220 bars for EMA 200 / 60-bar channel; v1.1 keeps its usual window.
    extra_lim: dict[str, int] = {}
    if "trend_4h" in trend_strats:
        extra_lim["4h"] = max(extra_lim.get("4h", 0), 240)
    if smc_on:
        for tp in smc_tf_pairs:
            htf_name = SMC_TF_PAIRS[tp][0]
            if htf_name in {"1h", "4h"}:
                extra_lim[htf_name] = max(extra_lim.get(htf_name, 0), 240)
    if smc3_on:
        for tp in smc3_tf_pairs:
            htf_name, ltf_name = SMC_TF_PAIRS[tp]
            needed_tfs.update((htf_name, ltf_name))
            if htf_name == "4h":
                extra_lim["4h"] = max(extra_lim.get("4h", 0), 240)
    shadow_labels = shadow_version_labels(params) if pipeline_mode == "v1_1" else []
    trend_pairs: list[tuple[str, Any, float]] = []
    legacy_pairs: list[tuple[str, Any]] = []
    smc_ob_pairs: list[tuple[str, Any]] = []
    smc_sync_upserts: list[dict[str, Any]] = []
    smc_sync_deletes: list[str] = []
    smc3_pairs: list[tuple[str, Any]] = []
    smc3_sync_upserts: list[dict[str, Any]] = []
    smc3_sync_deletes: list[str] = []
    # Intraday v1.0 only on the N most liquid pairs (24h quote volume) to avoid thin, manipulated coins
    legacy_top_n = legacy_cfg.get("top_n_liquid")
    ranked = sorted(candidates, key=lambda a: float(a.avg_daily_value or 0.0), reverse=True)
    legacy_universe = {
        a.symbol for a in (ranked[: int(legacy_top_n)] if legacy_top_n else ranked)
    } if legacy_on else set()

    sem = asyncio.Semaphore(8)

    async def _scan_one(asset: Any) -> list[tuple[str, Any]]:
        row = assets_map.get(asset.symbol)
        if not row:
            return []
        asset_id = str(row["id"])
        tier = classify_crypto_tier(asset.avg_daily_value, min_quote_vol)

        tf_dfs: dict[str, Any] = {}
        trend_dfs: dict[str, Any] = {}
        async with sem:
            try:
                for tf in needed_tfs:
                    if tf in {"1d", "1w"}:
                        lim = 250 if tf == "1d" else 120
                        candles = await _fetch_cached_htf_candles(provider, cache, asset.symbol, tf, limit=lim)
                        tf_dfs[tf] = candles_to_df(candles)
                    else:
                        lim = 160 if tf in {"5m", "15m", "1h"} else 120
                        long_lim = max(lim, extra_lim.get(tf, 0))
                        candles = await provider.fetch_ohlcv(asset.symbol, tf, limit=long_lim)
                        full = candles_to_df(candles[:-1])  # C3: drop open candle
                        if long_lim > lim:
                            trend_dfs[tf] = full
                            full = full.iloc[-(lim - 1):].reset_index(drop=True)
                        tf_dfs[tf] = full
            except Exception:
                return []

        # SMC OB 3-Stage Lightweight Pipeline (Stage 1 HTF close -> Stage 2 Watchlist Touch -> Stage 3 Entry)
        if smc_on and smc_tf_pairs:
            try:
                cur_px = float(asset.last_price) if asset.last_price is not None else None
                for tp in smc_tf_pairs:
                    htf_tf, ltf_tf = SMC_TF_PAIRS[tp]
                    hdf_s = trend_dfs.get(htf_tf, tf_dfs.get(htf_tf))
                    if hdf_s is None or hdf_s.empty:
                        continue

                    existing_rows = cache.list_ob_watchlist(symbol=asset.symbol, tf_pair=tp)
                    zones = [WatchlistZone.from_storage_dict(r) for r in existing_rows]

                    # Stage 1: ONLY run HTF scan & pruning when a new HTF candle closes
                    htf_latest_ts = int(hdf_s["ts_ms"].iloc[-1])
                    htf_state_key = f"smc_ob_htf_ts:{asset.symbol}:{tp}"
                    if cache.get_state(htf_state_key) != htf_latest_ts:
                        cache.set_state(htf_state_key, htf_latest_ts)
                        zones, pruned_keys = stage1_update_htf_watchlist(
                            symbol=asset.symbol,
                            tf_pair=tp,
                            htf_df=hdf_s,
                            existing_zones=zones,
                            cfg=smc_cfg,
                        )
                        if pruned_keys:
                            cache.delete_ob_watchlist(pruned_keys)
                            smc_sync_deletes.extend(pruned_keys)
                        for z in zones:
                            d_row = {**z.to_storage_dict(), "zone_key": z.zone_key}
                            cache.upsert_ob_watchlist(z.zone_key, d_row)
                            smc_sync_upserts.append(d_row)

                    if not zones:
                        continue

                    # Stage 2: Monitor ONLY coins already in WATCHLIST; trigger LTF only when price enters HTF OB
                    touched_zones: list[WatchlistZone] = []
                    h_last_lo = float(hdf_s["low"].iloc[-1])
                    h_last_hi = float(hdf_s["high"].iloc[-1])
                    for z in zones:
                        if cur_px is not None:
                            z.last_price = cur_px
                        hit_live = cur_px is not None and (z.htf_ob_low <= cur_px <= z.htf_ob_high)
                        hit_bar = price_touches_zone(h_last_lo, h_last_hi, z.htf_ob_low, z.htf_ob_high)
                        if hit_live or hit_bar or z.status == "PREPARE_FOR_ENTRY":
                            touched_zones.append(z)

                    if not touched_zones:
                        continue

                    ldf_s = tf_dfs.get(ltf_tf)
                    if ldf_s is None or ldf_s.empty:
                        # Lazy fetch 5m ONLY for watched H1_M5 coins whose price entered the HTF OB
                        async with sem:
                            raw_ltf = await provider.fetch_ohlcv(asset.symbol, ltf_tf, limit=180)
                        if raw_ltf and len(raw_ltf) > 25:
                            ldf_s = candles_to_df(raw_ltf[:-1])
                    if ldf_s is None or ldf_s.empty:
                        continue

                    ltf_latest_ts = int(ldf_s["ts_ms"].iloc[-1])
                    ltf_state_key = f"smc_ob_ltf_ts:{asset.symbol}:{tp}"
                    is_new_ltf_bar = cache.get_state(ltf_state_key) != ltf_latest_ts
                    if is_new_ltf_bar:
                        cache.set_state(ltf_state_key, ltf_latest_ts)

                    for z in touched_zones:
                        if not is_new_ltf_bar and z.status == "PREPARE_FOR_ENTRY":
                            continue
                        z_upd, smc_draft = stage2_and_3_evaluate_zone_live(
                            zone=z,
                            ltf_df=ldf_s,
                            params=params,
                            tick_size=asset.tick_size,
                        )
                        if z_upd.entry_count >= int(smc_cfg.get("max_entries_per_htf_ob", 2)):
                            cache.delete_ob_watchlist([z_upd.zone_key])
                            smc_sync_deletes.append(z_upd.zone_key)
                        else:
                            d_row = {**z_upd.to_storage_dict(), "zone_key": z_upd.zone_key}
                            cache.upsert_ob_watchlist(z_upd.zone_key, d_row)
                            smc_sync_upserts.append(d_row)
                        if smc_draft is not None and bool(smc_cfg.get("live_publish_signals", True)):
                            if tier == "watchlist":
                                rb = dict(smc_draft.rule_breakdown)
                                rb["liquidity_label"] = "Likuiditas Rendah"
                                smc_draft = dataclasses.replace(smc_draft, tier="watchlist", rule_breakdown=rb)
                            smc_ob_pairs.append((asset_id, smc_draft))
            except Exception as exc:
                logger.warning("SMC OB scan failed %s: %r", asset.symbol, exc)

        # 3-Profile SMC Track B Live Monitor (PIVOT_50_BEP, LUX_100_OFF, LUX_50_BEP)
        # Reuses already-fetched 1d/4h/1h/15m DataFrames (0 extra API calls); D1_H1 & H4_M15 only; EMA21 NORMAL only.
        if smc3_on and smc3_tf_pairs:
            try:
                cur_px = float(asset.last_price) if asset.last_price is not None else None
                for tp in smc3_tf_pairs:
                    htf_tf, ltf_tf = SMC_TF_PAIRS[tp]
                    hdf_3 = trend_dfs.get(htf_tf, tf_dfs.get(htf_tf))
                    if hdf_3 is None or hdf_3.empty:
                        continue

                    existing_3 = cache.list_smc_watchlist(symbol=asset.symbol, tf_pair=tp)
                    items_3 = [SmcWatchlistItem.from_storage_dict(r) for r in existing_3]

                    # Stage 1: scan BOTH V1_Pivot & V2_LuxAlgo only on new HTF close (4H / 1D)
                    htf_latest_ts3 = int(hdf_3["ts_ms"].iloc[-1])
                    htf_key3 = f"smc3_htf_ts:{asset.symbol}:{tp}"
                    if cache.get_state(htf_key3) != htf_latest_ts3:
                        cache.set_state(htf_key3, htf_latest_ts3)
                        items_3, pruned_3 = stage1_scan_htf_both_engines(
                            symbol=asset.symbol,
                            tf_pair=tp,
                            htf_df=hdf_3,
                            existing_items=items_3,
                            cfg=smc3_cfg,
                        )
                        if pruned_3:
                            cache.delete_smc_watchlist(pruned_3)
                            smc3_sync_deletes.extend(pruned_3)
                        for it in items_3:
                            d3 = {**it.to_storage_dict(), "zone_key": it.zone_key}
                            cache.upsert_smc_watchlist(it.zone_key, d3)
                            smc3_sync_upserts.append(d3)

                    if not items_3:
                        continue

                    # Stage 2: monitor ONLY watched coins; trigger LTF refinement when price enters HTF OB
                    touched_3: list[SmcWatchlistItem] = []
                    h3_lo = float(hdf_3["low"].iloc[-1])
                    h3_hi = float(hdf_3["high"].iloc[-1])
                    for it in items_3:
                        if cur_px is not None:
                            it.last_price = cur_px
                        hit_live = cur_px is not None and (it.htf_ob_low <= cur_px <= it.htf_ob_high)
                        hit_bar = price_touches_zone(h3_lo, h3_hi, it.htf_ob_low, it.htf_ob_high)
                        if hit_live or hit_bar or it.status == "PREPARE_FOR_ENTRY":
                            touched_3.append(it)

                    if not touched_3:
                        continue

                    ldf_3 = tf_dfs.get(ltf_tf)
                    if ldf_3 is None or ldf_3.empty:
                        continue

                    ltf_latest_ts3 = int(ldf_3["ts_ms"].iloc[-1])
                    ltf_key3 = f"smc3_ltf_ts:{asset.symbol}:{tp}"
                    is_new_ltf3 = cache.get_state(ltf_key3) != ltf_latest_ts3
                    if is_new_ltf3:
                        cache.set_state(ltf_key3, ltf_latest_ts3)

                    for it in touched_3:
                        if not is_new_ltf3 and it.status == "PREPARE_FOR_ENTRY":
                            continue
                        it_upd, prof_drafts = stage2_and_3_evaluate_live_item(
                            item=it,
                            ltf_df=ldf_3,
                            params=params,
                            tick_size=asset.tick_size,
                        )
                        if it_upd.entry_count >= int(smc3_cfg.get("max_entries_per_htf_ob", 2)):
                            cache.delete_smc_watchlist([it_upd.zone_key])
                            smc3_sync_deletes.append(it_upd.zone_key)
                        else:
                            d3 = {**it_upd.to_storage_dict(), "zone_key": it_upd.zone_key}
                            cache.upsert_smc_watchlist(it_upd.zone_key, d3)
                            smc3_sync_upserts.append(d3)
                        if prof_drafts and bool(smc3_cfg.get("live_publish_signals", True)):
                            for pdraft in prof_drafts:
                                if tier == "watchlist":
                                    rb = dict(pdraft.rule_breakdown)
                                    rb["liquidity_label"] = "Likuiditas Rendah"
                                    pdraft = dataclasses.replace(pdraft, tier="watchlist", rule_breakdown=rb)
                                smc3_pairs.append((asset_id, pdraft))
            except Exception as exc:
                logger.warning("SMC 3-profile scan failed %s: %r", asset.symbol, exc)

        # Intraday v1.0 (frozen original algorithm, own version label)
        if legacy_on and "15m" in tf_dfs and asset.symbol in legacy_universe:
            l_key = f"last_exec_close_ts:{asset.symbol}:intraday_legacy"
            l_latest = int(tf_dfs["15m"]["ts_ms"].iloc[-1]) if not tf_dfs["15m"].empty else 0
            if l_latest and cache.get_state(l_key) != l_latest:
                cache.set_state(l_key, l_latest)
                try:
                    for ld in evaluate_legacy_intraday(
                        symbol=asset.symbol,
                        exec_df=tf_dfs["15m"],
                        confirm_df=tf_dfs.get("1h"),
                        bias_df=tf_dfs.get("4h"),
                        tick_size=asset.tick_size,
                        fear_greed=fng,
                        price_change_24h_pct=asset.price_change_24h_pct,
                        version=legacy_version,
                    ):
                        if tier == "watchlist":
                            rb = dict(ld.rule_breakdown)
                            rb["liquidity_label"] = "Likuiditas Rendah"
                            ld = dataclasses.replace(ld, tier="watchlist", rule_breakdown=rb)
                        legacy_pairs.append((asset_id, ld))
                except Exception as exc:
                    logger.warning("Legacy intraday eval failed %s: %r", asset.symbol, exc)

        # Trend-following forward test (own version label; liquid coins only)
        if trend_strats and (tier == "signal" or not trend_cfg.get("only_liquid", True)):
            for strat in trend_strats:
                tcfg = params["strategies"][strat]["crypto_tf"]
                t_exec, t_bias = str(tcfg["exec"]), str(tcfg["bias"])
                edf_t = trend_dfs.get(t_exec, tf_dfs.get(t_exec))
                if edf_t is None or edf_t.empty:
                    continue
                t_key = f"last_exec_close_ts:{asset.symbol}:{strat}"
                t_latest = int(edf_t["ts_ms"].iloc[-1])
                if cache.get_state(t_key) == t_latest:
                    continue
                cache.set_state(t_key, t_latest)
                # only fresh closes: the entry must happen right after the bar closes (like the backtest)
                t_close_ms = t_latest + {"1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}.get(t_exec, 86_400_000)
                t_age_min = (datetime.now(timezone.utc).timestamp() * 1000 - t_close_ms) / 60_000
                if t_age_min > float(params["strategies"][strat].get("ttl_minutes_crypto", 60)):
                    continue
                try:
                    td = evaluate_trend_signal(
                        symbol=asset.symbol,
                        strategy_type=strat,
                        exec_df=edf_t,
                        bias_df=trend_dfs.get(t_bias, tf_dfs.get(t_bias)),
                        params=params,
                        tick_size=asset.tick_size,
                    )
                except Exception as exc:
                    logger.warning("Trend eval failed %s %s: %r", asset.symbol, strat, exc)
                    td = None
                if td is not None:
                    if tier == "watchlist":  # illiquid coin: kept as a sample, no Telegram, no daily cap
                        rb = dict(td.rule_breakdown)
                        rb["liquidity_label"] = "Likuiditas Rendah"
                        td = dataclasses.replace(td, tier="watchlist", rule_breakdown=rb)
                    trend_pairs.append((asset_id, td, float(asset.avg_daily_value or 0.0)))

        raw_drafts: list[Any] = []
        for strat in active_strategies:
            tf_cfg = params["strategies"][strat]["crypto_tf"]
            edf = tf_dfs.get(str(tf_cfg["exec"]))
            cdf = tf_dfs.get(str(tf_cfg["confirm"]))
            bdf = tf_dfs.get(str(tf_cfg["bias"]))
            if edf is None or edf.empty:
                continue

            # C3: Only evaluate when a NEW Exec candle has closed
            latest_ts = int(edf["ts_ms"].iloc[-1])
            exec_key = f"last_exec_close_ts:{asset.symbol}:{strat}"
            if cache.get_state(exec_key) == latest_ts:
                continue
            cache.set_state(exec_key, latest_ts)

            if pipeline_mode == "v1_1":
                btc_reg = btc_regime_1d if strat == "swing" else btc_regime_4h
                main_drafts = [] if (legacy_on and strat == "intraday") else (
                    evaluate_strategy_v11(
                        market="crypto",
                        symbol=asset.symbol,
                        strategy_type=strat,
                        exec_df=edf,
                        confirm_df=cdf,
                        bias_df=bdf,
                        params=params,
                        tick_size=asset.tick_size,
                        sentiment_data=None,
                        btc_regime=btc_reg,
                        latest_funding=batch_funding.get(asset.symbol),
                        defer_board_gate=True,
                    )
                )
                raw_drafts.extend(main_drafts)
                # Shadow versions: same data, older rule sets (own strategy_version, no notifications)
                for sv in shadow_labels:
                    vp = variant_params(params, sv)
                    try:
                        sdrafts = evaluate_strategy_v11(
                            market="crypto",
                            symbol=asset.symbol,
                            strategy_type=strat,
                            exec_df=edf,
                            confirm_df=cdf,
                            bias_df=bdf,
                            params=vp,
                            tick_size=asset.tick_size,
                            sentiment_data=None,
                            btc_regime=btc_reg,
                            latest_funding=batch_funding.get(asset.symbol),
                            defer_board_gate=board_gate_of(params, sv) == "after_context",
                        )
                    except Exception as exc:
                        logger.warning("Shadow %s eval failed %s %s: %r", sv, asset.symbol, strat, exc)
                        continue
                    for sd in sdrafts:
                        rb = dict(sd.rule_breakdown)
                        rb["shadow"] = True
                        raw_drafts.append(dataclasses.replace(sd, strategy_version=sv, rule_breakdown=rb))
            else:
                raw_drafts.extend(
                    evaluate_strategy(
                        market="crypto",
                        symbol=asset.symbol,
                        strategy_type=strat,
                        exec_df=edf,
                        confirm_df=cdf,
                        bias_df=bdf,
                        params=params,
                        tick_size=asset.tick_size,
                        sentiment_data=None,
                    )
                )

        if not raw_drafts:
            return []

        # C1: Lazy per-draft 7d funding + OI/L-S fetch
        snap_dict: dict[str, Any] = {
            "fear_greed_index": fng,
            "price_change_24h_pct": asset.price_change_24h_pct,
            "funding_rate": batch_funding.get(asset.symbol),
        }
        funding_7d: list[float] = []
        try:
            funding_7d = await sentiment.fetch_funding_history_7d(asset.symbol)
            sym_sent = await sentiment.fetch_symbol_sentiment(
                asset.symbol, fear_greed_index=fng, prefetched_funding=batch_funding.get(asset.symbol)
            )
            snap_dict.update(
                {
                    "funding_rate": sym_sent.funding_rate,
                    "open_interest_usd": sym_sent.open_interest_usd,
                    "oi_change_24h_pct": sym_sent.oi_change_24h_pct,
                    "long_short_ratio": sym_sent.long_short_ratio,
                    "taker_buy_sell_ratio": sym_sent.taker_buy_sell_ratio,
                }
            )
        except Exception:
            pass

        enriched_pairs: list[tuple[str, Any]] = []
        for d in raw_drafts:
            shadow = d.strategy_version in shadow_labels
            dp = variant_params(params, d.strategy_version) if shadow else params
            # C2: Verify 7d funding veto with full 7d history
            if pipeline_mode == "v1_1":
                fv = check_funding_veto(
                    d.direction,
                    latest_funding=snap_dict.get("funding_rate"),
                    funding_history_7d=funding_7d,
                    params=dp,
                )
                if fv.triggered:
                    continue
            ed = apply_context(d, snap_dict, dp)
            # SC2: final 65 gate on the combined score (after context), not on tech alone
            # (dev.1 shadow: the gate already ran on tech_score inside the pipeline)
            gate_after = (not shadow) or board_gate_of(params, d.strategy_version) == "after_context"
            if pipeline_mode == "v1_1" and gate_after and not passes_board_gate(ed, dp):
                continue
            if tier == "watchlist":
                rb = dict(ed.rule_breakdown)
                rb["liquidity_label"] = "Likuiditas Rendah"
                ed = dataclasses.replace(ed, tier="watchlist", rule_breakdown=rb)
            enriched_pairs.append((asset_id, ed))
        return enriched_pairs

    nested = await asyncio.gather(*(_scan_one(a) for a in candidates))
    every_pair: list[tuple[str, Any]] = [pair for sub in nested for pair in sub]
    all_pairs = [(a, d) for a, d in every_pair if d.strategy_version not in shadow_labels]
    shadow_pairs = [(a, d) for a, d in every_pair if d.strategy_version in shadow_labels]

    # C5: Rolling 60-min correlation cap across all cycle drafts ranked by confidence_score
    corr_cfg = params.get("correlation", {})
    existing_1h = repo.count_recent_signals_by_direction(
        "crypto", minutes=60, strategy_version=str(params["strategy_version"])
    )
    draft_to_asset = {id(d): aid for aid, d in all_pairs}
    accepted_drafts, skipped_drafts = apply_crypto_correlation_cap(
        [d for _, d in all_pairs],
        existing_counts_1h=existing_1h,
        max_per_hour_per_direction=int(corr_cfg.get("max_signals_per_hour_per_direction", 3)),
        enabled=bool(corr_cfg.get("enabled", True)),
    )
    for sk in skipped_drafts:
        logger.info(
            "SKIPPED_CAP [CRYPTO %s %s %s] skor=%.1f",
            sk.symbol,
            sk.strategy_type,
            sk.direction,
            sk.confidence_score,
        )

    new_signals = 0
    for d in accepted_drafts:
        aid = draft_to_asset[id(d)]
        new_signals += await _publish_drafts(repo=repo, asset_id=aid, drafts=[d], params=params)

    trend_published = await _publish_trend_drafts(repo=repo, params=params, trend_pairs=trend_pairs)
    new_signals += trend_published

    # Intraday v1.0: no correlation cap (as in v1.0); cooldown per version; current timeout rules
    legacy_published = 0
    for aid, ld in legacy_pairs:
        try:
            legacy_published += await _publish_drafts(repo=repo, asset_id=aid, drafts=[ld], params=params)
        except Exception as exc:
            logger.warning("Intraday v1.0 insert failed %s: %r", ld.symbol, exc)
    new_signals += legacy_published

    # SMC OB 3-Stage sync (WATCHLIST + PREPARE_FOR_ENTRY) & Stage 3 SIGNAL_ENTRY publish
    smc_published = 0
    if smc_on:
        if smc_sync_deletes:
            repo.delete_ob_watchlist_keys(list(dict.fromkeys(smc_sync_deletes)))
        if smc_sync_upserts:
            dedup_upserts = {str(r["zone_key"]): r for r in smc_sync_upserts}
            repo.upsert_ob_watchlist(list(dedup_upserts.values()))
        for aid, sd in smc_ob_pairs:
            try:
                smc_published += await _publish_drafts(repo=repo, asset_id=aid, drafts=[sd], params=params)
            except Exception as exc:
                logger.warning(
                    "SMC OB signal insert failed %s (%r) — jalankan migration 20261223000001_smc_ob.sql di Supabase",
                    sd.symbol,
                    exc,
                )
    new_signals += smc_published

    # 3-Profile SMC Track B sync (WATCHLIST + PREPARE_FOR_ENTRY) & Stage 3 SIGNAL_ENTRY publish
    # No global cross-profile dedupe: PIVOT_50_BEP, LUX_100_OFF, and LUX_50_BEP publish independently.
    smc3_published = 0
    if smc3_on:
        if smc3_sync_deletes:
            repo.delete_smc_watchlist_keys(list(dict.fromkeys(smc3_sync_deletes)))
        if smc3_sync_upserts:
            dedup_3 = {str(r["zone_key"]): r for r in smc3_sync_upserts}
            repo.upsert_smc_watchlist(list(dedup_3.values()))
        for aid, sd3 in smc3_pairs:
            try:
                smc3_published += await _publish_drafts(repo=repo, asset_id=aid, drafts=[sd3], params=params)
            except Exception as exc:
                logger.warning(
                    "SMC 3-profile insert failed %s [%s] (%r) — jalankan migration 20261223000002_smc_3profile.sql di Supabase",
                    sd3.symbol,
                    sd3.strategy_version,
                    exc,
                )
    new_signals += smc3_published

    # Shadow versions AFTER the main version (so the main signal always wins the per-candle slot),
    # each with its own correlation cap count; no Telegram / Inbox.
    shadow_published = 0
    for sv in shadow_labels:
        sv_pairs = [(a, d) for a, d in shadow_pairs if d.strategy_version == sv]
        if not sv_pairs:
            continue
        vp = variant_params(params, sv)
        sv_to_asset = {id(d): a for a, d in sv_pairs}
        sv_ok, _sv_skip = apply_crypto_correlation_cap(
            [d for _, d in sv_pairs],
            existing_counts_1h=repo.count_recent_signals_by_direction("crypto", minutes=60, strategy_version=sv),
            max_per_hour_per_direction=int(corr_cfg.get("max_signals_per_hour_per_direction", 3)),
            enabled=bool(corr_cfg.get("enabled", True)),
        )
        for d in sv_ok:
            try:
                shadow_published += await _publish_drafts(
                    repo=repo, asset_id=sv_to_asset[id(d)], drafts=[d], params=vp, notify=False
                )
            except Exception as exc:
                logger.warning("Shadow %s insert failed %s %s: %r", sv, d.symbol, d.strategy_type, exc)

    # C1: Hourly sentiment snapshot for top 100 liquid coins (research dataset E1)
    now_ts = int(datetime.now(timezone.utc).timestamp())
    last_snap_ts = int(cache.get_state("last_crypto_sent_snap_ts", 0) or 0)
    if now_ts - last_snap_ts >= 3300:
        top_liquid = sorted(
            [a for a in candidates if a.is_liquid],
            key=lambda a: float(a.avg_daily_value or 0.0),
            reverse=True,
        )[:100]
        for a in top_liquid:
            fr = batch_funding.get(a.symbol)
            if fr is not None or fng is not None:
                cache.record_sentiment_snapshot(
                    a.symbol,
                    {"funding_rate": fr, "fear_greed_index": fng, "price": a.last_price},
                )
        cache.set_state("last_crypto_sent_snap_ts", now_ts)

    cache.set_state("last_crypto_skipped_cap", len(skipped_drafts))
    logger.info(
        "Crypto FULL scan (%s) analyzed %d pairs, published %d signals (intraday v1.0 %d, trend %d of %d candidates, smc_ob %d, smc_3profile %d, shadow %d), skipped_cap=%d (BTC 4h=%s, 1d=%s, F&G=%s)",
        pipeline_mode,
        len(candidates),
        new_signals,
        legacy_published,
        trend_published,
        len(trend_pairs),
        smc_published,
        smc3_published,
        shadow_published,
        len(skipped_drafts),
        btc_regime_4h,
        btc_regime_1d,
        fng,
    )
    return new_signals


async def run_idx_cycle(
    params: dict[str, Any],
    cache: LocalDataCache,
    repo: SupabaseRepo,
) -> int:
    if bool((params.get("ob_radar") or {}).get("disable_all_signal_calls", False)):
        logger.debug("IDX signal calls disabled (OB Radar mode — No Auto-Trade / No Calls)")
        return 0
    cfg = params["stage1_filters"]["idx"]
    pipeline_mode = str(params.get("engine", {}).get("pipeline", "v1_0"))
    holidays = repo.fetch_idx_holidays()
    fca_codes = repo.fetch_reference_list("FCA")
    syariah_codes = repo.fetch_reference_list("ISSI")
    provider = YFinanceIdxProvider(
        chunk_size=int(cfg["batch_chunk_size"]),
        chunk_delay_sec=float(cfg["batch_delay_sec"]),
        min_avg_daily_value_idr=float(cfg["min_avg_daily_value_20d_idr"]),
        min_price_idr=float(cfg["min_price_idr"]),
        fca_codes=fca_codes,
        syariah_codes=syariah_codes,
        include_illiquid=True,
    )
    candidates, candles_map = await provider.fetch_universe_with_1d_candles()
    repo.upsert_assets(candidates)
    assets_map = repo.fetch_assets_map("idx")

    now_wib = datetime.now(WIB)
    today_str = now_wib.strftime("%Y-%m-%d")
    session = get_idx_session_status(now_wib, holidays)
    eod_time_str = str(params.get("idx_sessions", {}).get("eod_scan_time", "17:15"))
    eod_h, eod_m = (int(x) for x in eod_time_str.split(":"))
    is_trading_day = now_wib.weekday() < 5 and (today_str not in holidays)
    is_eod_window = is_trading_day and (now_wib.hour, now_wib.minute) >= (eod_h, eod_m)

    # I1: Only evaluate IDX breakout/swing ONCE per trading day after eod_scan_time (17:15 WIB)
    last_eod_date = cache.get_state("last_idx_eod_scan_date")
    should_evaluate_eod = is_eod_window and (last_eod_date != today_str)

    # I6: IHSG (^JKSE) 1D regime brake with 2-bar hysteresis
    ihsg_regime = "NEUTRAL"
    ihsg_candles = candles_map.get("^JKSE", [])
    if len(ihsg_candles) >= 25:
        df_ihsg = drop_partial_idx_1d_bar(candles_to_df(ihsg_candles), now_wib=now_wib)
        ihsg_regime = _update_persisted_regime(cache, "regime:idx:jkse", df_ihsg, params)

    new_signals = 0
    uploaded_snapshots = 0
    cycle_drafts: list[tuple[str, Any, str | None]] = []

    for idx_rank, asset in enumerate(candidates):
        row = assets_map.get(asset.symbol)
        if not row:
            continue
        asset_id = str(row["id"])
        candles_1d = candles_map.get(asset.symbol, [])
        if len(candles_1d) < 40:
            continue
        cache.upsert_candles("idx", asset.symbol, "1d", candles_1d)

        if idx_rank < 60:
            repo.upload_ohlcv_snapshot("idx", asset.symbol, "1d", candles_1d)
            uploaded_snapshots += 1

        if not should_evaluate_eod:
            continue
        if not is_idx_eligible_for_eval(asset, cfg):
            continue

        sector = row.get("sector")
        df_1d = drop_partial_idx_1d_bar(candles_to_df(candles_1d), now_wib=now_wib)
        if len(df_1d) < 40:
            continue
        df_1w = resample_weekly(df_1d, now_wib=now_wib)

        raw_drafts: list[Any] = []
        for strat in ("breakout", "swing"):
            if pipeline_mode == "v1_1":
                raw_drafts.extend(
                    evaluate_strategy_v11(
                        market="idx",
                        symbol=asset.symbol,
                        strategy_type=strat,
                        exec_df=df_1d,
                        confirm_df=df_1w if len(df_1w) >= 25 else df_1d,
                        bias_df=df_1d,
                        params=params,
                        fundamental_data=None,
                        sector=sector,
                        ihsg_regime=ihsg_regime,
                        defer_board_gate=True,
                    )
                )
            else:
                raw_drafts.extend(
                    evaluate_strategy(
                        market="idx",
                        symbol=asset.symbol,
                        strategy_type=strat,
                        exec_df=df_1d,
                        confirm_df=df_1w if len(df_1w) >= 25 else df_1d,
                        bias_df=df_1d,
                        params=params,
                        fundamental_data=None,
                        sector=sector,
                    )
                )

        if raw_drafts:
            override = repo.fetch_idx_fundamental_override(asset_id)
            merged_fund: dict[str, Any] = {}
            if override:
                for k in ("per", "pbv", "roe_pct", "der", "npm_pct", "eps_growth_yoy_pct", "revenue_growth_yoy_pct", "dividend_yield_pct"):
                    if override.get(k) is not None:
                        merged_fund[k] = override[k]
            for d in raw_drafts:
                ed = apply_context(d, merged_fund, params, sector=sector)
                # SC2: final 65 gate on the combined score (after context)
                if pipeline_mode == "v1_1" and not passes_board_gate(ed, params):
                    continue
                cycle_drafts.append((asset_id, ed, sector))

    # I7: Apply IDX sector cap across all EOD scan drafts
    skipped_cap = 0
    if should_evaluate_eod:
        sec_cfg = params.get("idx_sector_cap", {})
        draft_to_asset = {id(d): aid for aid, d, _ in cycle_drafts}
        accepted_pairs, skipped_pairs = apply_idx_sector_cap(
            [(d, sec) for _, d, sec in cycle_drafts],
            max_per_sector=int(sec_cfg.get("max_per_sector_per_scan", 2)),
            enabled=bool(sec_cfg.get("enabled", True)),
        )
        skipped_cap = len(skipped_pairs)
        for sk_d, sk_sec in skipped_pairs:
            logger.info(
                "SKIPPED_CAP [IDX %s %s sector=%s] skor=%.1f",
                sk_d.symbol,
                sk_d.strategy_type,
                sk_sec or "UNKNOWN",
                sk_d.confidence_score,
            )
        for d, _ in accepted_pairs:
            aid = draft_to_asset[id(d)]
            pub = await _publish_drafts(
                repo=repo,
                asset_id=aid,
                drafts=[d],
                params=params,
                holiday_dates=holidays,
                is_next_day_plan=True,
            )
            new_signals += pub
            if pub > 0:
                c1d = candles_map.get(d.symbol, [])
                if c1d:
                    repo.upload_ohlcv_snapshot("idx", d.symbol, "1d", c1d)
                    uploaded_snapshots += 1
        cache.set_state("last_idx_eod_scan_date", today_str)

    logger.info(
        "IDX scan (%s) stocks=%d, eod_eval=%s, published=%d, skipped_cap=%d, ihsg=%s, session=%s",
        pipeline_mode,
        len(candidates),
        should_evaluate_eod,
        new_signals,
        skipped_cap,
        ihsg_regime,
        session,
    )
    return new_signals


async def run_idx_sunday_fundamentals_job(
    params: dict[str, Any],
    cache: LocalDataCache,
    repo: SupabaseRepo,
) -> int:
    """I5: Weekly Sunday job refreshing Yahoo fundamentals & non-null sectors for liquid IDX stocks."""
    now_wib = datetime.now(WIB)
    week_key = f"{now_wib.isocalendar().year}-W{now_wib.isocalendar().week:02d}"
    if now_wib.weekday() != 6 or cache.get_state("last_idx_fundamental_week") == week_key:
        return 0
    assets_map = repo.fetch_assets_map("idx")
    provider = YFinanceIdxProvider()
    updated = 0
    for sym, row in assets_map.items():
        if not row.get("is_liquid"):
            continue
        asset_id = str(row["id"])
        snap = await provider.fetch_fundamental_snapshot(sym)
        if snap.get("sector"):
            repo.update_asset_sector(asset_id, str(snap["sector"]))
        score, meta = score_idx_fundamental(snap, sector=snap.get("sector") or row.get("sector"))
        repo.upsert_idx_fundamental(
            asset_id=asset_id,
            metrics=snap,
            score=score,
            completeness_ratio=float(meta.get("completeness_ratio", 0.0)),
            data_source="yfinance",
        )
        cache.record_fundamental_snapshot(sym, {**snap, "fundamental_score": score})
        updated += 1
        await asyncio.sleep(1.5)
    cache.set_state("last_idx_fundamental_week", week_key)
    logger.info("I5 Sunday IDX fundamentals job updated %d liquid stocks", updated)
    return updated


async def run_candle_eval_cycle(
    params: dict[str, Any],
    repo: SupabaseRepo,
    *,
    market: str,
) -> None:
    """
    M1: Evaluates signal validity, shadow forward-test (`signal_performance`), and active trades
    using strictly CLOSED OHLC candles (Crypto 5m, IDX 1d after 16:15 WIB).
    """
    if bool((params.get("ob_radar") or {}).get("disable_auto_trade", False)):
        logger.debug("Auto-trade & TP/SL eval disabled (OB Radar mode — No Auto-Trade / No Calls)")
        return
    if not repo.enabled:
        return
    now = datetime.now(timezone.utc)
    near_sl_ratio = float(params["general"]["near_sl_warning_ratio"])
    tf = "5m" if market == "crypto" else "1d"

    live_signals = [s for s in repo.fetch_live_signals() if str(s.get("market")) == market]
    open_perfs = [
        p
        for p in repo.fetch_open_signal_performances()
        if str((p.get("signals") or {}).get("market")) == market
    ]
    running_trades = [t for t in repo.fetch_running_active_trades() if str(t.get("market")) == market]

    # Collect unique symbols + earliest needed timestamp per symbol
    earliest_ms_by_sym: dict[str, int] = {}

    def _track_sym(sym: str | None, iso_ts: str | None) -> None:
        if not sym or not iso_ts:
            return
        try:
            dt = datetime.fromisoformat(str(iso_ts).replace("Z", "+00:00"))
            ts_ms = int(dt.timestamp() * 1000) - (86_400_000 if market == "idx" else 300_000)
        except ValueError:
            return
        prev = earliest_ms_by_sym.get(sym)
        if prev is None or ts_ms < prev:
            earliest_ms_by_sym[sym] = ts_ms

    for sig in live_signals:
        _track_sym((sig.get("assets") or {}).get("symbol"), sig.get("created_at"))
    for perf in open_perfs:
        sig = perf.get("signals") or {}
        _track_sym((sig.get("assets") or {}).get("symbol"), perf.get("last_eval_candle_ts") or sig.get("created_at"))
    for trade in running_trades:
        _track_sym((trade.get("assets") or {}).get("symbol"), trade.get("opened_at"))

    if not earliest_ms_by_sym:
        return

    candles_by_sym: dict[str, list[Any]] = {}
    if market == "crypto":
        provider = BinanceFuturesProvider()
        sem = asyncio.Semaphore(8)

        async def _load_one(sym: str, since_ms: int) -> None:
            async with sem:
                try:
                    candles_by_sym[sym] = await fetch_closed_candles(
                        "crypto", sym, tf, since_ms, provider=provider, now_utc=now
                    )
                except Exception as exc:
                    logger.warning("Crypto candle_feed fetch failed for %s: %r", sym, exc)

        await asyncio.gather(*(_load_one(s, ms) for s, ms in earliest_ms_by_sym.items()))
    else:
        min_since = min(earliest_ms_by_sym.values())
        candles_by_sym = await fetch_idx_closed_candles_batch(
            list(earliest_ms_by_sym.keys()), min_since, now_utc=now
        )

    # 1. Signal Entry Validity using min low / max high of closed candles since signal created
    for sig in live_signals:
        asset = sig.get("assets") or {}
        sym = str(asset.get("symbol") or "")
        eligible = select_candles_for_signal(
            candles_by_sym.get(sym, []),
            market=market,
            timeframe=tf,
            created_at_iso=str(sig["created_at"]),
            candle_time_iso=sig.get("candle_time"),
        )
        if not eligible:
            continue
        min_low = min(c.low for c in eligible)
        max_high = max(c.high for c in eligible)
        latest_close = eligible[-1].close
        expires_at = datetime.fromisoformat(str(sig["expires_at"]).replace("Z", "+00:00"))
        res = evaluate_signal_validity(
            direction=str(sig["direction"]),
            entry_min=float(sig["entry_min"]),
            entry_max=float(sig["entry_max"]),
            stop_loss=float(sig["stop_loss"]),
            tp1=float(sig["tp1"]),
            current_price=latest_close,
            candle_high=max_high,
            candle_low=min_low,
            now=now,
            expires_at=expires_at,
            missed_ratio=effective_missed_ratio(
                entry_style_of(sig.get("rule_breakdown")), params_for_version(params, sig.get("strategy_version"))
            ),
            near_sl_ratio=near_sl_ratio,
        )
        if res.status != sig["validity_status"]:
            repo.update_signal_validity(str(sig["id"]), res.status, res.live_rr, res.price_deviation_pct)

    # 2. Shadow Forward-Test Tracker (real closed OHLC bars + last_eval_candle_ts)
    for perf in open_perfs:
        sig = perf.get("signals")
        if not sig:
            continue
        asset = sig.get("assets") or {}
        sym = str(asset.get("symbol") or "")
        update, events = evaluate_perf_on_candles(
            sig,
            perf,
            candles_by_sym.get(sym, []),
            timeframe=tf,
            fees_cfg=params.get("fees"),
            missed_ratio=effective_missed_ratio(
                entry_style_of(sig.get("rule_breakdown")), params_for_version(params, sig.get("strategy_version"))
            ),
        )
        if update:
            repo.update_signal_performance(str(perf["signal_id"]), update)
            if is_shadow_signal(sig):
                continue
            for evt, evt_px, realized_r in events:
                await dispatch_signal_outcome_notifications(
                    repo=repo,
                    signal=sig,
                    event=evt,
                    price=evt_px,
                    realized_r=realized_r,
                )

    # 3. User-Locked Active Trade Monitor using min low / max high of closed candles since opened_at
    for trade in running_trades:
        asset = trade.get("assets") or {}
        sym = str(asset.get("symbol") or "")
        opened_at = str(trade.get("opened_at") or now.isoformat())
        eligible = select_candles_for_signal(
            candles_by_sym.get(sym, []),
            market=market,
            timeframe=tf,
            created_at_iso=opened_at,
        )
        if not eligible:
            continue
        min_low = min(c.low for c in eligible)
        max_high = max(c.high for c in eligible)
        latest_close = eligible[-1].close
        upd = evaluate_active_trade(trade, candle_high=max_high, candle_low=min_low, candle_close=latest_close)
        payload: dict[str, Any] = {}
        now_iso = now.isoformat()
        if upd.new_status and upd.new_status != trade["status"]:
            payload["status"] = upd.new_status
            if upd.hit_event == "HIT_TP1":
                payload["tp1_hit_at"] = now_iso
            elif upd.hit_event == "HIT_TP2":
                payload["tp2_hit_at"] = now_iso
            elif upd.hit_event == "HIT_TP3":
                payload["tp3_hit_at"] = now_iso
                payload["close_price"] = upd.close_price
                payload["realized_pnl_pct"] = upd.realized_pnl_pct
                payload["closed_at"] = now_iso
            elif upd.hit_event == "HIT_SL":
                payload["sl_hit_at"] = now_iso
                payload["close_price"] = upd.close_price
                payload["realized_pnl_pct"] = upd.realized_pnl_pct
                payload["closed_at"] = now_iso

            repo.insert_inbox_notification(
                user_id=str(trade["user_id"]),
                category="ACTIVE_TRADE",
                market=str(trade["market"]),
                active_trade_id=str(trade["id"]),
                title=f"{upd.hit_event}: {asset.get('base_code', asset.get('symbol', ''))}",
                body=f"Posisi {trade['direction']} mencapai {upd.hit_event} pada harga {latest_close}.",
            )
            await dispatch_active_trade_telegram(
                repo=repo,
                user_id=str(trade["user_id"]),
                trade_id=str(trade["id"]),
                asset_id=str(trade["asset_id"]),
                symbol=str(asset.get("symbol", "")),
                direction=str(trade["direction"]),
                event=str(upd.hit_event),
                price=latest_close,
                note=upd.reversal_note,
            )
        if upd.has_reversal_warning and not trade.get("has_reversal_warning"):
            payload["has_reversal_warning"] = True
            payload["reversal_note"] = upd.reversal_note
        if payload:
            repo.update_active_trade(str(trade["id"]), payload)


async def run_monitor_cycle(params: dict[str, Any], repo: SupabaseRepo) -> None:
    """
    Lightweight 30s live-display check (M1: forward-test, validity INVALIDATED/MISSED,
    and active trades are evaluated on closed candles in `run_candle_eval_cycle`).
    """
    if not repo.enabled:
        return
    now = datetime.now(timezone.utc)
    for sig in repo.fetch_live_signals():
        expires_at = datetime.fromisoformat(str(sig["expires_at"]).replace("Z", "+00:00"))
        if now > expires_at and sig["validity_status"] in {"IDEAL", "LATE"}:
            repo.update_signal_validity(
                str(sig["id"]),
                "EXPIRED",
                float(sig.get("live_rr") or sig.get("initial_rr") or 0.0),
                float(sig.get("price_deviation_pct") or 0.0),
            )


async def heartbeat_loop(repo: SupabaseRepo, version: str, interval_sec: int) -> None:
    while True:
        try:
            holidays = repo.fetch_idx_holidays()
            repo.upsert_heartbeat(
                service_name="local_runner",
                status="ok",
                meta={
                    "strategy_version": version,
                    "idx_session": get_idx_session_status(holiday_dates=holidays),
                },
            )
        except Exception as exc:
            logger.error("Heartbeat update failed: %r", exc)
        await asyncio.sleep(interval_sec)


async def run_engine(
    once: bool = False,
    send_digest_now: bool = False,
    test_telegram: bool = False,
) -> None:
    load_env()
    params = load_strategy_params()
    version = str(params["strategy_version"])
    cache = LocalDataCache(get_data_dir() / "local_cache.sqlite3")
    repo = SupabaseRepo()

    if test_telegram:
        from engine.notifications.telegram_bot import send_telegram_message

        token_set = bool(os.getenv("TELEGRAM_BOT_TOKEN", "").strip())
        logger.info("TELEGRAM_BOT_TOKEN set: %s", token_set)
        prefs = repo.fetch_all_user_preferences()
        if not prefs:
            logger.warning("Tidak ada baris di user_preferences.")
            return
        for pref in prefs:
            chat_id = str(pref.get("telegram_chat_id") or "").strip()
            enabled = bool(pref.get("telegram_enabled"))
            logger.info(
                "User %s: telegram_enabled=%s, chat_id=%s, quiet=%s-%s, min_score=%s",
                str(pref["user_id"])[:8],
                enabled,
                chat_id or "(kosong)",
                pref.get("quiet_hours_start"),
                pref.get("quiet_hours_end"),
                pref.get("telegram_min_score"),
            )
            if not chat_id:
                logger.warning("Skip: telegram_chat_id kosong di Web /settings.")
                continue
            ok = await send_telegram_message(
                chat_id,
                "✅ Tes Notifikasi Auto-Signal Trading berhasil!\nBot & Chat ID kamu sudah terhubung.",
            )
            logger.info("Hasil kirim tes Telegram ke %s: %s", chat_id, "BERHASIL" if ok else "GAGAL")
        return

    if send_digest_now:
        holidays = repo.fetch_idx_holidays()
        sent = run_idx_next_day_email_digest(repo, holiday_dates=holidays, force=True)
        logger.info("Manual IDX Next-Day Buy Plan email digest sent to %d user(s)", sent)
        return

    if once:
        await run_crypto_cycle(params, cache, repo)
        await run_idx_cycle(params, cache, repo)
        await run_candle_eval_cycle(params, repo, market="crypto")
        await run_candle_eval_cycle(params, repo, market="idx")
        await run_monitor_cycle(params, repo)
        repo.upsert_heartbeat("local_runner", "ok", {"strategy_version": version, "mode": "once"})
        return

    hb_sec = int(os.getenv("HEARTBEAT_INTERVAL_SEC", "60"))
    crypto_sec = int(os.getenv("CRYPTO_SCAN_INTERVAL_SEC", "300"))
    idx_sec = int(os.getenv("IDX_INTRADAY_INTERVAL_SEC", "900"))
    monitor_sec = int(os.getenv("MONITOR_INTERVAL_SEC", "30"))

    async def crypto_loop() -> None:
        while True:
            try:
                await run_crypto_cycle(params, cache, repo)
            except Exception as exc:
                logger.error("Crypto cycle failed: %r", exc)
            await asyncio.sleep(crypto_sec)

    async def idx_loop() -> None:
        while True:
            try:
                await run_idx_cycle(params, cache, repo)
            except Exception as exc:
                logger.error("IDX cycle failed: %r", exc)
            await asyncio.sleep(idx_sec)

    async def crypto_candle_eval_loop() -> None:
        while True:
            try:
                await run_candle_eval_cycle(params, repo, market="crypto")
            except Exception as exc:
                logger.error("Crypto candle eval cycle failed: %r", exc)
            # Align ~10s after each 5-minute UTC close (PLAN_V1.1.md M1)
            now_sec = datetime.now(timezone.utc).timestamp()
            sleep_sec = (300 - (int(now_sec) % 300)) + 10
            await asyncio.sleep(sleep_sec)

    async def idx_candle_eval_loop() -> None:
        last_eval_date: str | None = None
        while True:
            try:
                now_wib = datetime.now(WIB)
                today_str = now_wib.strftime("%Y-%m-%d")
                holidays = repo.fetch_idx_holidays()
                is_trading_day = now_wib.weekday() < 5 and today_str not in holidays
                if is_trading_day and now_wib.time() >= IDX_CLOSE_WIB and last_eval_date != today_str:
                    await run_candle_eval_cycle(params, repo, market="idx")
                    last_eval_date = today_str
            except Exception as exc:
                logger.error("IDX candle eval cycle failed: %r", exc)
            await asyncio.sleep(300)

    async def monitor_loop() -> None:
        while True:
            try:
                await run_monitor_cycle(params, repo)
            except Exception as exc:
                logger.error("Monitor cycle failed: %r", exc)
            await asyncio.sleep(monitor_sec)

    async def digest_loop() -> None:
        while True:
            try:
                holidays = repo.fetch_idx_holidays()
                run_idx_next_day_email_digest(repo, holiday_dates=holidays, force=False)
            except Exception as exc:
                logger.error("IDX email digest failed: %r", exc)
            await asyncio.sleep(300)

    async def maintenance_loop() -> None:
        while True:
            try:
                run_daily_maintenance(repo)
                if datetime.now(WIB).weekday() == 6:  # Sunday weekly backup
                    run_weekly_pg_dump()
            except Exception as exc:
                logger.error("Maintenance failed: %r", exc)
            await asyncio.sleep(86400)

    await asyncio.gather(
        heartbeat_loop(repo, version, hb_sec),
        crypto_loop(),
        idx_loop(),
        crypto_candle_eval_loop(),
        idx_candle_eval_loop(),
        monitor_loop(),
        digest_loop(),
        maintenance_loop(),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-Signal Local Runner (Sprint 5)")
    parser.add_argument("--once", action="store_true", help="Run one full scan + monitor cycle and exit")
    parser.add_argument("--send-digest-now", action="store_true", help="Send IDX Next-Day Buy Plan email immediately")
    parser.add_argument("--test-telegram", action="store_true", help="Send a test Telegram message and print settings diagnostics")
    args = parser.parse_args()
    asyncio.run(
        run_engine(
            once=args.once,
            send_digest_now=args.send_digest_now,
            test_telegram=args.test_telegram,
        )
    )


if __name__ == "__main__":
    main()
