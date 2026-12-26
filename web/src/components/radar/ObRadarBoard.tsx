"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, Filter, LineChart, Pin, Radar, RotateCcw, Search, ShieldAlert } from "lucide-react";
import {
  clearPersistedRadarFilters,
  computeFacetCounts,
  consumeRadarScrollY,
  filterObRadarRows,
  hasActiveRadarFilters,
  loadPersistedRadarFilters,
  partitionPinnedRadarRows,
  savePersistedRadarFilters,
  saveRadarScrollY,
  serializeRadarFiltersToQuery,
  type ChochFilter,
  type ObDirectionFilter,
  type ObRadarFilterState,
  type ObScoreValue,
  type PersistedRadarFilters,
  type TrendDirectionFilter,
} from "@/lib/ob-radar-filters";
import type { ObRadarRow, ObRadarTfGroup } from "@/lib/types";
import { formatRelativeAge } from "@/lib/validity";

const TF_GROUPS: Array<{ id: ObRadarTfGroup; label: string; pair: string }> = [
  { id: "2H", label: "Group 2H", pair: "2H ↔ M15" },
  { id: "H4", label: "Group H4", pair: "H4 ↔ M15" },
  { id: "D1", label: "Group D1", pair: "D1 ↔ H1" },
];

const SOURCE_LABELS: Record<string, { short: string; cls: string }> = {
  OB_BREAKER: {
    short: "OB & Breaker",
    cls: "border-blue-500/40 bg-blue-500/15 text-blue-300",
  },
  OB_DETECTOR: {
    short: "Vol OB Detector",
    cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  },
  SMC_LUXALGO: {
    short: "SMC LuxAlgo",
    cls: "border-violet-500/40 bg-violet-500/15 text-violet-300",
  },
};

function fmtPrice(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(Number(v))) return "—";
  const n = Number(v);
  if (n >= 1000) return n.toLocaleString("en-US", { maximumFractionDigits: 2 });
  if (n >= 1) return n.toLocaleString("en-US", { maximumFractionDigits: 4 });
  return n.toLocaleString("en-US", { maximumFractionDigits: 6 });
}

function RadarCard({ item }: { item: ObRadarRow }) {
  const isBull = item.direction === "BULLISH";
  const stateBadge =
    item.reaction_state === "BOUNCE_WITH_CHOCH"
      ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-200"
      : item.reaction_state === "BOUNCE"
      ? "border-amber-400/60 bg-amber-500/20 text-amber-200"
      : item.reaction_state === "BROKEN"
      ? "border-rose-500/50 bg-rose-500/15 text-rose-300"
      : "border-sky-500/45 bg-sky-500/15 text-sky-200";

  const trendBadge =
    item.trend_label === "UP"
      ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
      : item.trend_label === "DOWN"
      ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
      : "border-slate-600 bg-slate-800 text-slate-300";

  const stochBadge =
    item.stoch_rsi_label === "OVERSOLD"
      ? "text-emerald-300"
      : item.stoch_rsi_label === "OVERBOUGHT"
      ? "text-rose-300"
      : "text-slate-300";

  const chartHref = `/chart/${encodeURIComponent(item.symbol)}?market=crypto&tf=${encodeURIComponent(
    item.htf
  )}&obLow=${item.ob_low}&obHigh=${item.ob_high}&obDir=${item.direction}&obTs=${
    item.origin_ts_ms
  }&obTf=${encodeURIComponent(`${item.tf_group}_${item.ltf.toUpperCase()}`)}`;

  return (
    <article className="flex flex-col justify-between gap-2.5 rounded-xl border border-slate-800/90 bg-[#101726] p-3 text-xs transition hover:border-slate-700">
      {/* Header: Symbol, TF Pair, Score X/3, State */}
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="font-mono text-sm font-bold text-slate-100">{item.symbol}</span>
            <span
              className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                isBull ? "bg-emerald-500/20 text-emerald-300" : "bg-rose-500/20 text-rose-300"
              }`}
            >
              {isBull ? "BULLISH OB" : "BEARISH OB"}
            </span>
            <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
              {item.tf_group} ({item.htf.toUpperCase()} ↔ {item.ltf.toUpperCase()})
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1">
            <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${stateBadge}`}>
              {item.reaction_state}
            </span>
            {item.reaction_state === "BOUNCE_WITH_CHOCH" && (() => {
              const badge =
                item.checklist_json?.choch_badge ??
                (item.checklist_json?.choch_score === 2 ? "2/2" : "1/2");
              const sources = item.checklist_json?.choch_sources ?? [];
              const beltTags: string[] = [];
              if (sources.includes("HTF_SMC")) beltTags.push("HTF");
              if (sources.includes("LTF_ATR")) beltTags.push("LTF");
              const beltHint = beltTags.length > 0 ? ` ${beltTags.join("+")}` : "";
              const cls =
                badge === "2/2"
                  ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-200"
                  : "border-cyan-400/50 bg-cyan-500/15 text-cyan-200";
              return (
                <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-bold ${cls}`}>
                  CHoCH {badge}
                  {beltHint}
                </span>
              );
            })()}
            {item.is_breaker && (
              <span className="rounded border border-orange-500/50 bg-orange-500/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-orange-200">
                BREAKER
              </span>
            )}
            <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${trendBadge}`}>
              Trend: {item.trend_label}
            </span>
          </div>
        </div>

        <div className="flex flex-col items-end gap-1">
          <span
            className={`rounded-lg border px-2 py-0.5 font-mono text-xs font-bold ${
              item.ob_score >= 3
                ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-200"
                : item.ob_score === 2
                ? "border-sky-400/50 bg-sky-500/15 text-sky-200"
                : "border-slate-700 bg-slate-900 text-slate-300"
            }`}
          >
            OB {item.ob_score}/3
          </span>
          <span className="text-[10px] text-slate-500">{formatRelativeAge(item.updated_at)}</span>
        </div>
      </div>

      {/* Active OB Sources */}
      <div className="flex flex-wrap items-center gap-1">
        {(item.sources_hit ?? []).map((src) => {
          const meta = SOURCE_LABELS[src] ?? {
            short: src,
            cls: "border-slate-700 bg-slate-900 text-slate-300",
          };
          return (
            <span key={src} className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${meta.cls}`}>
              ✓ {meta.short}
            </span>
          );
        })}
      </div>

      {/* Checklist Grid */}
      <div className="grid grid-cols-2 gap-1.5 rounded-lg border border-slate-800/80 bg-slate-950/50 p-2 font-mono text-[11px]">
        <div>
          <div className="text-[10px] text-slate-500">Area OB / Harga</div>
          <div className="text-slate-200">
            {fmtPrice(item.ob_low)} – {fmtPrice(item.ob_high)}
          </div>
          <div className="text-[10px] text-sky-300">Last: {fmtPrice(item.last_price)}</div>
        </div>
        <div>
          <div className="text-[10px] text-slate-500">Stoch RSI</div>
          <div className={stochBadge}>
            K {item.stoch_rsi_k?.toFixed(1) ?? "—"} / D {item.stoch_rsi_d?.toFixed(1) ?? "—"}
          </div>
          <div className={`text-[10px] font-semibold ${stochBadge}`}>{item.stoch_rsi_label}</div>
        </div>
        <div>
          <div className="text-[10px] text-slate-500">EMA 21/50/200 &amp; ADX</div>
          <div className="text-slate-200">{item.ema_alignment ?? "—"}</div>
          <div className="text-[10px] text-slate-400">
            ADX {item.adx?.toFixed(1) ?? "—"} (+{item.plus_di?.toFixed(0) ?? "—"} / -{item.minus_di?.toFixed(0) ?? "—"})
          </div>
        </div>
        <div>
          <div className="text-[10px] text-slate-500">Ichimoku / LTF CHoCH</div>
          <div className="truncate text-slate-200" title={item.ichimoku_json?.context ?? ""}>
            {item.ichimoku_json?.price_vs_kumo?.replace("_", " ") ?? "—"}
            {item.ichimoku_json?.kumo_twist && item.ichimoku_json.kumo_twist !== "NONE"
              ? ` • ${item.ichimoku_json.kumo_twist.replace("_", " ")}`
              : ""}
          </div>
          <div className="text-[10px] text-emerald-300">
            {item.choch_level != null
              ? `CHoCH ${fmtPrice(item.choch_level)} (+${item.choch_atr_dist?.toFixed(2) ?? "0"} ATR)`
              : item.bounce_atr_dist != null && item.bounce_atr_dist > 0
              ? `Bounce +${item.bounce_atr_dist.toFixed(2)} ATR`
              : "Menunggu reaksi"}
          </div>
        </div>
      </div>

      {/* Context Hint (Non-Call) + Chart Action */}
      <div className="flex items-center justify-between gap-2 pt-0.5">
        <p className="line-clamp-2 text-[11px] text-slate-400">{item.context_hint}</p>
        <Link
          href={chartHref}
          onClick={() => {
            if (typeof window !== "undefined") saveRadarScrollY(window.scrollY);
          }}
          className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] font-medium text-slate-200 hover:bg-slate-800"
        >
          <LineChart className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
          Chart
        </Link>
      </div>
    </article>
  );
}

export function ObRadarBoard({
  items,
  loading,
  loadError = null,
}: {
  items: ObRadarRow[];
  loading: boolean;
  loadError?: string | null;
}) {
  const [activeGroup, setActiveGroup] = useState<ObRadarTfGroup>("H4");
  const [search, setSearch] = useState("");
  const [dirFilter, setDirFilter] = useState<ObDirectionFilter>("ALL");
  const [trendFilter, setTrendFilter] = useState<TrendDirectionFilter>("ALL");
  const [chochFilter, setChochFilter] = useState<ChochFilter>("ALL");
  const [selectedScores, setSelectedScores] = useState<ObScoreValue[]>([]);
  const [showBroken, setShowBroken] = useState(false);
  const [showGuide, setShowGuide] = useState(false);
  const hydratedRef = useRef(false);

  // Hydrate persisted filters on mount (Primary: URL query; Fallback: sessionStorage `radar_filters_v1`)
  useEffect(() => {
    if (typeof window === "undefined") return;
    const applyFromLocation = () => {
      const restored = loadPersistedRadarFilters(window.location.search);
      setActiveGroup(restored.tfGroup);
      setSelectedScores(restored.selectedScores);
      setDirFilter(restored.obDirection);
      setTrendFilter(restored.trendDirection);
      setChochFilter(restored.chochFilter ?? "ALL");
      setSearch(restored.search);
      setShowBroken(restored.showBroken);
    };
    applyFromLocation();
    hydratedRef.current = true;

    const onPopState = () => applyFromLocation();
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  // Sync filter changes to sessionStorage + URL query string (replaceState so browser Back stays clean)
  useEffect(() => {
    if (!hydratedRef.current || typeof window === "undefined") return;
    const persisted: PersistedRadarFilters = {
      tfGroup: activeGroup,
      selectedScores,
      obDirection: dirFilter,
      trendDirection: trendFilter,
      chochFilter,
      search,
      showBroken,
    };
    savePersistedRadarFilters(persisted);

    const nextQs = serializeRadarFiltersToQuery(persisted);
    const currentUrl = new URL(window.location.href);
    const nextUrl = nextQs ? `${currentUrl.pathname}?${nextQs}${currentUrl.hash}` : `${currentUrl.pathname}${currentUrl.hash}`;
    const currentRelative = `${currentUrl.pathname}${currentUrl.search}${currentUrl.hash}`;
    if (nextUrl !== currentRelative) {
      window.history.replaceState(window.history.state, "", nextUrl);
    }
  }, [activeGroup, selectedScores, dirFilter, trendFilter, chochFilter, search, showBroken]);

  // Restore scroll position after returning from chart view once data finishes loading
  useEffect(() => {
    if (loading || typeof window === "undefined") return;
    const savedY = consumeRadarScrollY();
    if (savedY != null) {
      window.requestAnimationFrame(() => {
        window.scrollTo({ top: savedY, behavior: "auto" });
      });
    }
  }, [loading]);

  const toggleScore = (sc: ObScoreValue) => {
    setSelectedScores((prev) =>
      prev.includes(sc) ? prev.filter((x) => x !== sc) : [...prev, sc].sort((a, b) => a - b)
    );
  };

  // Explicit Reset ONLY (clears filter dimensions + sessionStorage + URL params)
  const clearAllFilters = () => {
    setSearch("");
    setDirFilter("ALL");
    setTrendFilter("ALL");
    setChochFilter("ALL");
    setSelectedScores([]);
    setShowBroken(false);
    clearPersistedRadarFilters();
  };

  const filterState: ObRadarFilterState = useMemo(
    () => ({
      tfGroup: activeGroup,
      selectedScores,
      obDirection: dirFilter,
      trendDirection: trendFilter,
      chochFilter,
      search,
    }),
    [activeGroup, selectedScores, dirFilter, trendFilter, chochFilter, search]
  );

  const filtersActive = hasActiveRadarFilters(filterState) || showBroken;

  const countsByGroup = useMemo(() => {
    const map: Record<ObRadarTfGroup, { choch: number; bounce: number; inRange: number; broken: number }> = {
      "2H": { choch: 0, bounce: 0, inRange: 0, broken: 0 },
      H4: { choch: 0, bounce: 0, inRange: 0, broken: 0 },
      D1: { choch: 0, bounce: 0, inRange: 0, broken: 0 },
    };
    for (const r of items) {
      const bucket = map[r.tf_group];
      if (!bucket) continue;
      if (r.reaction_state === "BOUNCE_WITH_CHOCH") bucket.choch += 1;
      else if (r.reaction_state === "BOUNCE") bucket.bounce += 1;
      else if (r.reaction_state === "IN_RANGE") bucket.inRange += 1;
      else if (r.reaction_state === "BROKEN") bucket.broken += 1;
    }
    return map;
  }, [items]);

  const totalInGroup = useMemo(
    () => items.filter((r) => r.tf_group === activeGroup).length,
    [items, activeGroup]
  );

  const totalActiveInGroup = useMemo(
    () => items.filter((r) => r.tf_group === activeGroup && r.reaction_state !== "BROKEN").length,
    [items, activeGroup]
  );

  const facetCounts = useMemo(
    () => computeFacetCounts(items, filterState, { includeBroken: showBroken }),
    [items, filterState, showBroken]
  );

  // STRICT multi-faceted filtering BEFORE pinning (AND across dimensions, OR within selectedScores)
  const filteredRows = useMemo(
    () => filterObRadarRows(items, filterState),
    [items, filterState]
  );

  const {
    pinnedChoch,
    pinnedBounce,
    inRange: inRangeRows,
    broken: brokenRows,
    totalActive,
  } = useMemo(() => partitionPinnedRadarRows(filteredRows), [filteredRows]);

  const visibleCount = showBroken ? totalActive + brokenRows.length : totalActive;
  const groupBaselineCount = showBroken ? totalInGroup : totalActiveInGroup;

  return (
    <section className="space-y-4 rounded-2xl border border-slate-800 bg-[#0d1320] p-4 md:p-5">
      {/* Header Bar */}
      <div className="flex flex-col gap-2 md:flex-row md:items-start md:justify-between">
        <div className="min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <Radar className="h-5 w-5 shrink-0 text-emerald-400" aria-hidden="true" />
            <h1 className="text-base font-bold tracking-tight text-slate-100 md:text-lg">
              Deterministic OB Radar &amp; Screener
            </h1>
            <span className="whitespace-nowrap rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-0.5 text-[10px] font-semibold text-amber-200">
              No Auto-Trade • No Signal Calls
            </span>
          </div>
          <p className="max-w-4xl line-clamp-2 text-xs leading-relaxed text-slate-400">
            Skoring 3 indikator OB (OB &amp; Breaker, Volume OB Detector, SMC LuxAlgo) + 2-stage bounce (Close Body + ATR) + Checklist EMA 21/50/200, Ichimoku, ADX (+DI/-DI), &amp; Stoch RSI.
          </p>
        </div>

        <button
          type="button"
          onClick={() => setShowGuide((v) => !v)}
          className="inline-flex shrink-0 items-center gap-1.5 self-start whitespace-nowrap rounded-lg border border-slate-700/90 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-slate-800"
        >
          <BookOpen className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
          {showGuide ? "Tutup Panduan" : "Panduan Baca Indikator"}
        </button>
      </div>

      {/* Collapsible Native Indicators Reading Guide */}
      {showGuide && (
        <div className="grid gap-3 rounded-xl border border-slate-800 bg-slate-950/70 p-3.5 text-[11px] text-slate-300 md:grid-cols-3">
          <div className="space-y-1">
            <div className="font-semibold text-sky-300">Ichimoku Cloud (9/26/52)</div>
            <p className="text-slate-400">
              Harga di atas Kumo hijau menandakan struktur naik; di bawah Kumo merah struktur turun; di dalam Kumo = transisi/range. <strong>Kumo Twist</strong> (persilangan Senkou A &amp; B masa depan) memberi sinyal awal perubahan rezim tren.
            </p>
          </div>
          <div className="space-y-1">
            <div className="font-semibold text-emerald-300">ADX (+DI / -DI) &amp; EMA 21/50/200</div>
            <p className="text-slate-400">
              <strong>ADX &lt; 20</strong> menandakan pasar sideways/choppy (rawan whipsaw); <strong>ADX &ge; 25</strong> tren kuat dengan arah dari +DI vs -DI. <strong>EMA 21/50/200</strong> memberi konfirmasi multi-level (Full Alignment vs Caution).
            </p>
          </div>
          <div className="space-y-1">
            <div className="font-semibold text-amber-300">Stoch RSI &amp; 2-Stage Bounce</div>
            <p className="text-slate-400">
              <strong>Stoch RSI</strong> (%K/%D, 14/14/3/3): &le;20 OVERSOLD, &ge;80 OVERBOUGHT. <strong>BOUNCE</strong> = close body keluar OB (&ge;0.25 ATR) menunggu CHoCH LTF; <strong>BOUNCE_WITH_CHOCH</strong> = terkonfirmasi CHoCH close body + filter ATR di LTF pasangan.
            </p>
          </div>
        </div>
      )}

      {/* 3 Independent Timeframe Group Cards: 2H, H4, D1 */}
      <div className="grid grid-cols-1 gap-3.5 md:grid-cols-3" role="tablist" aria-label="Grup Timeframe OB Radar">
        {TF_GROUPS.map((g) => {
          const c = countsByGroup[g.id];
          const active = activeGroup === g.id;
          return (
            <button
              key={g.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setActiveGroup(g.id)}
              className={`flex flex-col gap-3 rounded-xl border p-4 text-left transition ${
                active
                  ? "border-emerald-500/40 bg-emerald-500/[0.08] text-slate-100 ring-1 ring-emerald-500/40"
                  : "border-slate-800/90 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-sm font-bold tracking-tight">{g.label}</span>
                <span className="whitespace-nowrap rounded-md border border-slate-800 bg-slate-950/80 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                  {g.pair}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 font-mono text-[11px] tabular-nums">
                <span className="inline-flex items-center justify-between gap-1.5 rounded-md bg-slate-950/50 px-2 py-1 text-emerald-300">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" aria-hidden="true" />
                    CHoCH
                  </span>
                  <strong className="font-semibold">{c.choch}</strong>
                </span>
                <span className="inline-flex items-center justify-between gap-1.5 rounded-md bg-slate-950/50 px-2 py-1 text-amber-300">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-amber-400" aria-hidden="true" />
                    Bounce
                  </span>
                  <strong className="font-semibold">{c.bounce}</strong>
                </span>
                <span className="inline-flex items-center justify-between gap-1.5 rounded-md bg-slate-950/50 px-2 py-1 text-sky-300">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-sky-400" aria-hidden="true" />
                    In-Range
                  </span>
                  <strong className="font-semibold">{c.inRange}</strong>
                </span>
                <span className="inline-flex items-center justify-between gap-1.5 rounded-md bg-slate-950/50 px-2 py-1 text-rose-400">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-rose-400" aria-hidden="true" />
                    Broken
                  </span>
                  <strong className="font-semibold">{c.broken}</strong>
                </span>
              </div>
            </button>
          );
        })}
      </div>

      {/* Anti-Overflow 2-Row Filter Panel */}
      <div className="space-y-3 rounded-xl border border-slate-800/90 bg-slate-950/60 p-3.5">
        {/* Row 1: Filter Summary (Left) + Reset & BROKEN Toggle (Right) */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/70 pb-2.5">
          <div className="flex flex-wrap items-center gap-2 text-xs font-semibold text-slate-200">
            <span className="inline-flex items-center gap-1.5">
              <Filter className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
              <span>Filter Ketat ({activeGroup})</span>
            </span>
            <span className="font-mono text-[11px] font-normal tabular-nums text-slate-400">
              • <strong className="text-slate-200">{visibleCount}</strong> {showBroken ? "total" : "aktif"} cocok dari{" "}
              {groupBaselineCount} zona
              {!showBroken && brokenRows.length > 0 ? ` (+${brokenRows.length} broken)` : ""}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {filtersActive && (
              <button
                type="button"
                onClick={clearAllFilters}
                className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-[11px] font-semibold text-amber-200 transition hover:bg-amber-500/25"
              >
                <RotateCcw className="h-3 w-3" aria-hidden="true" />
                Reset
              </button>
            )}
            <button
              type="button"
              onClick={() => setShowBroken((v) => !v)}
              className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border px-2.5 py-1 font-mono text-[11px] font-medium tabular-nums transition ${
                showBroken
                  ? "border-rose-500/50 bg-rose-500/15 text-rose-200"
                  : "border-slate-800 bg-slate-900 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              }`}
            >
              <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
              BROKEN / Breaker ({brokenRows.length})
            </button>
          </div>
        </div>

        {/* Row 2: Search + 3 Segmented Controls with flex-wrap & whitespace-nowrap (Zero Clipping) */}
        <div className="flex flex-wrap items-end gap-3">
          {/* Search */}
          <div className="min-w-[220px] flex-1 space-y-1">
            <label htmlFor="ob-radar-search" className="block text-[10px] font-medium uppercase tracking-wide text-slate-500">
              Cari Koin
            </label>
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
              <input
                id="ob-radar-search"
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Cari koin (misal BTC, ETH)..."
                className="h-[34px] w-full rounded-lg border border-slate-800 bg-slate-900 pl-8 pr-3 text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
              />
            </div>
          </div>

          {/* 1. OB Hit Ratio Filter (Multi-Select Exact Match: 1/3, 2/3, 3/3) */}
          <div className="max-w-full space-y-1">
            <div className="flex items-center justify-between gap-2 text-[10px] font-medium uppercase tracking-wide text-slate-500">
              <span>OB Hit Ratio (Multi)</span>
              {selectedScores.length > 0 && (
                <button
                  type="button"
                  onClick={() => setSelectedScores([])}
                  className="text-sky-400 hover:underline"
                >
                  All
                </button>
              )}
            </div>
            <div
              className="inline-flex max-w-full flex-wrap items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5 text-[11px] tabular-nums"
              role="group"
              aria-label="OB Hit Ratio Filter"
            >
              <button
                type="button"
                aria-pressed={selectedScores.length === 0}
                onClick={() => setSelectedScores([])}
                className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 font-medium transition ${
                  selectedScores.length === 0
                    ? "bg-slate-700 text-slate-100"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                All
              </button>
              {([1, 2, 3] as ObScoreValue[]).map((sc) => {
                const active = selectedScores.includes(sc);
                return (
                  <button
                    key={sc}
                    type="button"
                    aria-pressed={active}
                    onClick={() => toggleScore(sc)}
                    className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 font-mono font-medium transition ${
                      active
                        ? "bg-emerald-500/25 text-emerald-200 ring-1 ring-emerald-500/50"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {sc}/3 <span className="text-[10px] opacity-80">({facetCounts.score[sc]})</span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* 2. Order Block Direction Filter */}
          <div className="max-w-full space-y-1">
            <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
              Arah Order Block
            </div>
            <div
              className="inline-flex max-w-full flex-wrap items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5 text-[11px] tabular-nums"
              role="group"
              aria-label="Order Block Direction Filter"
            >
              {(
                [
                  { id: "ALL", label: "All", count: facetCounts.obDirection.ALL },
                  { id: "BULLISH", label: "Bullish", count: facetCounts.obDirection.BULLISH },
                  { id: "BEARISH", label: "Bearish", count: facetCounts.obDirection.BEARISH },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  aria-pressed={dirFilter === opt.id}
                  onClick={() => setDirFilter(opt.id)}
                  className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 font-medium transition ${
                    dirFilter === opt.id
                      ? opt.id === "BULLISH"
                        ? "bg-emerald-500/20 text-emerald-200"
                        : opt.id === "BEARISH"
                        ? "bg-rose-500/20 text-rose-200"
                        : "bg-slate-700 text-slate-100"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {opt.label} <span className="font-mono text-[10px] opacity-80">({opt.count})</span>
                </button>
              ))}
            </div>
          </div>

          {/* 3. Trend Direction Filter (STRICT EXCLUSION of Sideways) */}
          <div className="max-w-full space-y-1">
            <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-medium uppercase tracking-wide text-slate-500">
              <span>Arah Tren</span>
              <span
                className={`font-mono font-normal normal-case tabular-nums ${
                  trendFilter !== "ALL" ? "text-amber-300/90" : "text-slate-400"
                }`}
              >
                {trendFilter !== "ALL"
                  ? `Sideways (${facetCounts.trendDirection.SIDEWAYS}) disembunyikan`
                  : `Sideways: ${facetCounts.trendDirection.SIDEWAYS}`}
              </span>
            </div>
            <div
              className="inline-flex max-w-full flex-wrap items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5 text-[11px] tabular-nums"
              role="group"
              aria-label="Trend Direction Filter"
            >
              {(
                [
                  { id: "ALL", label: "All", count: facetCounts.trendDirection.ALL },
                  { id: "UP", label: "Uptrend", count: facetCounts.trendDirection.UP },
                  { id: "DOWN", label: "Downtrend", count: facetCounts.trendDirection.DOWN },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  aria-pressed={trendFilter === opt.id}
                  onClick={() => setTrendFilter(opt.id)}
                  className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 font-medium transition ${
                    trendFilter === opt.id
                      ? opt.id === "UP"
                        ? "bg-emerald-500/20 text-emerald-200"
                        : opt.id === "DOWN"
                        ? "bg-rose-500/20 text-rose-200"
                        : "bg-slate-700 text-slate-100"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {opt.label} <span className="font-mono text-[10px] opacity-80">({opt.count})</span>
                </button>
              ))}
            </div>
          </div>

          {/* 4. Change of Character (CHoCH) Checklist Filter */}
          <div className="max-w-full space-y-1">
            <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
              CHoCH
            </div>
            <div
              className="inline-flex max-w-full flex-wrap items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5 text-[11px] tabular-nums"
              role="group"
              aria-label="CHoCH Filter"
            >
              {(
                [
                  { id: "ALL", label: "Semua", count: facetCounts.choch.ALL },
                  { id: "WAIT", label: "Menunggu (0/2)", count: facetCounts.choch.WAIT },
                  { id: "1/2", label: "CHoCH 1/2", count: facetCounts.choch["1/2"] },
                  { id: "2/2", label: "CHoCH 2/2", count: facetCounts.choch["2/2"] },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  aria-pressed={chochFilter === opt.id}
                  onClick={() => setChochFilter(opt.id)}
                  className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 font-medium transition ${
                    chochFilter === opt.id
                      ? opt.id === "2/2"
                        ? "bg-emerald-500/20 text-emerald-200 ring-1 ring-emerald-500/40"
                        : opt.id === "1/2"
                        ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                        : opt.id === "WAIT"
                        ? "bg-amber-500/20 text-amber-200"
                        : "bg-slate-700 text-slate-100"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {opt.label} <span className="font-mono text-[10px] opacity-80">({opt.count})</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>

      {loading ? (
        <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-6 text-center text-xs text-slate-400">
          Memuat data OB Radar ({activeGroup})...
        </div>
      ) : loadError ? (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-6 text-center text-xs text-rose-200">
          <div className="font-semibold">Gagal memuat data OB Radar</div>
          <p className="mt-1 text-[11px] text-rose-300/80">{loadError}</p>
        </div>
      ) : totalActive === 0 && (!showBroken || brokenRows.length === 0) ? (
        <div className="rounded-xl border border-dashed border-slate-700 bg-slate-950/50 p-6 text-center text-xs text-slate-300">
          {filtersActive ? (
            <>
              <div className="font-semibold">0 koin cocok dengan kombinasi filter aktif di grup {activeGroup}</div>
              <p className="mt-1 text-[11px] text-slate-400">
                OB Ratio: {selectedScores.length > 0 ? selectedScores.map((s) => `${s}/3`).join(", ") : "All"} •
                Arah OB: {dirFilter} • Tren: {trendFilter === "UP" ? "Uptrend (Sideways & Downtrend disembunyikan)" : trendFilter === "DOWN" ? "Downtrend (Sideways & Uptrend disembunyikan)" : "All"} •
                CHoCH: {chochFilter === "WAIT" ? "Menunggu (0/2)" : chochFilter === "ALL" ? "Semua" : chochFilter}
              </p>
              <button
                type="button"
                onClick={clearAllFilters}
                className="mt-3 inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-1.5 text-[11px] font-semibold text-amber-200 hover:bg-amber-500/25"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                Clear Filters
              </button>
            </>
          ) : (
            <div className="text-slate-400">
              Belum ada zona OB aktif di grup {activeGroup}. Engine akan mengisi otomatis setelah siklus scan selesai.
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          {/* Pinned #1: BOUNCE_WITH_CHOCH */}
          <div>
            <div className="mt-5 mb-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800/80 bg-slate-900/60 px-3 py-2 text-xs font-semibold text-emerald-300">
              <span className="inline-flex items-center gap-2 tabular-nums">
                <Pin className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>Pinned #1 — BOUNCE_WITH_CHOCH ({pinnedChoch.length})</span>
              </span>
              <span className="font-mono text-[10px] font-normal text-slate-400">Urut 3/3 → 1/3</span>
            </div>
            {pinnedChoch.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-800 p-3 text-[11px] text-slate-500">
                Belum ada koin dengan konfirmasi BOUNCE_WITH_CHOCH di grup {activeGroup}.
              </div>
            ) : (
              <div className="grid gap-2.5 md:grid-cols-2 xl:grid-cols-3">
                {pinnedChoch.map((item) => (
                  <RadarCard key={item.radar_key} item={item} />
                ))}
              </div>
            )}
          </div>

          {/* Pinned #2: BOUNCE (Menunggu CHoCH) */}
          <div>
            <div className="mt-5 mb-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800/80 bg-slate-900/60 px-3 py-2 text-xs font-semibold text-amber-300">
              <span className="inline-flex items-center gap-2 tabular-nums">
                <Pin className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>Pinned #2 — BOUNCE / Menunggu CHoCH ({pinnedBounce.length})</span>
              </span>
              <span className="font-mono text-[10px] font-normal text-slate-400">Urut 3/3 → 1/3</span>
            </div>
            {pinnedBounce.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-800 p-3 text-[11px] text-slate-500">
                Belum ada koin dalam tahap pantulan awal (BOUNCE) di grup {activeGroup}.
              </div>
            ) : (
              <div className="grid gap-2.5 md:grid-cols-2 xl:grid-cols-3">
                {pinnedBounce.map((item) => (
                  <RadarCard key={item.radar_key} item={item} />
                ))}
              </div>
            )}
          </div>

          {/* Main List: IN_RANGE */}
          <div>
            <div className="mt-5 mb-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800/80 bg-slate-900/60 px-3 py-2 text-xs font-semibold text-sky-300">
              <span className="tabular-nums">Main List — IN_RANGE ({inRangeRows.length})</span>
              <span className="font-mono text-[10px] font-normal text-slate-400">Urut 3/3 → 2/3 → 1/3</span>
            </div>
            {inRangeRows.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-800 p-3 text-[11px] text-slate-500">
                Belum ada koin yang sedang berada di dalam area OB di grup {activeGroup}.
              </div>
            ) : (
              <div className="grid gap-2.5 md:grid-cols-2 xl:grid-cols-3">
                {inRangeRows.map((item) => (
                  <RadarCard key={item.radar_key} item={item} />
                ))}
              </div>
            )}
          </div>

          {/* Separate Section: BROKEN / Invalidasi (with Breaker flag) */}
          {showBroken && (
            <div className="space-y-2 border-t border-slate-800 pt-4">
              <div className="flex items-center gap-2 text-xs font-semibold text-rose-300">
                <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Terpisah — BROKEN / Invalidasi OB ({brokenRows.length})</span>
              </div>
              {brokenRows.length === 0 ? (
                <div className="rounded-xl border border-dashed border-slate-800 p-3 text-[11px] text-slate-500">
                  Tidak ada zona OB tertembus/breaker di grup {activeGroup}.
                </div>
              ) : (
                <div className="grid gap-2.5 md:grid-cols-2 xl:grid-cols-3">
                  {brokenRows.map((item) => (
                    <RadarCard key={item.radar_key} item={item} />
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
