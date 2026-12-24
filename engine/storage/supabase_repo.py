from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

from supabase import Client, create_client

from engine.providers.base import AssetCandidate, Candle
from engine.strategies.multi_strategy import SignalDraft

logger = logging.getLogger(__name__)


def score_bucket_for(score: float) -> str:
    if score >= 85:
        return "85+"
    if score >= 75:
        return "75-84"
    return "65-74"


class SupabaseRepo:
    """Service-role Supabase repository used exclusively by Local Runner."""

    def __init__(self) -> None:
        url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        self.client: Client | None = create_client(url, key) if (url and key) else None
        if not self.client:
            logger.warning("SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY missing; running in local-only mode")

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def upsert_heartbeat(self, service_name: str, status: str, meta: dict[str, Any]) -> None:
        if not self.client:
            return
        self.client.table("system_health").upsert(
            {
                "service_name": service_name,
                "status": status,
                "meta": meta,
                "last_heartbeat_at": datetime.now(timezone.utc).isoformat(),
            }
        ).execute()

    def upsert_assets(self, candidates: list[AssetCandidate]) -> int:
        if not self.client or not candidates:
            return 0
        now_iso = datetime.now(timezone.utc).isoformat()
        # I5: Preserve existing non-null sector values when incoming candidate has sector=None
        markets = {c.market for c in candidates}
        existing_sectors: dict[tuple[str, str], str] = {}
        for m in markets:
            try:
                resp = (
                    self.client.table("assets")
                    .select("symbol, sector")
                    .eq("market", m)
                    .not_.is_("sector", "null")
                    .execute()
                )
                for r in resp.data or []:
                    if r.get("sector"):
                        existing_sectors[(m, str(r["symbol"]))] = str(r["sector"])
            except Exception:
                pass

        rows = [
            {
                "market": c.market,
                "instrument_type": c.instrument_type,
                "symbol": c.symbol,
                "base_code": c.base_code,
                "display_name": c.display_name,
                "sector": c.sector if c.sector is not None else existing_sectors.get((c.market, c.symbol)),
                "tick_size": c.tick_size,
                "is_active": True,
                "is_liquid": c.is_liquid,
                "is_syariah": c.is_syariah,
                "is_fca": c.is_fca,
                "avg_daily_value": c.avg_daily_value,
                "last_price": c.last_price,
                "price_change_24h_pct": c.price_change_24h_pct,
                "last_price_at": now_iso,
                "updated_at": now_iso,
            }
            for c in candidates
        ]
        self.client.table("assets").upsert(
            rows, on_conflict="market,instrument_type,symbol"
        ).execute()
        return len(rows)

    def update_asset_sector(self, asset_id: str, sector: str | None) -> None:
        if not self.client or not sector:
            return
        self.client.table("assets").update(
            {"sector": sector, "updated_at": datetime.now(timezone.utc).isoformat()}
        ).eq("id", asset_id).execute()

    def count_recent_signals_by_direction(
        self, market: str, minutes: int = 60, strategy_version: str | None = None
    ) -> dict[str, int]:
        """C5: Counts signal-tier signals emitted in the last `minutes` per direction."""
        if not self.client:
            return {}
        since = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
        resp = (
            self.client.table("signals")
            .select("direction, tier, strategy_type, strategy_version")
            .eq("market", market)
            .gte("created_at", since)
            .execute()
        )
        counts: dict[str, int] = {}
        for r in resp.data or []:
            if r.get("tier", "signal") != "signal":
                continue
            if str(r.get("strategy_type") or "").startswith("trend_"):
                continue  # trend forward test has its own daily cap
            if strategy_version and str(r.get("strategy_version")) != strategy_version:
                continue  # shadow versions are capped separately
            d = str(r.get("direction") or "LONG")
            counts[d] = counts.get(d, 0) + 1
        return counts

    def count_recent_signals_for_strategy(
        self, market: str, strategy_type: str, hours: int = 24
    ) -> dict[str, int]:
        """Trend forward test: signals of one strategy_type in the last `hours`, per direction."""
        if not self.client:
            return {}
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        resp = (
            self.client.table("signals")
            .select("direction, tier")
            .eq("market", market)
            .eq("strategy_type", strategy_type)
            .gte("created_at", since)
            .execute()
        )
        counts: dict[str, int] = {}
        for r in resp.data or []:
            if r.get("tier", "signal") != "signal":
                continue  # illiquid (watchlist) samples do not use the daily cap
            d = str(r.get("direction") or "LONG")
            counts[d] = counts.get(d, 0) + 1
        return counts

    def is_strategy_paused(self, market: str, strategy_type: str, direction: str) -> bool:
        """D2: Checks strategy_controls kill-switch state before publishing a signal."""
        if not self.client:
            return False
        try:
            resp = (
                self.client.table("strategy_controls")
                .select("is_paused")
                .eq("market", market)
                .eq("strategy_type", strategy_type)
                .eq("direction", direction)
                .limit(1)
                .execute()
            )
            return bool(resp.data and resp.data[0].get("is_paused"))
        except Exception:
            return False

    def set_strategy_paused(
        self, market: str, strategy_type: str, direction: str, is_paused: bool, reason: str | None = None
    ) -> None:
        """D2: Updates strategy_controls kill-switch row."""
        if not self.client:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        self.client.table("strategy_controls").upsert(
            {
                "market": market,
                "strategy_type": strategy_type,
                "direction": direction,
                "is_paused": is_paused,
                "paused_reason": reason if is_paused else None,
                "paused_at": now_iso if is_paused else None,
                "updated_at": now_iso,
            },
            on_conflict="market,strategy_type,direction",
        ).execute()

    def fetch_assets_map(self, market: str) -> dict[str, dict[str, Any]]:
        if not self.client:
            return {}
        resp = (
            self.client.table("assets")
            .select("id, symbol, base_code, sector, tick_size, last_price, price_change_24h_pct, is_liquid")
            .eq("market", market)
            .eq("is_active", True)
            .execute()
        )
        return {str(row["symbol"]): row for row in (resp.data or [])}

    def fetch_idx_holidays(self) -> set[str]:
        if not self.client:
            return set()
        resp = (
            self.client.table("market_calendar")
            .select("date")
            .eq("market", "idx")
            .eq("is_trading_day", False)
            .execute()
        )
        return {str(row["date"]) for row in (resp.data or [])}

    def fetch_reference_list(self, list_type: str) -> set[str]:
        if not self.client:
            return set()
        resp = (
            self.client.table("idx_reference_lists")
            .select("base_code")
            .eq("list_type", list_type)
            .execute()
        )
        return {str(row["base_code"]).upper() for row in (resp.data or [])}

    def upload_ohlcv_snapshot(
        self, market: str, symbol: str, timeframe: str, candles: list[Candle]
    ) -> None:
        if not self.client or not candles:
            return
        storage_path = f"{market}/{symbol}/{timeframe}.json"
        payload = json.dumps([c.to_kline_dict() for c in candles]).encode("utf-8")
        self.client.storage.from_("ohlcv").upload(
            path=storage_path,
            file=payload,
            file_options={"content-type": "application/json", "upsert": "true"},
        )

    def upsert_crypto_sentiment(
        self, asset_id: str, payload: dict[str, Any], sentiment_score: float
    ) -> None:
        if not self.client:
            return
        self.client.table("crypto_sentiments").upsert(
            {
                "asset_id": asset_id,
                "fear_greed_index": payload.get("fear_greed_index"),
                "funding_rate": payload.get("funding_rate"),
                "open_interest_usd": payload.get("open_interest_usd"),
                "oi_change_24h_pct": payload.get("oi_change_24h_pct"),
                "long_short_ratio": payload.get("long_short_ratio"),
                "taker_buy_sell_ratio": payload.get("taker_buy_sell_ratio"),
                "sentiment_score": sentiment_score,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).execute()

    def fetch_idx_fundamental_override(self, asset_id: str) -> dict[str, Any] | None:
        if not self.client:
            return None
        resp = (
            self.client.table("idx_fundamental_overrides")
            .select("*")
            .eq("asset_id", asset_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        rows = resp.data or []
        return rows[0] if rows else None

    def upsert_idx_fundamental(
        self,
        asset_id: str,
        metrics: dict[str, Any],
        score: float,
        completeness: float,
        data_source: str = "auto_yfinance",
        fiscal_period: str | None = None,
    ) -> None:
        if not self.client:
            return
        self.client.table("idx_fundamentals").upsert(
            {
                "asset_id": asset_id,
                "per": metrics.get("per"),
                "pbv": metrics.get("pbv"),
                "roe_pct": metrics.get("roe_pct"),
                "der": metrics.get("der"),
                "npm_pct": metrics.get("npm_pct"),
                "eps_growth_yoy_pct": metrics.get("eps_growth_yoy_pct"),
                "revenue_growth_yoy_pct": metrics.get("revenue_growth_yoy_pct"),
                "dividend_yield_pct": metrics.get("dividend_yield_pct"),
                "market_cap_idr": metrics.get("market_cap_idr"),
                "fundamental_score": score,
                "completeness_ratio": completeness,
                "data_source": data_source,
                "fiscal_period": fiscal_period,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).execute()

    def has_active_or_cooldown_signal(
        self,
        asset_id: str,
        strategy_type: str,
        direction: str,
        cooldown_minutes: int,
        candle_ts_ms: int | None = None,
        strategy_version: str | None = None,
        multi_layer: bool = False,
    ) -> bool:
        """PRD v1.1 Sec 5.6 + B7: block new signal if IDEAL/LATE exists, same candle_time exists, or within cooldown.
        With `strategy_version`, only signals of that version count (shadow/profile versions run side by side).
        With `multi_layer=True` (V4L profiles), only identical `candle_time` is blocked so multiple distinct OB layers can stack."""
        if not self.client:
            return False

        def _base():
            q = (
                self.client.table("signals")
                .select("id")
                .eq("asset_id", asset_id)
                .eq("strategy_type", strategy_type)
                .eq("direction", direction)
            )
            return q.eq("strategy_version", strategy_version) if strategy_version else q

        if candle_ts_ms is not None:
            candle_iso = datetime.fromtimestamp(candle_ts_ms / 1000.0, tz=timezone.utc).isoformat()
            if _base().eq("candle_time", candle_iso).limit(1).execute().data:
                return True
        if multi_layer:
            return False
        if _base().in_("validity_status", ["IDEAL", "LATE"]).limit(1).execute().data:
            return True
        since = (datetime.now(timezone.utc) - timedelta(minutes=cooldown_minutes)).isoformat()
        return bool(_base().gte("created_at", since).limit(1).execute().data)

    def insert_signal_with_perf(
        self,
        *,
        asset_id: str,
        draft: SignalDraft,
        data_delay_seconds: int,
        expires_at: datetime,
        max_hold_until: datetime | None,
        is_next_day_plan: bool = False,
    ) -> str | None:
        if not self.client:
            return None
        candle_iso = datetime.fromtimestamp(draft.candle_ts_ms / 1000.0, tz=timezone.utc).isoformat()
        try:
            sig_resp = (
                self.client.table("signals")
                .insert(
                    {
                        "asset_id": asset_id,
                        "market": draft.market,
                        "strategy_type": draft.strategy_type,
                        "direction": draft.direction,
                        "timeframe": draft.timeframe,
                        "strategy_version": draft.strategy_version,
                        "is_delayed_beta": draft.is_delayed_beta,
                        "confidence_score": draft.confidence_score,
                        "tech_score": draft.tech_score,
                        "context_score": draft.context_score,
                        "context_available": draft.context_available,
                        "tier": getattr(draft, "tier", "signal"),
                        "signal_close_price": draft.plan.signal_close_price,
                        "entry_min": draft.plan.entry_min,
                        "entry_max": draft.plan.entry_max,
                        "stop_loss": draft.plan.stop_loss,
                        "tp1": draft.plan.tp1,
                        "tp2": draft.plan.tp2,
                        "tp3": draft.plan.tp3,
                        "initial_rr": draft.plan.initial_rr,
                        "validity_status": "IDEAL",
                        "live_rr": draft.plan.initial_rr,
                        "price_deviation_pct": 0.0,
                        "candle_time": candle_iso,
                        "data_delay_seconds": max(0, data_delay_seconds),
                        "expires_at": expires_at.isoformat(),
                        "rule_breakdown": draft.rule_breakdown,
                        "chart_overlays": draft.chart_overlays,
                        "is_next_day_plan": is_next_day_plan,
                    }
                )
                .execute()
            )
        except Exception as exc:
            msg = str(exc).lower()
            if "23505" in msg or "duplicate key" in msg or "signals_one_per_candle" in msg:
                logger.info(
                    "Duplicate signal skipped by signals_one_per_candle (%s %s %s %s)",
                    asset_id[:8],
                    draft.strategy_type,
                    draft.direction,
                    candle_iso,
                )
                return None
            raise
        if not sig_resp.data:
            return None
        signal_id = str(sig_resp.data[0]["id"])
        self.client.table("signal_performance").insert(
            {
                "signal_id": signal_id,
                "outcome": "PENDING",
                "r_plan": draft.plan.risk_r,
                "lowest_r_reached": 0.0,
                # NULL = no timeout (swing, disable_timeout); column is nullable in the schema
                "max_hold_until": max_hold_until.isoformat() if max_hold_until is not None else None,
            }
        ).execute()
        return signal_id

    def fetch_live_signals(self) -> list[dict[str, Any]]:
        if not self.client:
            return []
        resp = (
            self.client.table("signals")
            .select("*, assets(symbol, base_code, last_price)")
            .in_("validity_status", ["IDEAL", "LATE"])
            .execute()
        )
        return list(resp.data or [])

    def update_signal_validity(
        self, signal_id: str, validity_status: str, live_rr: float, deviation_pct: float
    ) -> None:
        """Writes to `signals` ONLY on status transition to conserve Supabase Realtime quota."""
        if not self.client:
            return
        self.client.table("signals").update(
            {
                "validity_status": validity_status,
                "live_rr": live_rr,
                "price_deviation_pct": deviation_pct,
                "status_changed_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("id", signal_id).execute()

    def fetch_open_signal_performances(self) -> list[dict[str, Any]]:
        if not self.client:
            return []
        resp = (
            self.client.table("signal_performance")
            .select("*, signals(*, assets(symbol, base_code, last_price))")
            .in_("outcome", ["PENDING", "OPEN"])
            .execute()
        )
        return list(resp.data or [])

    def update_signal_performance(self, signal_id: str, payload: dict[str, Any]) -> None:
        if not self.client or not payload:
            return
        self.client.table("signal_performance").update(payload).eq("signal_id", signal_id).execute()

    def fetch_running_active_trades(self) -> list[dict[str, Any]]:
        if not self.client:
            return []
        resp = (
            self.client.table("active_trades")
            .select("*, assets(symbol, base_code, last_price)")
            .in_("status", ["OPEN", "HIT_TP1", "HIT_TP2"])
            .execute()
        )
        return list(resp.data or [])

    def update_active_trade(self, trade_id: str, payload: dict[str, Any]) -> None:
        if not self.client or not payload:
            return
        self.client.table("active_trades").update(payload).eq("id", trade_id).execute()

    def insert_inbox_notification(
        self,
        *,
        user_id: str,
        category: str,
        title: str,
        body: str,
        market: str | None = None,
        signal_id: str | None = None,
        active_trade_id: str | None = None,
    ) -> None:
        if not self.client:
            return
        self.client.table("inbox_notifications").insert(
            {
                "user_id": user_id,
                "category": category,
                "market": market,
                "signal_id": signal_id,
                "active_trade_id": active_trade_id,
                "title": title,
                "body": body,
            }
        ).execute()

    def fetch_all_user_preferences(self) -> list[dict[str, Any]]:
        if not self.client:
            return []
        resp = self.client.table("user_preferences").select("*").execute()
        return list(resp.data or [])

    def fetch_user_alert_rule(
        self, user_id: str, market: str, strategy_type: str
    ) -> dict[str, Any] | None:
        if not self.client:
            return None
        resp = (
            self.client.table("user_alert_rules")
            .select("*")
            .eq("user_id", user_id)
            .eq("market", market)
            .eq("strategy_type", strategy_type)
            .limit(1)
            .execute()
        )
        rows = resp.data or []
        return rows[0] if rows else None

    def count_recent_telegram_signals(self, user_id: str, minutes: int = 60) -> int:
        if not self.client:
            return 0
        since = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
        resp = (
            self.client.table("notification_log")
            .select("id")
            .eq("user_id", user_id)
            .eq("channel", "telegram")
            .eq("category", "NEW_SIGNAL")
            .gte("sent_at", since)
            .execute()
        )
        return len(resp.data or [])

    def has_recent_asset_notification(
        self,
        user_id: str,
        asset_id: str,
        strategy_type: str,
        direction: str,
        cooldown_minutes: int,
    ) -> bool:
        if not self.client:
            return False
        since = (datetime.now(timezone.utc) - timedelta(minutes=cooldown_minutes)).isoformat()
        resp = (
            self.client.table("notification_log")
            .select("id")
            .eq("user_id", user_id)
            .eq("channel", "telegram")
            .eq("asset_id", asset_id)
            .eq("strategy_type", strategy_type)
            .eq("direction", direction)
            .gte("sent_at", since)
            .limit(1)
            .execute()
        )
        return bool(resp.data)

    def log_notification(
        self,
        *,
        user_id: str,
        channel: str,
        category: str,
        signal_id: str | None = None,
        active_trade_id: str | None = None,
        asset_id: str | None = None,
        strategy_type: str | None = None,
        direction: str | None = None,
    ) -> None:
        if not self.client:
            return
        self.client.table("notification_log").insert(
            {
                "user_id": user_id,
                "channel": channel,
                "category": category,
                "signal_id": signal_id,
                "active_trade_id": active_trade_id,
                "asset_id": asset_id,
                "strategy_type": strategy_type,
                "direction": direction,
            }
        ).execute()

    def has_sent_digest_today(self, user_id: str, today_start_iso: str) -> bool:
        if not self.client:
            return False
        resp = (
            self.client.table("notification_log")
            .select("id")
            .eq("user_id", user_id)
            .eq("channel", "email")
            .eq("category", "DAILY_DIGEST")
            .gte("sent_at", today_start_iso)
            .limit(1)
            .execute()
        )
        return bool(resp.data)

    def fetch_idx_next_day_signals(self, syariah_only: bool = False) -> list[dict[str, Any]]:
        """Returns up to Top 50 IDX Swing/Breakout signals (1 stock = 1 row) for Next-Day Buy Plan."""
        if not self.client:
            return []
        resp = (
            self.client.table("signals")
            .select("*, assets(symbol, base_code, display_name, is_syariah, is_fca, is_liquid, last_price)")
            .eq("market", "idx")
            .in_("strategy_type", ["swing", "breakout"])
            .in_("validity_status", ["IDEAL", "LATE"])
            .order("confidence_score", desc=True)
            .limit(200)
            .execute()
        )
        best_by_asset: dict[str, dict[str, Any]] = {}
        for s in resp.data or []:
            asset = s.get("assets") or {}
            if asset.get("is_fca"):
                continue
            if syariah_only and not asset.get("is_syariah"):
                continue
            aid = str(s["asset_id"])
            if aid not in best_by_asset:
                best_by_asset[aid] = s
        return list(best_by_asset.values())[:50]

    def summarize_and_prune_old_data(self) -> dict[str, int]:
        """PRD v1.1 Sec 8.3: roll up resolved signals > 90d into performance_summary, then prune."""
        if not self.client:
            return {"pruned_signals": 0, "pruned_inbox": 0, "pruned_notif_log": 0}

        now = datetime.now(timezone.utc)
        cutoff_90d = (now - timedelta(days=90)).isoformat()
        cutoff_30d = (now - timedelta(days=30)).isoformat()

        # 1. Fetch old signals (> 90d) and roll up resolved performance into performance_summary
        old_sigs = (
            self.client.table("signals")
            .select("id, market, strategy_type, direction, strategy_version, confidence_score, created_at, signal_performance(outcome, realized_r)")
            .lt("created_at", cutoff_90d)
            .limit(500)
            .execute()
        ).data or []

        linked_ids_resp = (
            self.client.table("active_trades")
            .select("signal_id")
            .not_.is_("signal_id", "null")
            .execute()
        ).data or []
        protected_ids = {str(r["signal_id"]) for r in linked_ids_resp}

        buckets: dict[tuple[str, str, str, str, str, str], dict[str, Any]] = {}
        deletable_ids: list[str] = []
        for s in old_sigs:
            sid = str(s["id"])
            if sid in protected_ids:
                continue
            deletable_ids.append(sid)
            created_dt = datetime.fromisoformat(str(s["created_at"]).replace("Z", "+00:00"))
            period_month = created_dt.strftime("%Y-%m-01")
            bkey = (
                str(s["market"]),
                str(s["strategy_type"]),
                str(s["direction"]),
                str(s["strategy_version"]),
                period_month,
                score_bucket_for(float(s["confidence_score"])),
            )
            agg = buckets.setdefault(
                bkey,
                {"n_signals": 0, "n_filled": 0, "n_wins": 0, "n_losses": 0, "sum_r": 0.0, "win_r": 0.0, "loss_r": 0.0},
            )
            agg["n_signals"] += 1
            perf_list = s.get("signal_performance") or []
            perf = perf_list[0] if isinstance(perf_list, list) and perf_list else (perf_list if isinstance(perf_list, dict) else None)
            if perf and perf.get("outcome") not in (None, "PENDING", "OPEN", "NO_FILL") and perf.get("realized_r") is not None:
                r = float(perf["realized_r"])
                agg["n_filled"] += 1
                agg["sum_r"] += r
                if r > 0:
                    agg["n_wins"] += 1
                    agg["win_r"] += r
                else:
                    agg["n_losses"] += 1
                    agg["loss_r"] += abs(r)

        for (mkt, strat, direc, ver, month, sb), agg in buckets.items():
            self.client.table("performance_summary").upsert(
                {
                    "market": mkt,
                    "strategy_type": strat,
                    "direction": direc,
                    "strategy_version": ver,
                    "period_month": month,
                    "score_bucket": sb,
                    "n_signals": agg["n_signals"],
                    "n_filled": agg["n_filled"],
                    "n_wins": agg["n_wins"],
                    "n_losses": agg["n_losses"],
                    "sum_realized_r": round(agg["sum_r"], 4),
                    "gross_win_r": round(agg["win_r"], 4),
                    "gross_loss_r": round(agg["loss_r"], 4),
                    "updated_at": now.isoformat(),
                }
            ).execute()

        if deletable_ids:
            self.client.table("signals").delete().in_("id", deletable_ids).execute()

        # 2. Prune inbox (>30d read, >90d unread) & notification_log (>30d)
        r1 = self.client.table("inbox_notifications").delete().eq("is_read", True).lt("created_at", cutoff_30d).execute()
        r2 = self.client.table("inbox_notifications").delete().eq("is_read", False).lt("created_at", cutoff_90d).execute()
        r3 = self.client.table("notification_log").delete().lt("sent_at", cutoff_30d).execute()

        return {
            "pruned_signals": len(deletable_ids),
            "pruned_inbox": len(r1.data or []) + len(r2.data or []),
            "pruned_notif_log": len(r3.data or []),
        }

    def upsert_research_baseline(
        self,
        *,
        market: str,
        strategy_type: str,
        strategy_version: str,
        n: int,
        tp1_first_rate: float,
        expectancy_r: float,
        profit_factor: float,
    ) -> None:
        if not self.client:
            return
        self.client.table("research_baselines").upsert(
            {
                "market": market,
                "strategy_type": strategy_type,
                "strategy_version": strategy_version,
                "n": n,
                "tp1_first_rate": round(tp1_first_rate, 2),
                "expectancy_r": round(expectancy_r, 4),
                "profit_factor": round(profit_factor, 3),
                "computed_at": datetime.now(timezone.utc).isoformat(),
            },
            on_conflict="market,strategy_type,strategy_version",
        ).execute()

    def upsert_score_calibration(self, rows: list[dict[str, Any]]) -> int:
        """E4: Upsert empirical score_calibration bucket rows."""
        if not self.client or not rows:
            return 0
        payload = [
            {
                "market": str(r["market"]),
                "strategy_type": str(r["strategy_type"]),
                "strategy_version": str(r["strategy_version"]),
                "score_low": float(r["score_low"]),
                "score_high": float(r["score_high"]),
                "n": int(r["n"]),
                "tp1_first_rate": round(float(r["tp1_first_rate"]), 2) if r.get("tp1_first_rate") is not None else None,
                "expectancy_r": round(float(r["expectancy_r"]), 4) if r.get("expectancy_r") is not None else None,
                "computed_at": str(r.get("computed_at") or datetime.now(timezone.utc).isoformat()),
            }
            for r in rows
        ]
        self.client.table("score_calibration").upsert(
            payload,
            on_conflict="market,strategy_type,strategy_version,score_low",
        ).execute()
        return len(payload)

    def upsert_ob_watchlist(self, rows: list[dict[str, Any]]) -> int:
        """Upserts SMC OB Stage 1/2 watchlist rows to public.ob_watchlist (safe if migration not applied)."""
        if not self.client or not rows:
            return 0
        now_iso = datetime.now(timezone.utc).isoformat()
        payload = [
            {
                "zone_key": str(r["zone_key"]),
                "symbol": str(r["symbol"]),
                "tf_pair": str(r["tf_pair"]),
                "direction": str(r["direction"]),
                "htf_ob_high": float(r["htf_ob_high"]),
                "htf_ob_low": float(r["htf_ob_low"]),
                "htf_bos_swing": float(r["htf_bos_swing"]),
                "ema21_flag": str(r["ema21_flag"]),
                "status": str(r["status"]),
                "entry_count": int(r.get("entry_count", 0)),
                "htf_ob_ts_ms": int(r.get("htf_ob_ts_ms", 0)),
                "htf_bos_ts_ms": int(r.get("htf_bos_ts_ms", 0)),
                "refined_ob_high": float(r["refined_ob_high"]) if r.get("refined_ob_high") is not None else None,
                "refined_ob_low": float(r["refined_ob_low"]) if r.get("refined_ob_low") is not None else None,
                "refined_source": r.get("refined_source"),
                "last_price": float(r["last_price"]) if r.get("last_price") is not None else None,
                "created_at": str(r.get("created_at") or now_iso),
                "updated_at": now_iso,
            }
            for r in rows
        ]
        try:
            self.client.table("ob_watchlist").upsert(payload, on_conflict="zone_key").execute()
            return len(payload)
        except Exception as exc:
            logger.debug("ob_watchlist upsert skipped (%r) — run 20261223000001_smc_ob.sql if needed", exc)
            return 0

    def delete_ob_watchlist_keys(self, zone_keys: list[str]) -> int:
        """Deletes pruned SMC OB watchlist rows from public.ob_watchlist."""
        if not self.client or not zone_keys:
            return 0
        try:
            self.client.table("ob_watchlist").delete().in_("zone_key", zone_keys).execute()
            return len(zone_keys)
        except Exception as exc:
            logger.debug("ob_watchlist delete skipped (%r)", exc)
            return 0

    def upsert_smc_watchlist(self, rows: list[dict[str, Any]]) -> int:
        """Upserts 3-profile SMC watchlist rows to public.smc_watchlist (safe if migration not applied)."""
        if not self.client or not rows:
            return 0
        now_iso = datetime.now(timezone.utc).isoformat()
        payload = [
            {
                "zone_key": str(r["zone_key"]),
                "symbol": str(r["symbol"]),
                "tf_pair": str(r["tf_pair"]),
                "engine": str(r.get("engine", "V1_Pivot")),
                "direction": str(r["direction"]),
                "htf_ob_high": float(r["htf_ob_high"]),
                "htf_ob_low": float(r["htf_ob_low"]),
                "htf_bos_swing": float(r["htf_bos_swing"]),
                "entry_count": int(r.get("entry_count", 0)),
                "status": str(r.get("status", "WATCHLIST")),
                "htf_ob_ts_ms": int(r.get("htf_ob_ts_ms", 0)),
                "htf_bos_ts_ms": int(r.get("htf_bos_ts_ms", 0)),
                "refined_ob_high": float(r["refined_ob_high"]) if r.get("refined_ob_high") is not None else None,
                "refined_ob_low": float(r["refined_ob_low"]) if r.get("refined_ob_low") is not None else None,
                "refined_source": r.get("refined_source"),
                "last_price": float(r["last_price"]) if r.get("last_price") is not None else None,
                "created_at": str(r.get("created_at") or now_iso),
                "updated_at": now_iso,
            }
            for r in rows
        ]
        try:
            self.client.table("smc_watchlist").upsert(payload, on_conflict="zone_key").execute()
            return len(payload)
        except Exception as exc:
            logger.warning("smc_watchlist upsert skipped (%r) — run 20261223000002_smc_3profile.sql if needed", exc)
            return 0

    def delete_smc_watchlist_keys(self, zone_keys: list[str]) -> int:
        """Deletes pruned 3-profile SMC watchlist rows from public.smc_watchlist."""
        if not self.client or not zone_keys:
            return 0
        try:
            self.client.table("smc_watchlist").delete().in_("zone_key", zone_keys).execute()
            return len(zone_keys)
        except Exception as exc:
            logger.debug("smc_watchlist delete skipped (%r)", exc)
            return 0

    def upsert_ob_radar_items(self, rows: list[dict[str, Any]]) -> int:
        """Upserts deterministic OB Radar items into public.ob_radar_items."""
        if not self.client or not rows:
            return 0
        try:
            # Batch in chunks of 200 to stay well within PostgREST payload limits
            total = 0
            for i in range(0, len(rows), 200):
                chunk = rows[i : i + 200]
                self.client.table("ob_radar_items").upsert(chunk, on_conflict="radar_key").execute()
                total += len(chunk)
            return total
        except Exception as exc:
            logger.warning(
                "ob_radar_items upsert skipped (%r) — run supabase/migrations/20261224000001_ob_radar.sql",
                exc,
            )
            return 0

    def prune_stale_ob_radar_items(self, active_keys: set[str]) -> int:
        """Removes radar rows that are no longer active in the latest full scan."""
        if not self.client:
            return 0
        try:
            resp = self.client.table("ob_radar_items").select("radar_key").limit(2000).execute()
            existing = [str(r["radar_key"]) for r in (resp.data or []) if r.get("radar_key")]
            stale = [k for k in existing if k not in active_keys]
            if not stale:
                return 0
            for i in range(0, len(stale), 200):
                self.client.table("ob_radar_items").delete().in_("radar_key", stale[i : i + 200]).execute()
            return len(stale)
        except Exception as exc:
            logger.debug("ob_radar_items prune skipped (%r)", exc)
            return 0




