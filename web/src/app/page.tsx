"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Building2, GitCompareArrows, LineChart, Lock, Search, SlidersHorizontal, Star } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { ObRadarBoard } from "@/components/radar/ObRadarBoard";
import { TakeTradeModal } from "@/components/trades/TakeTradeModal";
import { fetchRunningAssetIds } from "@/lib/active-trades";
import { findCalibrationBucket, isWatchZoneLimit, missedRatioFor } from "@/lib/calibration";
import {
  buildIdxChartHref,
  loadIdxHomeFilters,
  parseIdxHomeFromSearch,
  saveIdxHomeFilters,
  saveIdxReturnHref,
  serializeIdxHomeHref,
  type IdxHomeTab,
} from "@/lib/idx-nav-state";
import { getSupabaseBrowserClient, isSupabaseConfigured } from "@/lib/supabase";
import {
  formatSmcTtlCountdown,
  getSourceModeBadge,
  isSmc3ProfileVersion,
  isSmcV4LVersion,
} from "@/lib/smc-profiles";
import type { AssetRow, Market, ObRadarRow, ObWatchlistRow, ScoreCalibrationRow, ScoreMode, SignalRow, StrategyType } from "@/lib/types";
import { computeLiveValidity, formatRelativeAge } from "@/lib/validity";

export default function HomePage() {
  const [market, setMarket] = useState<Market>("crypto");
  const [viewTab, setViewTab] = useState<"radar" | "signals" | "watchlist" | "universe">("radar");
  const [scoreMode, setScoreMode] = useState<ScoreMode>("combined");
  const [modeFilter, setModeFilter] = useState<string>("all");
  const [strategyFilter, setStrategyFilter] = useState<"all" | StrategyType>("all");
  const [directionFilter, setDirectionFilter] = useState<"ALL" | "LONG">("ALL");
  const [syariahOnly, setSyariahOnly] = useState(false);
  const [idxSearch, setIdxSearch] = useState("");
  const [idxHydrated, setIdxHydrated] = useState(false);
  const [validityFilter, setValidityFilter] = useState<"active" | "ideal" | "all">("active");
  const [minScore, setMinScore] = useState(65);
  const [showWatchlistTier, setShowWatchlistTier] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);

  const [signals, setSignals] = useState<SignalRow[]>([]);
  const [assets, setAssets] = useState<AssetRow[]>([]);
  const [watchlistIds, setWatchlistIds] = useState<Set<string>>(new Set());
  const [activeTradeAssetIds, setActiveTradeAssetIds] = useState<Set<string>>(new Set());
  const [calibrationRows, setCalibrationRows] = useState<ScoreCalibrationRow[]>([]);
  const [prepareZones, setPrepareZones] = useState<ObWatchlistRow[]>([]);
  const [obRadarItems, setObRadarItems] = useState<ObRadarRow[]>([]);
  const [obRadarError, setObRadarError] = useState<string | null>(null);
  const [obMonitorFilter, setObMonitorFilter] = useState<"all" | "PREPARE_FOR_ENTRY" | "WATCHLIST">("all");
  const [userId, setUserId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [authRequired, setAuthRequired] = useState(false);
  const [tradeModalSignal, setTradeModalSignal] = useState<SignalRow | null>(null);

  const configured = isSupabaseConfigured();

  // Restore IDX market & filters from URL query (e.g. returning Back from an IDX chart)
  useEffect(() => {
    if (typeof window !== "undefined") {
      const parsed = parseIdxHomeFromSearch(window.location.search);
      if (parsed.market === "idx") {
        setMarket("idx");
        const hasFilterParams =
          window.location.search.includes("tab=") ||
          window.location.search.includes("syariah=") ||
          window.location.search.includes("strategy=") ||
          window.location.search.includes("q=");
        const f = hasFilterParams ? parsed.filters : loadIdxHomeFilters() ?? parsed.filters;
        setViewTab(f.tab);
        setSyariahOnly(f.syariah);
        setStrategyFilter((f.strategy as "all" | StrategyType) || "all");
        setScoreMode(f.scoreMode);
        setValidityFilter(f.validity);
        setMinScore(f.minScore);
        setIdxSearch(f.q);
      }
    }
    setIdxHydrated(true);
  }, []);

  const currentIdxHref = useMemo(() => {
    const idxTab: IdxHomeTab = viewTab === "radar" ? "signals" : viewTab;
    return serializeIdxHomeHref({
      tab: idxTab,
      syariah: syariahOnly,
      strategy: strategyFilter,
      scoreMode,
      validity: validityFilter,
      minScore,
      q: idxSearch,
    });
  }, [viewTab, syariahOnly, strategyFilter, scoreMode, validityFilter, minScore, idxSearch]);

  // Persist active IDX filters to URL & sessionStorage (never touches Crypto URLs)
  useEffect(() => {
    if (!idxHydrated || market !== "idx" || typeof window === "undefined") return;
    const idxTab: IdxHomeTab = viewTab === "radar" ? "signals" : viewTab;
    if (viewTab === "radar") {
      setViewTab("signals");
      return;
    }
    saveIdxHomeFilters({
      tab: idxTab,
      syariah: syariahOnly,
      strategy: strategyFilter,
      scoreMode,
      validity: validityFilter,
      minScore,
      q: idxSearch,
    });
    saveIdxReturnHref(currentIdxHref);
    window.history.replaceState(window.history.state, "", currentIdxHref);
  }, [
    idxHydrated,
    market,
    viewTab,
    syariahOnly,
    strategyFilter,
    scoreMode,
    validityFilter,
    minScore,
    idxSearch,
    currentIdxHref,
  ]);

  const handleMarketChange = (nextMarket: Market) => {
    setMarket(nextMarket);
    if (nextMarket === "idx") {
      const saved = loadIdxHomeFilters();
      setViewTab(saved?.tab ?? "signals");
    } else {
      setViewTab("radar");
      if (typeof window !== "undefined" && window.location.search.includes("market=idx")) {
        window.history.replaceState(window.history.state, "", "/");
      }
    }
  };

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) {
      setLoading(false);
      return;
    }

    let cancelled = false;
    const loadAll = async () => {
      setLoading(true);
      const { data: sessionData } = await supabase.auth.getSession();
      const uid = sessionData.session?.user?.id ?? null;
      if (!uid) {
        if (!cancelled) {
          setAuthRequired(true);
          setLoading(false);
        }
        return;
      }
      setAuthRequired(false);
      setUserId(uid);

      const [sigResp, assetResp, wlResp, runningIds] = await Promise.all([
        supabase
          .from("signals")
          .select("*, assets(id, symbol, base_code, display_name, sector, is_liquid, is_syariah, last_price, price_change_24h_pct)")
          .eq("market", market)
          .is("rule_breakdown->>shadow", null)
          .order("created_at", { ascending: false })
          .limit(300),
        supabase
          .from("assets")
          .select("id, market, symbol, base_code, display_name, sector, tick_size, is_liquid, is_syariah, is_fca, last_price, price_change_24h_pct, avg_daily_value")
          .eq("market", market)
          .eq("is_active", true)
          .order("avg_daily_value", { ascending: false, nullsFirst: false })
          .limit(100),
        supabase.from("user_watchlists").select("asset_id").eq("user_id", uid),
        fetchRunningAssetIds(supabase),
      ]);

      let calData: ScoreCalibrationRow[] = [];
      try {
        const calResp = await supabase
          .from("score_calibration")
          .select("market, strategy_type, strategy_version, score_low, score_high, n, tp1_first_rate, expectancy_r, computed_at")
          .eq("market", market);
        if (!calResp.error && Array.isArray(calResp.data)) {
          calData = calResp.data as ScoreCalibrationRow[];
        }
      } catch {
        calData = [];
      }

      // Radar SMC OB (Allowlist 6 Profil: PIVOT_50_BEP, LUX_100_OFF, LUX_50_BEP, LUX_50_BEP_V4L, LUX_50_RR3_OFF_V4L, LUX_100_RR3_ON_V4L)
      // Strictly reads `smc_watchlist` (D1_H1 & H4_M15 only). `SMCOB 0.1` (`ob_watchlist`) is excluded from Radar only,
      // while its published signals still appear in the main signals board & history below.
      let prepData: ObWatchlistRow[] = [];
      if (market === "crypto") {
        try {
          const smc3Resp = await supabase
            .from("smc_watchlist")
            .select("*")
            .in("status", ["PREPARE_FOR_ENTRY", "WATCHLIST"])
            .in("tf_pair", ["D1_H1", "H4_M15"])
            .order("updated_at", { ascending: false })
            .limit(80);
          if (!smc3Resp.error && Array.isArray(smc3Resp.data)) {
            prepData = smc3Resp.data as ObWatchlistRow[];
          }
        } catch {
          // migration not applied yet
        }
        prepData.sort((a, b) => {
          const rank = (s: string) => (s === "PREPARE_FOR_ENTRY" ? 0 : 1);
          const diff = rank(a.status) - rank(b.status);
          if (diff !== 0) return diff;
          return Date.parse(b.updated_at) - Date.parse(a.updated_at);
        });
      }

      // Deterministic OB Radar & Screener (2H, H4, D1 — No Auto-Trade / No Calls)
      // Split query per TF group (limit 1000 each = up to 3000 zones total) so 1/3 liquid pairs aren't truncated.
      let radarData: ObRadarRow[] = [];
      let radarErr: string | null = null;
      if (market === "crypto") {
        try {
          const tfGroups = ["2H", "H4", "D1"] as const;
          const groupResps = await Promise.all(
            tfGroups.map((group) =>
              supabase
                .from("ob_radar_items")
                .select("*")
                .eq("tf_group", group)
                .order("ob_score", { ascending: false })
                .order("updated_at", { ascending: false })
                .limit(1000)
            )
          );
          const firstErr = groupResps.find((r) => r.error)?.error;
          if (firstErr) {
            radarErr = firstErr.message || "Query ob_radar_items gagal.";
          }
          const merged: ObRadarRow[] = [];
          for (const resp of groupResps) {
            if (!resp.error && Array.isArray(resp.data)) {
              merged.push(...(resp.data as ObRadarRow[]));
            }
          }
          radarData = merged;
        } catch (err) {
          radarErr = err instanceof Error ? err.message : "Gagal memuat data OB Radar.";
        }
      }

      if (!cancelled) {
        setSignals((sigResp.data as SignalRow[]) ?? []);
        setAssets((assetResp.data as AssetRow[]) ?? []);
        setWatchlistIds(new Set((wlResp.data ?? []).map((r: { asset_id: string }) => r.asset_id)));
        setActiveTradeAssetIds(runningIds);
        setCalibrationRows(calData);
        setPrepareZones(prepData);
        setObRadarItems(radarData);
        setObRadarError(radarErr);
        setLoading(false);
      }
    };

    void loadAll();
    const channel = supabase
      .channel(`signals-board-${market}`)
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "signals", filter: `market=eq.${market}` },
        () => void loadAll()
      )
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "ob_radar_items" },
        () => void loadAll()
      )
      .subscribe();

    return () => {
      cancelled = true;
      void supabase.removeChannel(channel);
    };
  }, [market]);

  const toggleWatchlist = async (assetId: string) => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase || !userId) return;
    if (watchlistIds.has(assetId)) {
      await supabase.from("user_watchlists").delete().eq("user_id", userId).eq("asset_id", assetId);
      setWatchlistIds((prev) => {
        const next = new Set(prev);
        next.delete(assetId);
        return next;
      });
    } else {
      await supabase.from("user_watchlists").insert({ user_id: userId, asset_id: assetId });
      setWatchlistIds((prev) => new Set(prev).add(assetId));
    }
  };

  const scoreFor = (s: SignalRow) =>
    scoreMode === "technical"
      ? Number(s.tech_score)
      : scoreMode === "context"
      ? Number(s.context_score)
      : Number(s.confidence_score);

  const legacyActiveVersions = useMemo(() => {
    const set = new Set<string>();
    for (const s of signals) {
      if (s.strategy_version && !isSmc3ProfileVersion(s.strategy_version)) {
        set.add(s.strategy_version);
      }
    }
    return Array.from(set).sort();
  }, [signals]);

  // Allow double signals across all 6 SMC profiles + legacy (and multi-layer stacking for V4L profiles)
  const top50Signals = useMemo(() => {
    const filtered = signals.filter((s) => {
      if (!showWatchlistTier && s.tier === "watchlist") return false;
      if (scoreMode === "context" && s.context_available === false) return false;
      if (modeFilter !== "all") {
        if (modeFilter === "legacy") {
          if (isSmc3ProfileVersion(s.strategy_version)) return false;
        } else if (s.strategy_version !== modeFilter) {
          return false;
        }
      }
      if (strategyFilter !== "all" && s.strategy_type !== strategyFilter) return false;
      if (market === "crypto" && directionFilter === "LONG" && s.direction !== "LONG") return false;
      if (market === "idx" && syariahOnly && !s.assets?.is_syariah) return false;
      if (market === "idx" && idxSearch.trim()) {
        const needle = idxSearch.trim().toUpperCase();
        const hay = `${s.assets?.base_code ?? ""} ${s.assets?.symbol ?? ""} ${s.assets?.display_name ?? ""}`.toUpperCase();
        if (!hay.includes(needle)) return false;
      }
      if (validityFilter === "active" && !["IDEAL", "LATE"].includes(s.validity_status)) return false;
      if (validityFilter === "ideal" && s.validity_status !== "IDEAL") return false;
      if (scoreFor(s) < minScore) return false;
      return true;
    });

    const bestByBucket = new Map<string, SignalRow>();
    for (const s of filtered) {
      const key = isSmcV4LVersion(s.strategy_version)
        ? `${s.asset_id}::${s.strategy_version}::${s.id}`
        : `${s.asset_id}::${isSmc3ProfileVersion(s.strategy_version) ? s.strategy_version : "legacy"}`;
      const existing = bestByBucket.get(key);
      if (!existing || scoreFor(s) > scoreFor(existing)) {
        bestByBucket.set(key, s);
      }
    }
    return Array.from(bestByBucket.values())
      .sort((a, b) => scoreFor(b) - scoreFor(a))
      .slice(0, 50);
  }, [signals, modeFilter, strategyFilter, directionFilter, syariahOnly, idxSearch, validityFilter, minScore, scoreMode, market, showWatchlistTier]);

  const watchlistAssets = useMemo(() => {
    const needle = market === "idx" ? idxSearch.trim().toUpperCase() : "";
    return assets.filter((a) => {
      if (!watchlistIds.has(a.id)) return false;
      if (needle) {
        const hay = `${a.base_code} ${a.symbol} ${a.display_name ?? ""}`.toUpperCase();
        if (!hay.includes(needle)) return false;
      }
      return true;
    });
  }, [assets, watchlistIds, market, idxSearch]);

  const universeAssets = useMemo(() => {
    const needle = market === "idx" ? idxSearch.trim().toUpperCase() : "";
    return assets
      .filter((a) => {
        if (!a.is_liquid) return false;
        if (market === "idx" && syariahOnly && !a.is_syariah) return false;
        if (needle) {
          const hay = `${a.base_code} ${a.symbol} ${a.display_name ?? ""}`.toUpperCase();
          if (!hay.includes(needle)) return false;
        }
        return true;
      })
      .slice(0, 50);
  }, [assets, market, syariahOnly, idxSearch]);

  const activeFilterCount =
    (scoreMode !== "combined" ? 1 : 0) +
    (modeFilter !== "all" ? 1 : 0) +
    (strategyFilter !== "all" ? 1 : 0) +
    (market === "crypto" && directionFilter !== "ALL" ? 1 : 0) +
    (market === "idx" && syariahOnly ? 1 : 0) +
    (market === "idx" && idxSearch.trim() ? 1 : 0) +
    (validityFilter !== "active" ? 1 : 0) +
    (minScore !== 65 ? 1 : 0) +
    (showWatchlistTier ? 1 : 0);

  return (
    <div className="min-h-dvh">
      <TopBar activeMarket={market} onMarketChange={handleMarketChange} />

      <main className="mx-auto max-w-7xl space-y-3 px-3 py-3 md:space-y-5 md:px-4 md:py-5">
        {/* Compact View Tabs & Summary */}
        <section className="rounded-xl border border-slate-800 bg-[#121826] p-2 md:flex md:flex-wrap md:items-center md:justify-between md:gap-3 md:p-4">
          <div
            className={`grid gap-1 text-[11px] font-medium md:flex md:flex-wrap md:items-center md:gap-2 md:text-xs ${
              market === "crypto" ? "grid-cols-2 sm:grid-cols-4" : "grid-cols-3"
            }`}
            role="tablist"
            aria-label="Tampilan Board"
          >
            {market === "crypto" && (
              <button
                type="button"
                role="tab"
                aria-selected={viewTab === "radar"}
                onClick={() => setViewTab("radar")}
                className={`min-h-[44px] rounded-lg px-2 py-1.5 text-center transition md:min-h-0 md:px-3 ${
                  viewTab === "radar"
                    ? "bg-emerald-500/20 text-emerald-300"
                    : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                }`}
              >
                OB Radar <span className="font-mono">({obRadarItems.length})</span>
              </button>
            )}
            <button
              type="button"
              role="tab"
              aria-selected={viewTab === "signals"}
              onClick={() => setViewTab("signals")}
              className={`min-h-[44px] rounded-lg px-2 py-1.5 text-center transition md:min-h-0 md:px-3 ${
                viewTab === "signals"
                  ? market === "idx"
                    ? "bg-sky-500/20 text-sky-200"
                    : "bg-slate-700/80 text-slate-100"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              }`}
            >
              {market === "idx" ? "Analisa Saham IDX" : "Arsip Sinyal"}{" "}
              <span className="font-mono">({top50Signals.length})</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewTab === "watchlist"}
              onClick={() => setViewTab("watchlist")}
              className={`min-h-[44px] rounded-lg px-2 py-1.5 text-center transition md:min-h-0 md:px-3 ${
                viewTab === "watchlist"
                  ? "bg-amber-500/20 text-amber-300"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              }`}
            >
              Watchlist <span className="font-mono">({watchlistAssets.length})</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewTab === "universe"}
              onClick={() => setViewTab("universe")}
              className={`min-h-[44px] rounded-lg px-2 py-1.5 text-center transition md:min-h-0 md:px-3 ${
                viewTab === "universe"
                  ? "bg-sky-500/20 text-sky-300"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              }`}
            >
              Universe <span className="font-mono">({universeAssets.length})</span>
            </button>
          </div>

          <div className="mt-2 flex flex-wrap items-center gap-2 px-1 text-[11px] text-slate-400 md:mt-0 md:px-0 md:text-xs">
            {market === "crypto" ? (
              <span>Kripto • 1 Aset = 1 Baris (Skor ≥ 65 &amp; R:R ≥ 1:1.5)</span>
            ) : (
              <>
                <Link
                  href="/idx/broksum"
                  className="inline-flex items-center gap-1 rounded-lg border border-sky-500/35 bg-sky-500/10 px-2.5 py-1 text-[11px] font-medium text-sky-200 transition hover:bg-sky-500/20"
                >
                  <Building2 className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
                  Broksum IDX
                </Link>
                <Link
                  href="/idx/compare"
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-slate-200 transition hover:border-sky-500/40 hover:text-sky-200"
                >
                  <GitCompareArrows className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
                  Compare Saham
                </Link>
                <span className="hidden lg:inline">Saham BEI • Delay ~15m</span>
              </>
            )}
          </div>
        </section>

        {/* IDX Quick Search Bar for Watchlist & Universe */}
        {market === "idx" && (viewTab === "watchlist" || viewTab === "universe") && (
          <section className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-800 bg-[#121826] p-3 text-xs">
            <div className="relative min-w-[200px] flex-1 md:max-w-xs">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
              <input
                type="text"
                value={idxSearch}
                onChange={(e) => setIdxSearch(e.target.value)}
                placeholder="Cari emiten BEI (BBCA, DSSA, KETR)..."
                className="h-9 w-full rounded-lg border border-slate-700 bg-slate-900 pl-8 pr-2.5 font-mono text-xs text-slate-100 placeholder:font-sans placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>
            {viewTab === "universe" && (
              <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200">
                <input
                  type="checkbox"
                  checked={syariahOnly}
                  onChange={(e) => setSyariahOnly(e.target.checked)}
                  className="h-3.5 w-3.5 accent-sky-400"
                />
                Hanya Syariah (ISSI)
              </label>
            )}
          </section>
        )}

        {/* Compact Collapsible Filter Bar on Mobile, Inline on Desktop */}
        {viewTab === "signals" && (
          <section className="rounded-xl border border-slate-800 bg-[#121826] p-2.5 text-xs md:p-3.5">
            {/* Mobile compact toggle row */}
            <div className="flex items-center justify-between gap-2 md:hidden">
              <button
                type="button"
                onClick={() => setFiltersOpen((prev) => !prev)}
                aria-expanded={filtersOpen}
                className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 text-xs font-medium text-slate-200 active:bg-slate-800"
              >
                <SlidersHorizontal className="h-4 w-4 text-emerald-400" aria-hidden="true" />
                <span>Filter</span>
                {activeFilterCount > 0 && (
                  <span className="rounded-full bg-emerald-500/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-emerald-300">
                    {activeFilterCount}
                  </span>
                )}
              </button>

              <div className="flex min-w-0 items-center gap-1.5 text-[11px] text-slate-400">
                <span className="truncate rounded-md border border-slate-800 bg-slate-900/70 px-2 py-1">
                  Skor ≥ <strong className="font-mono text-slate-200">{minScore}</strong>
                </span>
                <span className="truncate rounded-md border border-slate-800 bg-slate-900/70 px-2 py-1 capitalize">
                  {validityFilter === "active" ? "Aktif" : validityFilter === "ideal" ? "Ideal" : "Semua"}
                </span>
              </div>
            </div>

            <div
              className={`${
                filtersOpen ? "mt-3 grid" : "hidden"
              } grid-cols-1 gap-2.5 sm:grid-cols-2 md:mt-0 md:flex md:flex-wrap md:items-center md:gap-3`}
            >
              {market === "idx" && (
                <div className="relative min-w-[180px]">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                  <input
                    type="text"
                    value={idxSearch}
                    onChange={(e) => setIdxSearch(e.target.value)}
                    placeholder="Cari emiten IDX..."
                    className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 pl-8 pr-2.5 font-mono text-xs text-slate-100 placeholder:font-sans placeholder:text-slate-500 focus:border-sky-500 focus:outline-none md:min-h-0 md:py-1.5"
                  />
                </div>
              )}

              <select
                value={scoreMode}
                onChange={(e) => setScoreMode(e.target.value as ScoreMode)}
                aria-label="Metode Skor"
                className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-200 md:min-h-0 md:w-auto md:px-2.5 md:py-1.5 md:text-xs"
              >
                <option value="combined">Metode: Gabungan</option>
                <option value="technical">Metode: Teknikal</option>
                <option value="context">
                  Metode: {market === "crypto" ? "Sentimen" : "Fundamental"}
                </option>
              </select>

              {market === "crypto" && (
                <select
                  value={modeFilter}
                  onChange={(e) => setModeFilter(e.target.value)}
                  aria-label="Filter Mode / Profil"
                  className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-200 md:min-h-0 md:w-auto md:px-2.5 md:py-1.5 md:text-xs"
                >
                  <option value="all">Mode: All Active Modes</option>
                  <option value="PIVOT_50_BEP">Profil: PIVOT_50_BEP (V1 Pivot • TTL)</option>
                  <option value="LUX_100_OFF">Profil: LUX_100_OFF (V2 LuxAlgo • TTL)</option>
                  <option value="LUX_50_BEP">Profil: LUX_50_BEP (V2 LuxAlgo • TTL)</option>
                  <option value="LUX_50_BEP_V4L">Profil: LUX_50_BEP_V4L (V2 • V4L RR5)</option>
                  <option value="LUX_50_RR3_OFF_V4L">Profil: LUX_50_RR3_OFF_V4L (V2 • V4L RR3)</option>
                  <option value="LUX_100_RR3_ON_V4L">Profil: LUX_100_RR3_ON_V4L (V2 • V4L RR3)</option>
                  <option value="legacy">Strategi Lama (Semua)</option>
                  {legacyActiveVersions.map((v) => (
                    <option key={v} value={v}>
                      Mode Lama: {v}
                    </option>
                  ))}
                </select>
              )}

              <select
                value={strategyFilter}
                onChange={(e) => setStrategyFilter(e.target.value as "all" | StrategyType)}
                aria-label="Tipe Strategi"
                className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-200 md:min-h-0 md:w-auto md:px-2.5 md:py-1.5 md:text-xs"
              >
                <option value="all">Tipe: Semua Strategi</option>
                {market === "crypto" && <option value="scalping">Scalping</option>}
                <option value="intraday">Intraday</option>
                <option value="breakout">Breakout</option>
                <option value="swing">Swing / Hold</option>
                {market === "crypto" && <option value="trend_1d">Trend 1D</option>}
                {market === "crypto" && <option value="trend_4h">Trend 4H</option>}
                {market === "crypto" && <option value="smc_ob">SMC OB</option>}
              </select>

              {market === "crypto" ? (
                <select
                  value={directionFilter}
                  onChange={(e) => setDirectionFilter(e.target.value as "ALL" | "LONG")}
                  aria-label="Arah Sinyal"
                  className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-200 md:min-h-0 md:w-auto md:px-2.5 md:py-1.5 md:text-xs"
                >
                  <option value="ALL">Arah: LONG &amp; SHORT</option>
                  <option value="LONG">Arah: LONG saja</option>
                </select>
              ) : (
                <label className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-200 md:min-h-0 md:px-2.5 md:py-1.5 md:text-xs">
                  <input
                    type="checkbox"
                    checked={syariahOnly}
                    onChange={(e) => setSyariahOnly(e.target.checked)}
                    className="h-4 w-4 accent-sky-400"
                  />
                  Hanya Syariah (ISSI)
                </label>
              )}

              <select
                value={validityFilter}
                onChange={(e) => setValidityFilter(e.target.value as "active" | "ideal" | "all")}
                aria-label="Status Validitas"
                className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-200 md:min-h-0 md:w-auto md:px-2.5 md:py-1.5 md:text-xs"
              >
                <option value="active">Status: IDEAL + LATE</option>
                <option value="ideal">Status: Hanya IDEAL</option>
                <option value="all">Status: Termasuk Riwayat</option>
              </select>

              {market === "crypto" && (
                <label className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-200 md:min-h-0 md:px-2.5 md:py-1.5 md:text-xs">
                  <input
                    type="checkbox"
                    checked={showWatchlistTier}
                    onChange={(e) => setShowWatchlistTier(e.target.checked)}
                    className="h-4 w-4 accent-amber-400"
                  />
                  Tampilkan Likuiditas Rendah
                </label>
              )}

              <label className="flex min-h-[44px] items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-2 text-xs text-slate-300 sm:col-span-2 md:ml-auto md:min-h-0 md:justify-start md:border-0 md:bg-transparent md:p-0">
                <span>
                  Min Skor: <strong className="font-mono text-slate-100">{minScore}/100</strong>
                </span>
                <input
                  type="range"
                  min={65}
                  max={95}
                  step={5}
                  value={minScore}
                  onChange={(e) => setMinScore(Number(e.target.value))}
                  className="h-2 w-32 accent-emerald-500 md:w-24"
                />
              </label>
            </div>
          </section>
        )}

        {/* Primary Deterministic OB Radar & Screener (Crypto ONLY — never rendered on IDX) */}
        {market === "crypto" && viewTab === "radar" && !authRequired && (
          <ObRadarBoard items={obRadarItems} loading={loading} loadError={obRadarError} />
        )}

        {/* Stage 1 (WATCHLIST) & Stage 2 (PREPARE_FOR_ENTRY) SMC OB Monitor */}
        {market === "crypto" && viewTab === "signals" && !loading && !authRequired && prepareZones.length > 0 && (() => {
          const prepareCount = prepareZones.filter((z) => z.status === "PREPARE_FOR_ENTRY").length;
          const watchCount = prepareZones.filter((z) => z.status === "WATCHLIST").length;
          const visibleZones =
            obMonitorFilter === "all"
              ? prepareZones
              : prepareZones.filter((z) => z.status === obMonitorFilter);

          const buildObChartHref = (z: ObWatchlistRow): string => {
            const defaultTf =
              z.status === "PREPARE_FOR_ENTRY"
                ? z.tf_pair === "D1_H1"
                  ? "1h"
                  : z.tf_pair === "H1_M5"
                  ? "5m"
                  : "15m"
                : z.tf_pair === "D1_H1"
                ? "1d"
                : z.tf_pair === "H1_M5"
                ? "1h"
                : "4h";
            const qs = new URLSearchParams({
              market: "crypto",
              tf: defaultTf,
              obLow: String(z.htf_ob_low),
              obHigh: String(z.htf_ob_high),
              obDir: z.direction,
              obStatus: z.status,
              obTf: z.tf_pair,
              obEngine: z.engine ?? "SMC_OB",
            });
            if (z.htf_ob_ts_ms != null && Number(z.htf_ob_ts_ms) > 0) {
              qs.set("obTs", String(z.htf_ob_ts_ms));
            }
            if (z.refined_ob_low != null && z.refined_ob_high != null) {
              qs.set("refLow", String(z.refined_ob_low));
              qs.set("refHigh", String(z.refined_ob_high));
              if (z.refined_source) qs.set("refSrc", z.refined_source);
            }
            return `/chart/${encodeURIComponent(z.symbol)}?${qs.toString()}`;
          };

          return (
            <section className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3 md:p-4">
              <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded bg-amber-500/20 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-amber-300">
                    RADAR SMC OB
                  </span>
                  <h2 className="text-xs font-semibold text-slate-100">
                    Siap-Siap Entry ({prepareCount}) • Dalam Pemantauan ({watchCount})
                  </h2>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  {(
                    [
                      { id: "all", label: `Semua (${prepareZones.length})` },
                      { id: "PREPARE_FOR_ENTRY", label: `Siap-Siap (${prepareCount})` },
                      { id: "WATCHLIST", label: `Pemantauan (${watchCount})` },
                    ] as const
                  ).map((chip) => (
                    <button
                      key={chip.id}
                      type="button"
                      onClick={() => setObMonitorFilter(chip.id)}
                      className={`min-h-[36px] rounded-lg border px-2.5 py-1 text-[11px] font-medium transition md:min-h-0 ${
                        obMonitorFilter === chip.id
                          ? "border-amber-400/60 bg-amber-500/20 text-amber-200"
                          : "border-slate-700 bg-slate-900/80 text-slate-300 hover:bg-slate-800"
                      }`}
                    >
                      {chip.label}
                    </button>
                  ))}
                </div>
              </div>

              {visibleZones.length === 0 ? (
                <div className="rounded-lg border border-slate-800 bg-[#121826] p-3 text-center text-xs text-slate-400">
                  Tidak ada zona pada status ini.
                </div>
              ) : (
                <div className="grid max-h-[360px] grid-cols-1 gap-2 overflow-y-auto pr-0.5 sm:grid-cols-2 lg:grid-cols-3">
                  {visibleZones.map((z) => {
                    const isPrepare = z.status === "PREPARE_FOR_ENTRY";
                    return (
                      <div
                        key={z.zone_key}
                        className={`flex items-center justify-between gap-2 rounded-lg border bg-[#121826] p-2.5 text-xs ${
                          isPrepare ? "border-amber-500/40" : "border-slate-800"
                        }`}
                      >
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-bold text-slate-100">{z.symbol.replace(/USDT$/, "")}</span>
                            <span
                              className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${
                                isPrepare
                                  ? "border-amber-500/50 bg-amber-500/20 text-amber-300"
                                  : "border-sky-500/40 bg-sky-500/15 text-sky-300"
                              }`}
                            >
                              {isPrepare ? "SIAP-SIAP ENTRY" : "DALAM PEMANTAUAN"}
                            </span>
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                z.direction === "BULLISH"
                                  ? "bg-emerald-500/20 text-emerald-300"
                                  : "bg-rose-500/20 text-rose-300"
                              }`}
                            >
                              {z.direction === "BULLISH" ? "BUY OB" : "SELL OB"}
                            </span>
                            <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                              {z.tf_pair.replace("_", "→")}
                            </span>
                            {z.engine && (
                              <span
                                className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                                  z.engine === "V2_LuxAlgo"
                                    ? "border-violet-500/40 bg-violet-500/15 text-violet-300"
                                    : "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                                }`}
                              >
                                {z.engine}
                              </span>
                            )}
                            {z.ema21_flag === "CAUTION" && (
                              <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                                EMA21 CAUTION
                              </span>
                            )}
                          </div>
                          <div className="mt-1 font-mono text-[11px] text-slate-300">
                            HTF OB: <span className="text-sky-300">{z.htf_ob_low} – {z.htf_ob_high}</span>
                          </div>
                          {z.refined_ob_low != null && z.refined_ob_high != null && (
                            <div className="font-mono text-[10px] text-amber-300">
                              {z.refined_source === "HTF_MID_50" ? "50% HTF" : "Refined LTF"}:{" "}
                              {z.refined_ob_low} – {z.refined_ob_high}
                            </div>
                          )}
                        </div>
                        <Link
                          href={buildObChartHref(z)}
                          className="inline-flex min-h-[44px] shrink-0 items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 text-[11px] font-medium text-slate-200 hover:border-amber-500/40 hover:bg-slate-800 md:min-h-0 md:py-1.5"
                        >
                          <LineChart className="h-3.5 w-3.5" aria-hidden="true" /> Chart
                        </Link>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          );
        })()}

        {!configured ? (
          <section className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-4 text-sm text-amber-200 md:p-5">
            Tambahkan <code>NEXT_PUBLIC_SUPABASE_URL</code> dan <code>NEXT_PUBLIC_SUPABASE_ANON_KEY</code> di Vercel.
          </section>
        ) : authRequired ? (
          <section className="rounded-xl border border-slate-800 bg-[#121826] p-6 text-center md:p-8">
            <p className="text-sm text-slate-300">Silakan masuk dengan akun Supabase Anda.</p>
            <Link
              href="/login"
              className="mt-4 inline-flex min-h-[44px] items-center justify-center rounded-lg bg-emerald-500 px-5 py-2.5 text-sm font-semibold text-slate-950 hover:bg-emerald-400 md:text-xs"
            >
              Masuk ke Dashboard
            </Link>
          </section>
        ) : loading ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center text-xs text-slate-400">
            Memuat data pasar...
          </div>
        ) : viewTab === "signals" ? (
          top50Signals.length === 0 ? (
            <div className="rounded-xl border border-slate-800 bg-[#121826] p-6 text-center text-xs text-slate-400 md:p-8">
              <p className="text-sm font-medium text-slate-200">
                Belum ada sinyal aktif yang lolos Strict Threshold (Skor ≥ {minScore}/100 &amp; R:R ≥ 1:1.5).
              </p>
              <p className="mt-1.5 leading-relaxed">
                Sistem tidak memaksakan sinyal lemah. Kamu tetap bisa membuka tab{" "}
                <button
                  type="button"
                  onClick={() => setViewTab("universe")}
                  className="inline-flex min-h-[32px] items-center font-medium text-emerald-400 underline"
                >
                  Universe Likuid
                </button>{" "}
                untuk membuka Live Chart KLineChart aset mana pun.
              </p>
            </div>
          ) : (
            <>
              {/* Mobile Card Stack */}
              <div className="space-y-3 md:hidden">
                {top50Signals.map((s, idx) => {
                  const score = Math.round(scoreFor(s));
                  const curPrice = s.assets?.last_price ?? s.signal_close_price;
                  const live = computeLiveValidity({
                    direction: s.direction,
                    entryMin: Number(s.entry_min),
                    entryMax: Number(s.entry_max),
                    stopLoss: Number(s.stop_loss),
                    tp1: Number(s.tp1),
                    currentPrice: Number(curPrice),
                    expiresAt: s.expires_at,
                    missedRatio: missedRatioFor(s),
                  });
                  const calBucket = findCalibrationBucket(calibrationRows, s);
                  const isLimitWatch = isWatchZoneLimit(s);
                  const sourceBadge = getSourceModeBadge(s.strategy_version, s.strategy_type);
                  const smcMeta = s.rule_breakdown?.smc_profile;
                  const badgeClass =
                    live.status === "IDEAL"
                      ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                      : live.status === "LATE"
                      ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                      : "bg-slate-800 text-slate-400 border-slate-700";

                  return (
                    <article
                      key={s.id}
                      className="space-y-3 rounded-xl border border-slate-800 bg-[#121826] p-3.5"
                    >
                      {/* Top row: Rank, Star, Symbol, Direction, Score */}
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-1.5">
                          <span className="w-5 shrink-0 font-mono text-[11px] text-slate-500">
                            {idx + 1}
                          </span>
                          <button
                            type="button"
                            onClick={() => void toggleWatchlist(s.asset_id)}
                            aria-label={
                              watchlistIds.has(s.asset_id)
                                ? "Hapus dari Watchlist"
                                : "Pin ke Watchlist"
                            }
                            className="-ml-1 inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-slate-500 active:bg-slate-800 hover:text-amber-400"
                          >
                            <Star
                              className={`h-4 w-4 ${
                                watchlistIds.has(s.asset_id) ? "fill-amber-400 text-amber-400" : ""
                              }`}
                              aria-hidden="true"
                            />
                          </button>
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="text-sm font-bold text-slate-100">
                                {s.assets?.base_code ?? s.asset_id.slice(0, 6)}
                              </span>
                              <span
                                className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                  s.direction === "LONG"
                                    ? "bg-emerald-500/20 text-emerald-300"
                                    : "bg-rose-500/20 text-rose-300"
                                }`}
                              >
                                {s.direction}
                              </span>
                              <span
                                className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${sourceBadge.className}`}
                              >
                                {sourceBadge.shortLabel}
                              </span>
                              {activeTradeAssetIds.has(s.asset_id) && (
                                <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                                  Di-Trade
                                </span>
                              )}
                            </div>
                            <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-400">
                              <span className="capitalize">
                                {smcMeta
                                  ? `${smcMeta.engine} • ${smcMeta.tf_pair.replace("_", "→")} Limit`
                                  : `${s.strategy_type} (${s.timeframe})`}
                              </span>
                              {s.is_delayed_beta && (
                                <span className="rounded bg-amber-500/15 px-1 py-0.5 text-[10px] text-amber-300">
                                  Beta
                                </span>
                              )}
                              {s.tier === "watchlist" && (
                                <span className="rounded bg-slate-700/80 px-1 py-0.5 text-[10px] text-amber-300">
                                  Likuiditas Rendah
                                </span>
                              )}
                              {isLimitWatch && !smcMeta && (
                                <span className="rounded border border-indigo-500/30 bg-indigo-500/15 px-1.5 py-0.5 text-[10px] text-indigo-300">
                                  Tunggu di limit order
                                </span>
                              )}
                            </div>
                          </div>
                        </div>

                        <div className="shrink-0 text-right">
                          <div className="font-mono text-sm font-bold text-emerald-300">
                            {score}
                            <span className="text-[10px] font-normal text-slate-500">/100</span>
                          </div>
                          <div className="mt-1 ml-auto h-1.5 w-14 overflow-hidden rounded-full bg-slate-800">
                            <div
                              className="h-full bg-emerald-400"
                              style={{ width: `${Math.min(100, score)}%` }}
                            />
                          </div>
                          {calBucket && calBucket.tp1_first_rate != null && (
                            <div className="mt-1 text-[10px] text-slate-400">
                              Peluang TP1 historis:{" "}
                              <strong className="font-mono text-slate-200">
                                {Number(calBucket.tp1_first_rate).toFixed(1)}%
                              </strong>{" "}
                              (n={calBucket.n})
                            </div>
                          )}
                        </div>
                      </div>

                      {/* Status & Freshness */}
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className={`inline-block rounded border px-2 py-0.5 font-medium ${badgeClass}`}>
                            {live.status}
                            {live.status === "LATE" ? ` • R:R 1:${live.liveRr}` : ""}
                          </span>
                          {live.nearSlWarning && (
                            <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-[10px] text-amber-400">
                              Dekat SL
                            </span>
                          )}
                          {smcMeta && (
                            <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                              {smcMeta.cancel_mode === "conditional"
                                ? "V4L: Cancel TP/OB • Multi-Layer"
                                : `TTL: ${formatSmcTtlCountdown(s.expires_at, smcMeta.ltf_minutes, smcMeta.limit_ttl_bars ?? 15)}`}
                            </span>
                          )}
                        </div>
                        <span className="text-slate-500">
                          {formatRelativeAge(s.created_at)}
                          {s.data_delay_seconds > 60 ? ` • delay ${Math.round(s.data_delay_seconds / 60)}m` : ""}
                        </span>
                      </div>

                      {/* Entry / SL / TP compact grid */}
                      <div className="grid grid-cols-3 gap-1.5 rounded-lg border border-slate-800/80 bg-slate-900/70 p-2 font-mono text-[11px]">
                        <div className="min-w-0">
                          <div className="text-[10px] text-slate-500">{smcMeta ? "Limit Entry" : "Entry"}</div>
                          <div className="truncate text-sky-300">
                            {smcMeta ? s.entry_min : `${s.entry_min}–${s.entry_max}`}
                          </div>
                        </div>
                        <div className="min-w-0">
                          <div className="text-[10px] text-slate-500">SL</div>
                          <div className="truncate text-rose-400">{s.stop_loss}</div>
                        </div>
                        <div className="min-w-0 text-right">
                          <div className="text-[10px] text-slate-500">
                            {smcMeta
                              ? smcMeta.tp_mode === "TP_RR_3"
                                ? "TP (3R)"
                                : "TP (5R)"
                              : `TP1 (1:${s.initial_rr})`}
                          </div>
                          <div className="truncate text-emerald-400">{smcMeta ? s.tp3 : s.tp1}</div>
                        </div>
                        {smcMeta && (
                          <div className="col-span-3 flex items-center justify-between border-t border-slate-800 pt-1.5 text-[10px] text-slate-400">
                            <span>
                              BEP (+1.5R):{" "}
                              <strong className={smcMeta.bep_enabled ? "text-cyan-300" : "text-slate-500"}>
                                {smcMeta.bep_enabled && smcMeta.bep_trigger_price != null
                                  ? `ON @ ${smcMeta.bep_trigger_price}`
                                  : "OFF"}
                              </strong>
                            </span>
                            <span>{smcMeta.sl_mode}</span>
                          </div>
                        )}
                      </div>

                      {/* Actions */}
                      <div className="grid grid-cols-2 gap-2">
                        <Link
                          href={`/signal/${s.id}`}
                          className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 text-xs font-medium text-slate-200 active:bg-slate-800"
                        >
                          <LineChart className="h-4 w-4" aria-hidden="true" /> Chart
                        </Link>
                        {activeTradeAssetIds.has(s.asset_id) ? (
                          <Link
                            href="/trades"
                            className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 text-xs font-semibold text-sky-300 active:bg-sky-500/25"
                          >
                            Sudah Diambil
                          </Link>
                        ) : (
                          <button
                            type="button"
                            onClick={() => setTradeModalSignal(s)}
                            className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-lg bg-emerald-500 px-3 text-xs font-semibold text-slate-950 active:bg-emerald-400"
                          >
                            <Lock className="h-3.5 w-3.5" aria-hidden="true" /> Ambil
                          </button>
                        )}
                      </div>
                    </article>
                  );
                })}
              </div>

              {/* Desktop Table */}
              <div
                tabIndex={0}
                role="region"
                aria-label="Tabel Top 50 Sinyal"
                className="hidden overflow-x-auto rounded-xl border border-slate-800 bg-[#121826] md:block"
              >
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 border-b border-slate-800 bg-[#121826] text-slate-400">
                    <tr>
                      <th className="px-3 py-3">#</th>
                      <th className="px-3 py-3">Aset</th>
                      <th className="px-3 py-3">Strategi</th>
                      <th className="px-3 py-3">Status &amp; Freshness</th>
                      <th className="px-3 py-3">Skor</th>
                      <th className="px-3 py-3">Entry Zone / SL / TP1</th>
                      <th className="px-3 py-3 text-right">Aksi</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {top50Signals.map((s, idx) => {
                      const score = Math.round(scoreFor(s));
                      const curPrice = s.assets?.last_price ?? s.signal_close_price;
                      const live = computeLiveValidity({
                        direction: s.direction,
                        entryMin: Number(s.entry_min),
                        entryMax: Number(s.entry_max),
                        stopLoss: Number(s.stop_loss),
                        tp1: Number(s.tp1),
                        currentPrice: Number(curPrice),
                        expiresAt: s.expires_at,
                        missedRatio: missedRatioFor(s),
                      });
                      const calBucket = findCalibrationBucket(calibrationRows, s);
                      const isLimitWatch = isWatchZoneLimit(s);
                      const sourceBadge = getSourceModeBadge(s.strategy_version, s.strategy_type);
                      const smcMeta = s.rule_breakdown?.smc_profile;
                      const badgeClass =
                        live.status === "IDEAL"
                          ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                          : live.status === "LATE"
                          ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                          : "bg-slate-800 text-slate-400 border-slate-700";

                      return (
                        <tr key={s.id} className="hover:bg-slate-800/40">
                          <td className="px-3 py-3 text-slate-500">{idx + 1}</td>
                          <td className="px-3 py-3">
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() => void toggleWatchlist(s.asset_id)}
                                className="text-slate-500 hover:text-amber-400"
                                title="Pin Watchlist"
                                aria-label={
                                  watchlistIds.has(s.asset_id)
                                    ? "Hapus dari Watchlist"
                                    : "Pin ke Watchlist"
                                }
                              >
                                <Star
                                  className={`h-3.5 w-3.5 ${
                                    watchlistIds.has(s.asset_id) ? "fill-amber-400 text-amber-400" : ""
                                  }`}
                                  aria-hidden="true"
                                />
                              </button>
                              <div>
                                <div className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-100">
                                  <span>{s.assets?.base_code ?? s.asset_id.slice(0, 6)}</span>
                                  <span
                                    className={`rounded px-1.5 py-0.5 text-[10px] ${
                                      s.direction === "LONG"
                                        ? "bg-emerald-500/20 text-emerald-300"
                                        : "bg-rose-500/20 text-rose-300"
                                    }`}
                                  >
                                    {s.direction}
                                  </span>
                                  {activeTradeAssetIds.has(s.asset_id) && (
                                    <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                                      Sedang Di-Trade
                                    </span>
                                  )}
                                </div>
                                <div className="text-[11px] text-slate-500">{s.assets?.symbol}</div>
                              </div>
                            </div>
                          </td>
                          <td className="px-3 py-3">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span
                                className={`inline-block rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${sourceBadge.className}`}
                              >
                                {sourceBadge.label}
                              </span>
                            </div>
                            <div className="mt-0.5 capitalize text-slate-300">
                              {smcMeta
                                ? `${smcMeta.tf_pair.replace("_", "→")} Limit • ${smcMeta.sl_mode}`
                                : `${s.strategy_type} (${s.timeframe})`}
                            </div>
                            {s.is_delayed_beta && (
                              <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                                Delayed / Beta
                              </span>
                            )}
                            {s.tier === "watchlist" && (
                              <span className="mt-0.5 inline-block rounded bg-slate-700/80 px-1.5 py-0.5 text-[10px] text-amber-300">
                                Likuiditas Rendah
                              </span>
                            )}
                            {isLimitWatch && !smcMeta && (
                              <span className="mt-0.5 inline-block rounded border border-indigo-500/30 bg-indigo-500/15 px-1.5 py-0.5 text-[10px] text-indigo-300">
                                Tunggu di limit order
                              </span>
                            )}
                          </td>
                          <td className="px-3 py-3">
                            <span className={`inline-block rounded border px-2 py-0.5 text-[11px] font-medium ${badgeClass}`}>
                              {live.status}
                              {live.status === "LATE" ? ` • R:R 1:${live.liveRr}` : ""}
                            </span>
                            {live.nearSlWarning && (
                              <div className="mt-0.5 text-[10px] text-amber-400">Dekat SL</div>
                            )}
                            {smcMeta && (
                              <div className="mt-0.5 font-mono text-[10px] text-slate-300">
                                {smcMeta.cancel_mode === "conditional"
                                  ? "V4L: Cancel TP/OB • Multi-Layer"
                                  : `TTL: ${formatSmcTtlCountdown(s.expires_at, smcMeta.ltf_minutes, smcMeta.limit_ttl_bars ?? 15)}`}
                              </div>
                            )}
                            <div className="mt-0.5 text-[10px] text-slate-500">
                              {formatRelativeAge(s.created_at)}
                              {s.data_delay_seconds > 60 ? ` • delay ${Math.round(s.data_delay_seconds / 60)}m` : ""}
                            </div>
                          </td>
                          <td className="px-3 py-3">
                            <div className="font-mono font-semibold text-slate-100">Skor {score}/100</div>
                            <div className="mt-1 h-1.5 w-20 overflow-hidden rounded-full bg-slate-800">
                              <div
                                className="h-full bg-emerald-400"
                                style={{ width: `${Math.min(100, score)}%` }}
                              />
                            </div>
                            {calBucket && calBucket.tp1_first_rate != null && (
                              <div className="mt-1 text-[10px] text-slate-400">
                                Peluang TP1 historis:{" "}
                                <strong className="font-mono text-slate-200">
                                  {Number(calBucket.tp1_first_rate).toFixed(1)}%
                                </strong>{" "}
                                (n={calBucket.n})
                              </div>
                            )}
                          </td>
                          <td className="px-3 py-3 font-mono text-[11px]">
                            <div className="text-sky-300">
                              {smcMeta ? `Limit: ${s.entry_min}` : `Entry: ${s.entry_min} – ${s.entry_max}`}
                            </div>
                            <div className="text-rose-400">SL: {s.stop_loss}</div>
                            {smcMeta ? (
                              <>
                                <div className="text-emerald-400">
                                  {smcMeta.tp_mode === "TP_RR_3" ? "TP (3R)" : "TP (5R)"}: {s.tp3}
                                </div>
                                <div className={smcMeta.bep_enabled ? "text-[10px] text-cyan-300" : "text-[10px] text-slate-500"}>
                                  BEP +1.5R:{" "}
                                  {smcMeta.bep_enabled && smcMeta.bep_trigger_price != null
                                    ? smcMeta.bep_trigger_price
                                    : "OFF"}
                                </div>
                              </>
                            ) : (
                              <div className="text-emerald-400">
                                TP1: {s.tp1} (1:{s.initial_rr})
                              </div>
                            )}
                          </td>
                          <td className="px-3 py-3 text-right">
                            <div className="inline-flex items-center gap-1.5">
                              <Link
                                href={`/signal/${s.id}`}
                                className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] text-slate-200 hover:border-slate-500"
                              >
                                <LineChart className="h-3.5 w-3.5" aria-hidden="true" /> Chart
                              </Link>
                              {activeTradeAssetIds.has(s.asset_id) ? (
                                <Link
                                  href="/trades"
                                  className="inline-flex items-center gap-1 rounded-md border border-sky-500/40 bg-sky-500/15 px-2.5 py-1.5 text-[11px] font-medium text-sky-300 hover:bg-sky-500/25"
                                >
                                  Sudah Diambil
                                </Link>
                              ) : (
                                <button
                                  type="button"
                                  onClick={() => setTradeModalSignal(s)}
                                  className="inline-flex items-center gap-1 rounded-md bg-emerald-500 px-2.5 py-1.5 text-[11px] font-semibold text-slate-950 hover:bg-emerald-400"
                                >
                                  <Lock className="h-3 w-3" aria-hidden="true" /> Ambil
                                </button>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )
        ) : (
          <>
            {/* Mobile Compact Card List for Watchlist & Universe */}
            <div className="space-y-2.5 md:hidden">
              {(viewTab === "watchlist" ? watchlistAssets : universeAssets).length === 0 ? (
                <div className="rounded-xl border border-slate-800 bg-[#121826] p-6 text-center text-xs text-slate-400">
                  {viewTab === "watchlist"
                    ? "Belum ada aset di Watchlist."
                    : "Belum ada aset likuid."}
                </div>
              ) : (
                (viewTab === "watchlist" ? watchlistAssets : universeAssets).map((asset, idx) => (
                  <article
                    key={asset.id}
                    className="flex items-center justify-between gap-2 rounded-xl border border-slate-800 bg-[#121826] p-3"
                  >
                    <div className="flex min-w-0 items-center gap-1">
                      <span className="w-5 shrink-0 font-mono text-[11px] text-slate-500">
                        {idx + 1}
                      </span>
                      <button
                        type="button"
                        onClick={() => void toggleWatchlist(asset.id)}
                        aria-label={
                          watchlistIds.has(asset.id)
                            ? "Hapus dari Watchlist"
                            : "Pin ke Watchlist"
                        }
                        className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-slate-500 active:bg-slate-800 hover:text-amber-400"
                      >
                        <Star
                          className={`h-4 w-4 ${
                            watchlistIds.has(asset.id) ? "fill-amber-400 text-amber-400" : ""
                          }`}
                          aria-hidden="true"
                        />
                      </button>
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1 font-semibold text-slate-100">
                          <span className="text-sm">{asset.base_code}</span>
                          {asset.is_syariah && (
                            <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] text-sky-300">
                              ISSI
                            </span>
                          )}
                          {activeTradeAssetIds.has(asset.id) && (
                            <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                              Di-Trade
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2 font-mono text-[11px]">
                          <span className="text-slate-200">
                            {asset.last_price != null ? asset.last_price.toLocaleString("en-US") : "—"}
                          </span>
                          <span
                            className={
                              (asset.price_change_24h_pct ?? 0) >= 0
                                ? "text-emerald-400"
                                : "text-rose-400"
                            }
                          >
                            {asset.price_change_24h_pct != null
                              ? `${asset.price_change_24h_pct >= 0 ? "+" : ""}${asset.price_change_24h_pct.toFixed(2)}%`
                              : "—"}
                          </span>
                        </div>
                      </div>
                    </div>

                    <Link
                      href={
                        asset.market === "idx"
                          ? buildIdxChartHref(asset.symbol, currentIdxHref)
                          : `/chart/${encodeURIComponent(asset.symbol)}?market=${asset.market}`
                      }
                      onClick={() => {
                        if (asset.market === "idx") saveIdxReturnHref(currentIdxHref);
                      }}
                      className="inline-flex min-h-[44px] shrink-0 items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 text-xs font-medium text-slate-200 active:bg-slate-800"
                    >
                      <LineChart className="h-4 w-4" aria-hidden="true" /> Chart
                    </Link>
                  </article>
                ))
              )}
            </div>

            {/* Desktop Table */}
            <div
              tabIndex={0}
              role="region"
              aria-label={viewTab === "watchlist" ? "Tabel Watchlist" : "Tabel Universe Likuid"}
              className="hidden overflow-x-auto rounded-xl border border-slate-800 bg-[#121826] md:block"
            >
              <table className="w-full text-left text-xs">
                <thead className="sticky top-0 border-b border-slate-800 bg-[#121826] text-slate-400">
                  <tr>
                    <th className="px-4 py-3">#</th>
                    <th className="px-4 py-3">Simbol</th>
                    <th className="px-4 py-3 text-right">Harga Terakhir</th>
                    <th className="px-4 py-3 text-right">24h %</th>
                    <th className="px-4 py-3 text-right">
                      {market === "crypto" ? "Vol 24h (USD)" : "Avg Val 20D (IDR)"}
                    </th>
                    <th className="px-4 py-3 text-right">Aksi</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {(viewTab === "watchlist" ? watchlistAssets : universeAssets).map((asset, idx) => (
                    <tr key={asset.id} className="hover:bg-slate-800/40">
                      <td className="px-4 py-3 text-slate-500">{idx + 1}</td>
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => void toggleWatchlist(asset.id)}
                            className="text-slate-500 hover:text-amber-400"
                            aria-label={
                              watchlistIds.has(asset.id)
                                ? "Hapus dari Watchlist"
                                : "Pin ke Watchlist"
                            }
                          >
                            <Star
                              className={`h-3.5 w-3.5 ${
                                watchlistIds.has(asset.id) ? "fill-amber-400 text-amber-400" : ""
                              }`}
                              aria-hidden="true"
                            />
                          </button>
                          <div>
                            <div className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-100">
                              <span>{asset.base_code}</span>
                              {asset.is_syariah && (
                                <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] text-sky-300">
                                  ISSI
                                </span>
                              )}
                              {activeTradeAssetIds.has(asset.id) && (
                                <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                                  Sedang Di-Trade
                                </span>
                              )}
                            </div>
                            <div className="text-[11px] text-slate-500">{asset.symbol}</div>
                          </div>
                        </div>
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-slate-200">
                        {asset.last_price != null ? asset.last_price.toLocaleString("en-US") : "—"}
                      </td>
                      <td
                        className={`px-4 py-3 text-right font-mono ${
                          (asset.price_change_24h_pct ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"
                        }`}
                      >
                        {asset.price_change_24h_pct != null
                          ? `${asset.price_change_24h_pct >= 0 ? "+" : ""}${asset.price_change_24h_pct.toFixed(2)}%`
                          : "—"}
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-slate-300">
                        {asset.avg_daily_value != null
                          ? Math.round(asset.avg_daily_value).toLocaleString("en-US")
                          : "—"}
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <Link
                            href={
                              asset.market === "idx"
                                ? buildIdxChartHref(asset.symbol, currentIdxHref)
                                : `/chart/${encodeURIComponent(asset.symbol)}?market=${asset.market}`
                            }
                            onClick={() => {
                              if (asset.market === "idx") saveIdxReturnHref(currentIdxHref);
                            }}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] text-slate-200 hover:border-emerald-500/50 hover:text-emerald-300"
                          >
                            <LineChart className="h-3.5 w-3.5" aria-hidden="true" /> Buka Chart
                          </Link>
                          {asset.market === "idx" && (
                            <Link
                              href={`/idx/broksum?mode=ticker&ticker=${encodeURIComponent(asset.base_code)}`}
                              className="inline-flex items-center gap-1 rounded-md border border-sky-500/35 bg-sky-500/10 px-2 py-1.5 text-[11px] text-sky-200 hover:bg-sky-500/20"
                            >
                              Broksum
                            </Link>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </main>

      {tradeModalSignal && (
        <TakeTradeModal
          signal={tradeModalSignal}
          livePrice={tradeModalSignal.assets?.last_price}
          onClose={() => setTradeModalSignal(null)}
          onSuccess={() =>
            setActiveTradeAssetIds((prev) => new Set(prev).add(tradeModalSignal.asset_id))
          }
        />
      )}
    </div>
  );
}
