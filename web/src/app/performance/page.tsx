"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  LineChart,
  SlidersHorizontal,
  X,
  XCircle,
} from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { ProfilePreviewBar } from "@/components/chart/ProfilePreviewBar";
import { TradingChart, type TradeMarker } from "@/components/chart/TradingChart";
import { extractSignalObZones } from "@/lib/ob-extract";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import {
  getSourceModeBadge,
  isSmc3ProfileVersion,
  SMC_3PROFILE_IDS,
  SMC_PROFILE_DESCRIPTORS,
} from "@/lib/smc-profiles";
import type { ChartZoneOverlay, Market, SmcProfileMeta } from "@/lib/types";

interface PerfJoinRow {
  signal_id: string;
  outcome: string;
  fill_price: number | null;
  filled_at: string | null;
  tp1_hit_at: string | null;
  tp2_hit_at: string | null;
  tp3_hit_at: string | null;
  exit_at: string | null;
  highest_r_reached: number | null;
  lowest_r_reached?: number | null;
  r_plan?: number | null;
  gross_r: number | null;
  fees_r: number | null;
  realized_r: number | null;
  resolved_at: string | null;
  updated_at: string | null;
  trail_stop?: number | null;
  exit_price?: number | null;
  signals: {
    id: string;
    asset_id?: string;
    market: Market;
    strategy_type: string;
    direction: "LONG" | "SHORT";
    timeframe: string;
    confidence_score: number;
    tech_score: number;
    context_score: number;
    strategy_version: string;
    tier?: "signal" | "watchlist";
    entry_min: number;
    entry_max: number;
    stop_loss: number;
    tp1: number;
    tp2: number;
    tp3: number;
    initial_rr: number;
    created_at: string;
    candle_time?: string;
    rule_breakdown: {
      checks?: Array<{ group: string; label: string; passed: boolean }>;
      smc_profile?: SmcProfileMeta;
      smc_ob?: {
        tf_pair?: string;
        htf_ob_low?: number;
        htf_ob_high?: number;
        htf_ob_ts_ms?: number;
        refined_low?: number;
        refined_high?: number;
        refined_source?: string;
      };
    } | null;
    chart_overlays: {
      support_zones?: ChartZoneOverlay[];
      resistance_zones?: ChartZoneOverlay[];
      signal_candle_ts?: number;
    } | null;
    assets: {
      symbol: string;
      base_code: string;
      display_name: string;
      last_price: number | null;
    } | null;
  } | null;
}

interface BaselineRow {
  market: string;
  strategy_type: string;
  strategy_version: string;
  n: number;
  tp1_first_rate: number | null;
  expectancy_r: number | null;
}

const RESOLVED_OUTCOMES = new Set(["SL", "BEP", "TP1_BE", "TP2_BE", "TP3", "TIMEOUT", "TRAIL"]);
const PAGE_SIZE = 25;
const FETCH_CHUNK = 500;

type StatusCategory = "SELESAI" | "TERKUNCI" | "BERJALAN" | "PENDING" | "NO_FILL";

function classifyStatus(row: PerfJoinRow): StatusCategory {
  if (RESOLVED_OUTCOMES.has(row.outcome)) return "SELESAI";
  if (row.outcome === "OPEN") {
    return row.tp1_hit_at ? "TERKUNCI" : "BERJALAN";
  }
  if (row.outcome === "NO_FILL") return "NO_FILL";
  return "PENDING";
}

function isTp1First(row: PerfJoinRow): boolean {
  return (
    row.outcome === "BEP" ||
    row.outcome === "TP1_BE" ||
    row.outcome === "TP2_BE" ||
    row.outcome === "TP3" ||
    Boolean(row.tp1_hit_at)
  );
}

function isTp1Denominator(row: PerfJoinRow): boolean {
  return (
    isTp1First(row) ||
    row.outcome === "SL" ||
    row.outcome === "TIMEOUT" ||
    row.outcome === "TRAIL"
  );
}

function formatWibDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("id-ID", {
    timeZone: "Asia/Jakarta",
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function outcomeBadgeClass(outcome: string, statusCat: StatusCategory): string {
  if (statusCat === "TERKUNCI") {
    return "border-sky-500/40 bg-sky-500/15 text-sky-300";
  }
  if (outcome === "TP3") return "border-emerald-500/40 bg-emerald-500/20 text-emerald-300";
  if (outcome === "BEP") return "border-cyan-500/40 bg-cyan-500/15 text-cyan-300";
  if (outcome === "TP1_BE" || outcome === "TP2_BE") {
    return "border-amber-500/40 bg-amber-500/15 text-amber-300";
  }
  if (outcome === "SL") return "border-rose-500/40 bg-rose-500/15 text-rose-300";
  if (outcome === "TRAIL") return "border-violet-500/40 bg-violet-500/15 text-violet-300";
  return "border-slate-700 bg-slate-800 text-slate-300";
}

function parseMs(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isFinite(t) ? t : null;
}

/** Entry, TP1/TP2 and exit arrows for the evaluation chart (times are forward-test candle close times). */
function buildTradeMarkers(row: PerfJoinRow): TradeMarker[] {
  const sig = row.signals;
  if (!sig) return [];
  const dir = sig.direction;
  const fillMs = parseMs(row.filled_at);
  if (fillMs === null || row.fill_price === null) return [];
  const fill = Number(row.fill_price);
  const markers: TradeMarker[] = [
    { timeMs: fillMs, price: fill, kind: "entry", label: dir === "LONG" ? "▲ ENTRY" : "▼ ENTRY", direction: dir, tone: "entry" },
  ];
  const tp1Ms = parseMs(row.tp1_hit_at);
  if (tp1Ms !== null) {
    markers.push({
      timeMs: tp1Ms,
      price: Number(sig.tp1),
      kind: "tp",
      label: isSmc3ProfileVersion(sig.strategy_version) ? "BEP +1.5R" : "TP1",
      direction: dir,
      tone: "win",
    });
  }
  const tp2Ms = parseMs(row.tp2_hit_at);
  if (tp2Ms !== null) markers.push({ timeMs: tp2Ms, price: Number(sig.tp2), kind: "tp", label: "TP2", direction: dir, tone: "win" });

  if (RESOLVED_OUTCOMES.has(row.outcome)) {
    const exitMs = parseMs(row.exit_at ?? row.resolved_at ?? row.tp3_hit_at);
    if (exitMs !== null) {
      let price: number | null = null;
      let label = "EXIT";
      let tone: TradeMarker["tone"] = "neutral";
      if (row.outcome === "SL") {
        price = row.exit_price != null ? Number(row.exit_price) : Number(sig.stop_loss);
        label = "EXIT SL";
        tone = "loss";
      } else if (row.outcome === "BEP") {
        price = row.exit_price != null ? Number(row.exit_price) : row.trail_stop != null ? Number(row.trail_stop) : fill;
        label = "EXIT BEP";
        tone = "neutral";
      } else if (row.outcome === "TRAIL") {
        price = row.exit_price != null ? Number(row.exit_price) : null;
        label = "EXIT TRAIL";
        tone = (row.realized_r ?? 0) >= 0 ? "win" : "loss";
      } else if (row.outcome === "TP3") {
        price = Number(sig.tp3);
        label = isSmc3ProfileVersion(sig.strategy_version) ? "EXIT TP 5R" : "EXIT TP3";
        tone = "win";
      } else if (row.outcome === "TP1_BE" || row.outcome === "TP2_BE") {
        price = fill;
        label = "EXIT BEP";
        tone = "neutral";
      } else if (row.outcome === "TIMEOUT") {
        price = null; // closed at that candle's close
        label = "EXIT TIMEOUT";
        tone = (row.realized_r ?? 0) >= 0 ? "win" : "loss";
      }
      markers.push({ timeMs: exitMs, price, kind: "exit", label, direction: dir, tone });
    }
  }
  return markers;
}

function exitSummaryText(row: PerfJoinRow): string {
  const sig = row.signals;
  if (!sig) return row.outcome;
  const cat = classifyStatus(row);
  const isTrend = sig.strategy_type.startsWith("trend_");
  const isSmc3 = isSmc3ProfileVersion(sig.strategy_version);
  if (cat === "TERKUNCI") {
    return isSmc3
      ? `BEP_ACTIVE (+1.5R) • SL di ${row.trail_stop ?? sig.entry_min}`
      : `Terkunci TP1 (${sig.tp1}) • SL di BEP`;
  }
  if (cat === "BERJALAN" && isTrend) {
    return `Berjalan (Fill ${row.fill_price ?? "—"}) • Trailing SL ${row.trail_stop ?? sig.stop_loss}`;
  }
  if (cat === "BERJALAN") return `Berjalan (Fill ${row.fill_price ?? "—"})`;
  if (row.outcome === "BEP") return `Kena BEP +1.5R (${row.exit_price ?? row.trail_stop ?? "—"} • 0.00R)`;
  if (row.outcome === "TRAIL") return `Keluar trailing stop (${row.exit_price ?? "—"})`;
  if (row.outcome === "SL") return `Kena SL (${sig.stop_loss})`;
  if (row.outcome === "TP1_BE") return `Hit TP1 (${sig.tp1}) → BEP (${row.fill_price ?? sig.entry_max})`;
  if (row.outcome === "TP2_BE") return `Hit TP1 & TP2 (${sig.tp2}) → BEP (${row.fill_price ?? sig.entry_max})`;
  if (row.outcome === "TP3") return isSmc3 ? `Full Target TP 5R (${sig.tp3})` : `Full Target TP3 (${sig.tp3})`;
  if (row.outcome === "TIMEOUT") return "Tutup Timeout";
  return row.outcome;
}

function computeMaxDrawdownPct(resolvedRows: PerfJoinRow[]): number {
  const ordered = [...resolvedRows].sort((a, b) => {
    const ta = parseMs(a.exit_at ?? a.resolved_at ?? a.updated_at) ?? 0;
    const tb = parseMs(b.exit_at ?? b.resolved_at ?? b.updated_at) ?? 0;
    return ta - tb;
  });
  let eq = 100.0;
  let peak = 100.0;
  let maxDd = 0.0;
  for (const r of ordered) {
    const rr = Number(r.realized_r ?? 0);
    eq *= 1 + rr * 0.01;
    if (eq > peak) peak = eq;
    const dd = peak > 0 ? ((peak - eq) / peak) * 100 : 0;
    if (dd > maxDd) maxDd = dd;
  }
  return maxDd;
}

export default function PerformancePage() {
  const [versions, setVersions] = useState<string[]>([]);
  const [versionFilter, setVersionFilter] = useState<string>("all");
  const [marketFilter, setMarketFilter] = useState<"all" | "crypto" | "idx">("all");
  const [strategyFilter, setStrategyFilter] = useState<"all" | "intraday" | "breakout" | "swing" | "scalping" | "trend_1d" | "trend_4h" | "smc_ob">("all");
  const [directionFilter, setDirectionFilter] = useState<"all" | "LONG" | "SHORT">("all");
  const [tierFilter, setTierFilter] = useState<"signal" | "watchlist" | "all">("all");
  const [minScore, setMinScore] = useState<number>(0);
  const [statusTab, setStatusTab] = useState<"SELESAI" | "TERKUNCI" | "BERJALAN" | "SL" | "TP">("SELESAI");
  const [filtersOpen, setFiltersOpen] = useState(false);

  const [rows, setRows] = useState<PerfJoinRow[]>([]);
  const [smc3Rows, setSmc3Rows] = useState<PerfJoinRow[]>([]);
  const [baselines, setBaselines] = useState<BaselineRow[]>([]);
  const [page, setPage] = useState(1);
  const [selectedRow, setSelectedRow] = useState<PerfJoinRow | null>(null);
  const [previewProfileId, setPreviewProfileId] = useState<string>("");
  const [peerPerfRows, setPeerPerfRows] = useState<PerfJoinRow[]>([]);
  const [loadingPeers, setLoadingPeers] = useState(false);

  // Sync local UI-only previewProfileId & fetch peer signals on the same asset (read-only)
  useEffect(() => {
    const sig = selectedRow?.signals;
    if (!sig) {
      setPreviewProfileId("");
      setPeerPerfRows([]);
      setLoadingPeers(false);
      return;
    }
    setPreviewProfileId(sig.strategy_version);
    const supabase = getSupabaseBrowserClient();
    if (!supabase || !sig.asset_id) {
      setPeerPerfRows([]);
      setLoadingPeers(false);
      return;
    }
    let cancelled = false;
    const loadPeers = async () => {
      setLoadingPeers(true);
      try {
        const { data, error } = await supabase
          .from("signal_performance")
          .select(
            "*, signals!inner(id, asset_id, market, strategy_type, direction, timeframe, confidence_score, tech_score, context_score, strategy_version, tier, entry_min, entry_max, stop_loss, tp1, tp2, tp3, initial_rr, created_at, candle_time, rule_breakdown, chart_overlays, assets(symbol, base_code, display_name, last_price))"
          )
          .eq("signals.asset_id", sig.asset_id)
          .order("updated_at", { ascending: false })
          .limit(60);
        if (!cancelled && !error && Array.isArray(data)) {
          setPeerPerfRows(data as unknown as PerfJoinRow[]);
        }
      } catch {
        if (!cancelled) setPeerPerfRows([]);
      } finally {
        if (!cancelled) setLoadingPeers(false);
      }
    };
    void loadPeers();
    return () => {
      cancelled = true;
    };
  }, [selectedRow?.signal_id, selectedRow?.signals?.asset_id, selectedRow?.signals?.strategy_version]);

  const sourceProfileId = selectedRow?.signals?.strategy_version ?? "";
  const activePreviewProfileId = previewProfileId || sourceProfileId;
  const isPreviewMode = Boolean(
    sourceProfileId && activePreviewProfileId && activePreviewProfileId !== sourceProfileId
  );

  const availablePreviewProfileIds = useMemo(() => {
    const set = new Set<string>();
    if (sourceProfileId) set.add(sourceProfileId);
    for (const r of peerPerfRows) {
      if (r.signals?.strategy_version) set.add(r.signals.strategy_version);
    }
    return Array.from(set);
  }, [sourceProfileId, peerPerfRows]);

  const activePreviewRow = useMemo(() => {
    if (!selectedRow) return null;
    if (!isPreviewMode) return selectedRow;
    const matches = peerPerfRows.filter(
      (r) => r.signals?.strategy_version === activePreviewProfileId
    );
    if (matches.length === 0) return null;
    // Prefer same timeframe when available, otherwise most recent
    const sameTf = matches.find(
      (r) => r.signals?.timeframe === selectedRow.signals?.timeframe
    );
    return sameTf ?? matches[0];
  }, [selectedRow, isPreviewMode, peerPerfRows, activePreviewProfileId]);

  const previewMarkers = useMemo(
    () => (activePreviewRow ? buildTradeMarkers(activePreviewRow) : []),
    [activePreviewRow]
  );
  const previewOb = useMemo(
    () => extractSignalObZones(activePreviewRow?.signals),
    [activePreviewRow]
  );
  const previewOverlay = useMemo(() => {
    const sig = activePreviewRow?.signals;
    if (!sig) return undefined;
    const smc = sig.rule_breakdown?.smc_profile;
    const bepTrigger =
      smc?.bep_enabled && smc.bep_trigger_price != null
        ? Number(smc.bep_trigger_price)
        : null;
    return {
      entryMin: Number(sig.entry_min),
      entryMax: Number(sig.entry_max),
      stopLoss: Number(sig.stop_loss),
      bepTriggerPrice: bepTrigger,
      tp1: Number(sig.tp1),
      tp2: Number(sig.tp2),
      tp3: Number(sig.tp3),
      supportZones: sig.chart_overlays?.support_zones,
      resistanceZones: sig.chart_overlays?.resistance_zones,
    };
  }, [activePreviewRow]);

  const selectedFocus = useMemo(() => {
    if (!selectedRow) return undefined;
    const from = parseMs(selectedRow.filled_at) ?? parseMs(selectedRow.signals?.created_at);
    if (from === null) return undefined;
    const to = RESOLVED_OUTCOMES.has(selectedRow.outcome)
      ? parseMs(selectedRow.exit_at ?? selectedRow.resolved_at)
      : null;
    return { fromMs: from, toMs: to };
  }, [selectedRow]);
  const [loading, setLoading] = useState(true);

  // Discover available strategy_versions & load isolated 3-profile SMC paper-trade rows
  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    const loadMeta = async () => {
      // Discover every distinct strategy_version newest-first (never truncated by newer signals)
      const seen: string[] = [];
      for (let i = 0; i < 50; i++) {
        let q = supabase
          .from("signals")
          .select("strategy_version, created_at")
          .not("strategy_version", "is", null)
          .order("created_at", { ascending: false })
          .limit(1);
        for (const v of seen) {
          q = q.neq("strategy_version", v);
        }
        const { data: verData, error: verErr } = await q;
        if (verErr || !verData || verData.length === 0) break;
        const ver = (verData[0] as { strategy_version?: string }).strategy_version;
        if (!ver || seen.includes(ver)) break;
        seen.push(ver);
      }
      // Ensure the 3 SMC live profiles always appear in the selector
      for (const pid of SMC_3PROFILE_IDS) {
        if (!seen.includes(pid)) seen.push(pid);
      }
      setVersions(seen);
      if (seen.length > 0) {
        setVersionFilter(seen[0]);
      }

      // Isolated fetch for the 3-Profile SMC Paper-Trade Comparison panel
      try {
        const { data: s3Data, error: s3Err } = await supabase
          .from("signal_performance")
          .select(
            "*, signals!inner(id, asset_id, market, strategy_type, direction, timeframe, confidence_score, tech_score, context_score, strategy_version, tier, entry_min, entry_max, stop_loss, tp1, tp2, tp3, initial_rr, created_at, candle_time, rule_breakdown, chart_overlays, assets(symbol, base_code, display_name, last_price))"
          )
          .in("signals.strategy_version", [...SMC_3PROFILE_IDS])
          .order("updated_at", { ascending: false })
          .limit(1000);
        if (!s3Err && Array.isArray(s3Data)) {
          setSmc3Rows(s3Data as unknown as PerfJoinRow[]);
        }
      } catch {
        setSmc3Rows([]);
      }

      // Optional M5 research_baselines table (gracefully ignored if not migrated yet)
      try {
        const { data: bData, error: bErr } = await supabase
          .from("research_baselines")
          .select("market, strategy_type, strategy_version, n, tp1_first_rate, expectancy_r");
        if (!bErr && bData) {
          setBaselines(bData as BaselineRow[]);
        }
      } catch {
        // table not yet created
      }
    };
    void loadMeta();
  }, []);

  // Server-side filtered & paginated fetch across all pages for selected filters
  const fetchAllFiltered = useCallback(async () => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) {
      setLoading(false);
      return;
    }
    setLoading(true);

    const buildQuery = (withTierAndV11Cols: boolean, fromIdx: number, toIdx: number) => {
      const perfCols = withTierAndV11Cols
        ? "*"
        : "signal_id, outcome, fill_price, filled_at, tp1_hit_at, tp2_hit_at, tp3_hit_at, exit_at, highest_r_reached, gross_r, fees_r, realized_r, resolved_at, updated_at";
      const sigCols = withTierAndV11Cols
        ? "id, asset_id, market, strategy_type, direction, timeframe, confidence_score, tech_score, context_score, strategy_version, tier, entry_min, entry_max, stop_loss, tp1, tp2, tp3, initial_rr, created_at, candle_time, rule_breakdown, chart_overlays, assets(symbol, base_code, display_name, last_price)"
        : "id, asset_id, market, strategy_type, direction, timeframe, confidence_score, tech_score, context_score, strategy_version, entry_min, entry_max, stop_loss, tp1, tp2, tp3, initial_rr, created_at, candle_time, rule_breakdown, chart_overlays, assets(symbol, base_code, display_name, last_price)";

      let q = supabase
        .from("signal_performance")
        .select(`${perfCols}, signals!inner(${sigCols})`)
        .order("updated_at", { ascending: false })
        .range(fromIdx, toIdx);

      if (versionFilter === "legacy_only") {
        for (const pid of SMC_3PROFILE_IDS) {
          q = q.neq("signals.strategy_version", pid);
        }
      } else if (versionFilter !== "all") {
        q = q.eq("signals.strategy_version", versionFilter);
      }
      if (marketFilter !== "all") q = q.eq("signals.market", marketFilter);
      if (strategyFilter !== "all") q = q.eq("signals.strategy_type", strategyFilter);
      if (directionFilter !== "all") q = q.eq("signals.direction", directionFilter);
      if (minScore > 0) q = q.gte("signals.confidence_score", minScore);
      if (withTierAndV11Cols && tierFilter !== "all") q = q.eq("signals.tier", tierFilter);
      return q;
    };

    const collected: PerfJoinRow[] = [];
    let useV11Cols = true;
    let offset = 0;

    while (offset < 5000) {
      let resp = await buildQuery(useV11Cols, offset, offset + FETCH_CHUNK - 1);
      if (resp.error && useV11Cols) {
        // Fallback when v1.1 migration columns (tier, r_plan, lowest_r_reached) are not applied yet
        useV11Cols = false;
        resp = await buildQuery(false, offset, offset + FETCH_CHUNK - 1);
      }
      if (resp.error || !resp.data) break;
      const batch = resp.data as unknown as PerfJoinRow[];
      collected.push(...batch);
      if (batch.length < FETCH_CHUNK) break;
      offset += FETCH_CHUNK;
    }

    setRows(collected);
    setPage(1);
    setLoading(false);
  }, [versionFilter, marketFilter, strategyFilter, directionFilter, tierFilter, minScore]);

  useEffect(() => {
    void fetchAllFiltered();
  }, [fetchAllFiltered]);

  const smc3ProfileSummaries = useMemo(() => {
    return SMC_3PROFILE_IDS.map((pid) => {
      const desc = SMC_PROFILE_DESCRIPTORS[pid];
      const pRows = smc3Rows.filter(
        (r) =>
          r.signals?.strategy_version === pid &&
          (tierFilter === "all" || (r.signals?.tier ?? "signal") === tierFilter)
      );
      const resolved = pRows.filter((r) => classifyStatus(r) === "SELESAI" && r.realized_r != null);
      const openCnt = pRows.filter((r) => r.outcome === "OPEN").length;
      const pendingCnt = pRows.filter((r) => r.outcome === "PENDING").length;
      const canceledCnt = pRows.filter((r) => r.outcome === "NO_FILL").length;
      const bepCount = resolved.filter((r) => r.outcome === "BEP").length;
      const wins = resolved.filter((r) => Number(r.realized_r) > 0);
      const losses = resolved.filter((r) => Number(r.realized_r) < 0);
      const grossWin = wins.reduce((a, r) => a + Number(r.realized_r), 0);
      const grossLoss = Math.abs(losses.reduce((a, r) => a + Number(r.realized_r), 0));
      const netR = resolved.reduce((a, r) => a + Number(r.realized_r), 0);
      const pf = grossLoss > 0 ? grossWin / grossLoss : grossWin > 0 ? 99 : 0;
      const winRate = resolved.length > 0 ? (wins.length / resolved.length) * 100 : 0;
      const maxDdPct = computeMaxDrawdownPct(resolved);

      // Compute avg/max concurrent active layers per pair
      const activeByPair = new Map<string, number>();
      for (const r of pRows) {
        if (r.outcome === "PENDING" || r.outcome === "OPEN") {
          const sym = r.signals?.assets?.symbol ?? r.signal_id;
          activeByPair.set(sym, (activeByPair.get(sym) ?? 0) + 1);
        }
      }
      const counts = Array.from(activeByPair.values());
      const maxLayers = counts.length > 0 ? Math.max(...counts) : 0;
      const avgLayers = counts.length > 0 ? counts.reduce((a, b) => a + b, 0) / counts.length : 0;

      return {
        profileId: pid,
        engine: desc.engine,
        slLabel: desc.slLabel,
        tpLabel: desc.tpLabel,
        cancelLabel: desc.cancelLabel,
        isV4L: desc.isV4L,
        totalTrades: resolved.length,
        openCnt,
        pendingCnt,
        canceledCnt,
        bepCount,
        winRate,
        netR,
        maxDdPct,
        profitFactor: pf,
        avgLayers,
        maxLayers,
      };
    });
  }, [smc3Rows, tierFilter]);

  const stats = useMemo(() => {
    const selesai = rows.filter((r) => classifyStatus(r) === "SELESAI" && r.realized_r != null);
    const terkunci = rows.filter((r) => classifyStatus(r) === "TERKUNCI");
    const berjalan = rows.filter((r) => classifyStatus(r) === "BERJALAN");
    const pending = rows.filter((r) => classifyStatus(r) === "PENDING");
    const noFill = rows.filter((r) => classifyStatus(r) === "NO_FILL");

    const nSelesai = selesai.length;
    const wins = selesai.filter((r) => Number(r.realized_r) > 0);
    const losses = selesai.filter((r) => Number(r.realized_r) < 0);
    const bepCount = selesai.filter((r) => r.outcome === "BEP" || r.outcome === "TP1_BE" || r.outcome === "TP2_BE").length;
    const grossWin = wins.reduce((acc, r) => acc + Number(r.realized_r), 0);
    const grossLoss = Math.abs(losses.reduce((acc, r) => acc + Number(r.realized_r), 0));
    const totalR = selesai.reduce((acc, r) => acc + Number(r.realized_r), 0);
    const expectancy = nSelesai > 0 ? totalR / nSelesai : 0;
    const pf = grossLoss > 0 ? grossWin / grossLoss : grossWin > 0 ? 99 : 0;
    const maxDdPct = computeMaxDrawdownPct(selesai);

    // TP1-first rate (TERKUNCI ikut dihitung, PLAN_V1.1.md §1 & M4)
    const tp1DenomRows = rows.filter(isTp1Denominator);
    const tp1NumRows = tp1DenomRows.filter(isTp1First);
    const tp1FirstRate = tp1DenomRows.length > 0 ? (tp1NumRows.length / tp1DenomRows.length) * 100 : 0;

    // Matching random baseline (M5) if available
    const matchingBaselines = baselines.filter(
      (b) =>
        (marketFilter === "all" || b.market === marketFilter) &&
        (strategyFilter === "all" || b.strategy_type === strategyFilter) &&
        (versionFilter === "all" || b.strategy_version === versionFilter)
    );
    const baselineTp1Rate =
      matchingBaselines.length > 0
        ? matchingBaselines.reduce((a, b) => a + Number(b.tp1_first_rate ?? 0), 0) / matchingBaselines.length
        : null;

    // Histogram highest_r_reached for SL trades (<0.25 / 0.25-0.5 / 0.5-1.0 / 1.0-1.5 / >=1.5)
    // TIMEOUT counts by its result: realized_r > 0 -> TP/BEP/Trail tab (win), otherwise SL tab (loss).
    // The row keeps its TIMEOUT status label.
    const isTimeoutWin = (r: PerfJoinRow) => r.outcome === "TIMEOUT" && Number(r.realized_r) > 0;
    const isTimeoutLoss = (r: PerfJoinRow) => r.outcome === "TIMEOUT" && Number(r.realized_r) <= 0;
    const slRows = selesai.filter((r) => r.outcome === "SL" || isTimeoutLoss(r));
    const slHistogram = [
      { label: "< 0.25R", min: -Infinity, max: 0.25 },
      { label: "0.25 – 0.50R", min: 0.25, max: 0.5 },
      { label: "0.50 – 1.00R", min: 0.5, max: 1.0 },
      { label: "1.00 – 1.50R", min: 1.0, max: 1.5 },
    ].map((b) => {
      const count = slRows.filter((r) => {
        const h = Number(r.highest_r_reached ?? 0);
        return h >= b.min && h < b.max;
      }).length;
      return {
        label: b.label,
        count,
        pct: slRows.length > 0 ? (count / slRows.length) * 100 : 0,
      };
    });

    // Score buckets (M4: 60-69 / 70-79 / 80-89 / 90+)
    const buckets = [
      { label: "60 – 69", min: 60, max: 69.99 },
      { label: "70 – 79", min: 70, max: 79.99 },
      { label: "80 – 89", min: 80, max: 89.99 },
      { label: "90+", min: 90, max: 100 },
    ].map((b) => {
      const subSelesai = selesai.filter((r) => {
        const sc = Number(r.signals?.confidence_score ?? 0);
        return sc >= b.min && sc <= b.max;
      });
      const subDenom = tp1DenomRows.filter((r) => {
        const sc = Number(r.signals?.confidence_score ?? 0);
        return sc >= b.min && sc <= b.max;
      });
      const subTp1 = subDenom.filter(isTp1First).length;
      return {
        label: b.label,
        count: subSelesai.length,
        tp1Denom: subDenom.length,
        tp1FirstRate: subDenom.length > 0 ? (subTp1 / subDenom.length) * 100 : 0,
        expectancy:
          subSelesai.length > 0
            ? subSelesai.reduce((a, r) => a + Number(r.realized_r), 0) / subSelesai.length
            : 0,
      };
    });

    return {
      total: rows.length,
      selesai,
      terkunci,
      berjalan,
      pendingCount: pending.length,
      noFillCount: noFill.length,
      bepCount,
      maxDdPct,
      slRows,
      tpRows: selesai.filter((r) => ["BEP", "TP1_BE", "TP2_BE", "TP3", "TRAIL"].includes(r.outcome) || isTimeoutWin(r)),
      nSelesai,
      expectancy,
      tp1FirstRate,
      tp1DenomCount: tp1DenomRows.length,
      baselineTp1Rate,
      winRate: nSelesai > 0 ? (wins.length / nSelesai) * 100 : 0,
      profitFactor: pf,
      totalR,
      slHistogram,
      buckets,
    };
  }, [rows, baselines, marketFilter, strategyFilter, versionFilter]);

  const tabRows = useMemo(() => {
    if (statusTab === "TERKUNCI") return stats.terkunci;
    if (statusTab === "BERJALAN") return stats.berjalan;
    if (statusTab === "SL") return stats.slRows;
    if (statusTab === "TP") return stats.tpRows;
    return stats.selesai;
  }, [statusTab, stats]);

  const totalPages = Math.max(1, Math.ceil(tabRows.length / PAGE_SIZE));
  const pagedRows = useMemo(
    () => tabRows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE),
    [tabRows, page]
  );

  const handleExportCsv = () => {
    if (tabRows.length === 0) return;
    const esc = (v: unknown): string => {
      if (v === null || v === undefined) return "";
      const str = String(v);
      return /[",\n\r]/.test(str) ? `"${str.replace(/"/g, '""')}"` : str;
    };
    const headers = [
      "symbol",
      "market",
      "strategy_type",
      "direction",
      "timeframe",
      "strategy_version",
      "confidence_score",
      "tech_score",
      "context_score",
      "entry_min",
      "entry_max",
      "stop_loss",
      "tp1",
      "tp2",
      "tp3",
      "initial_rr",
      "outcome",
      "status_category",
      "fill_price",
      "r_plan",
      "highest_r_reached",
      "lowest_r_reached",
      "gross_r",
      "fees_r",
      "realized_r",
      "filled_at",
      "exit_at",
      "created_at",
    ];
    const lines = [headers.join(",")];
    for (const r of tabRows) {
      const s = r.signals;
      if (!s) continue;
      lines.push(
        [
          s.assets?.symbol ?? s.assets?.base_code ?? "",
          s.market,
          s.strategy_type,
          s.direction,
          s.timeframe,
          s.strategy_version,
          s.confidence_score,
          s.tech_score,
          s.context_score,
          s.entry_min,
          s.entry_max,
          s.stop_loss,
          s.tp1,
          s.tp2,
          s.tp3,
          s.initial_rr,
          r.outcome,
          classifyStatus(r),
          r.fill_price,
          r.r_plan ?? "",
          r.highest_r_reached,
          r.lowest_r_reached ?? "",
          r.gross_r,
          r.fees_r,
          r.realized_r,
          r.filled_at,
          r.exit_at ?? r.resolved_at,
          s.created_at,
        ]
          .map(esc)
          .join(",")
      );
    }
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    const dateTag = new Date().toISOString().slice(0, 10);
    a.href = url;
    a.download = `auto-signal-performance-${versionFilter}-${marketFilter}-${statusTab.toLowerCase()}-${dateTag}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  return (
    <div className="min-h-dvh">
      <TopBar />
      <main className="mx-auto max-w-7xl space-y-4 px-3 py-3 text-xs md:space-y-5 md:px-4 md:py-6">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h1 className="text-base font-semibold text-slate-100 md:text-lg">
              Auto Forward-Test Analytics
            </h1>
            <p className="text-slate-400">
              Evaluasi seluruh sinyal terbit per versi (tanpa filter skor keras). Expectancy &amp; TP1-first rate adalah metrik utama; exit bertahap 1/3 + BEP setelah TP1, bersih setelah biaya.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px] text-slate-300">
            <span className="rounded-md border border-slate-800 bg-slate-900 px-2.5 py-1">
              Selesai: <strong className="text-slate-100">{stats.nSelesai}</strong>
            </span>
            <span className="rounded-md border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 text-sky-300">
              Terkunci: <strong>{stats.terkunci.length}</strong>
            </span>
            <span className="rounded-md border border-slate-800 bg-slate-900 px-2.5 py-1">
              Berjalan: <strong className="text-slate-100">{stats.berjalan.length}</strong>
            </span>
            <span className="rounded-md border border-slate-800 bg-slate-900 px-2.5 py-1 text-slate-400">
              Pending: {stats.pendingCount} • No-Fill: {stats.noFillCount}
            </span>
          </div>
        </div>

        {/* Isolated 6-Profile SMC Track B Paper-Trade Comparison (3 TTL + 3 V4L Multi-Layer) */}
        <section className="rounded-xl border border-cyan-500/25 bg-[#121826] p-3 md:p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-xs font-semibold text-slate-100 md:text-sm">
                Forward-Test Terisolasi — 6 Profil SMC Track B (3 TTL + 3 V4L Multi-Layer • Risk 1% / Trade)
              </h2>
              <p className="text-[11px] text-slate-400">
                Metrik dipisahkan dari strategi lama (termasuk SMCOB 0.1). Klik kartu profil untuk memfilter detail riwayat di bawah.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setVersionFilter("legacy_only")}
              className={`min-h-[36px] rounded-lg border px-2.5 py-1 text-[11px] font-medium transition md:min-h-0 ${
                versionFilter === "legacy_only"
                  ? "border-emerald-500/50 bg-emerald-500/20 text-emerald-300"
                  : "border-slate-700 bg-slate-900 text-slate-300 hover:bg-slate-800"
              }`}
            >
              Lihat Strategi Lama Saja
            </button>
          </div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {smc3ProfileSummaries.map((p) => {
              const badge = getSourceModeBadge(p.profileId, "smc_ob");
              const selected = versionFilter === p.profileId;
              return (
                <button
                  key={p.profileId}
                  type="button"
                  onClick={() => setVersionFilter(selected ? "all" : p.profileId)}
                  className={`rounded-xl border p-3 text-left transition ${
                    selected
                      ? "border-emerald-400/60 bg-slate-900/90 ring-1 ring-emerald-400/30"
                      : "border-slate-800 bg-slate-900/50 hover:border-slate-700"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className={`rounded border px-2 py-0.5 font-mono text-[10px] font-semibold ${badge.className}`}>
                      {p.profileId}
                    </span>
                    <span className="font-mono text-[10px] text-slate-400">{p.engine}</span>
                  </div>
                  <div className="mt-1 text-[10px] text-slate-400">
                    {p.slLabel} • {p.tpLabel} • <span className={p.isV4L ? "text-amber-300" : "text-slate-400"}>{p.cancelLabel}</span>
                  </div>
                  <div className="mt-2.5 grid grid-cols-3 gap-1.5 font-mono text-[11px]">
                    <div>
                      <div className="text-[10px] text-slate-500">Trades</div>
                      <div className="font-semibold text-slate-100">{p.totalTrades}</div>
                    </div>
                    <div>
                      <div className="text-[10px] text-slate-500">Win Rate</div>
                      <div className="font-semibold text-sky-300">{p.winRate.toFixed(1)}%</div>
                    </div>
                    <div>
                      <div className="text-[10px] text-slate-500">BEP</div>
                      <div className="font-semibold text-cyan-300">{p.bepCount}</div>
                    </div>
                    <div>
                      <div className="text-[10px] text-slate-500">Net R</div>
                      <div className={`font-semibold ${p.netR >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                        {p.netR >= 0 ? "+" : ""}
                        {p.netR.toFixed(2)}R
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] text-slate-500">Max DD</div>
                      <div className="font-semibold text-amber-300">{p.maxDdPct.toFixed(1)}%</div>
                    </div>
                    <div>
                      <div className="text-[10px] text-slate-500">PF</div>
                      <div className="font-semibold text-slate-100">
                        {p.profitFactor >= 99 ? "∞" : p.profitFactor.toFixed(2)}
                      </div>
                    </div>
                  </div>
                  <div className="mt-2 border-t border-slate-800/80 pt-1.5 font-mono text-[10px] text-slate-500">
                    Open: {p.openCnt} • Pending: {p.pendingCnt} • Canceled: {p.canceledCnt}
                    {p.isV4L && ` • Layers: ${p.avgLayers.toFixed(1)}/${p.maxLayers}`}
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        {/* Server-side Filter Bar (collapsible on mobile) */}
        <section className="rounded-xl border border-slate-800 bg-[#121826] p-2.5 md:p-3.5">
          <div className="flex items-center justify-between gap-2 md:hidden">
            <button
              type="button"
              onClick={() => setFiltersOpen((p) => !p)}
              aria-expanded={filtersOpen}
              className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 text-xs font-medium text-slate-200 active:bg-slate-800"
            >
              <SlidersHorizontal className="h-4 w-4 text-emerald-400" aria-hidden="true" />
              <span>Filter Server</span>
            </button>
            <div className="flex items-center gap-1.5 font-mono text-[11px] text-slate-400">
              <span className="rounded border border-slate-800 bg-slate-900/70 px-2 py-1">
                {versionFilter === "all"
                  ? "Semua Versi"
                  : versionFilter === "legacy_only"
                  ? "Strategi Lama"
                  : versionFilter}
              </span>
              <span className="rounded border border-slate-800 bg-slate-900/70 px-2 py-1 uppercase">
                {marketFilter}
              </span>
            </div>
          </div>

          <div
            className={`${
              filtersOpen ? "mt-3 grid" : "hidden"
            } grid-cols-1 gap-2 sm:grid-cols-2 md:mt-0 md:flex md:flex-wrap md:items-center md:gap-2.5`}
          >
            <select
              value={versionFilter}
              onChange={(e) => setVersionFilter(e.target.value)}
              aria-label="Filter Versi Strategi"
              className="min-h-[44px] rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-200 md:min-h-0 md:px-2.5 md:py-1.5 md:text-xs"
            >
              <option value="all">Mode: All Active Modes</option>
              <option value="legacy_only">Mode: Strategi Lama Saja (Terisolasi)</option>
              {versions.map((v) => (
                <option key={v} value={v}>
                  {isSmc3ProfileVersion(v) ? `Profil SMC: ${v}` : `Versi: ${v}`}
                </option>
              ))}
            </select>

            <select
              value={marketFilter}
              onChange={(e) => setMarketFilter(e.target.value as "all" | "crypto" | "idx")}
              aria-label="Filter Pasar"
              className="min-h-[44px] rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-200 md:min-h-0 md:px-2.5 md:py-1.5 md:text-xs"
            >
              <option value="all">Pasar: Semua</option>
              <option value="crypto">Pasar: Kripto</option>
              <option value="idx">Pasar: IDX</option>
            </select>

            <select
              value={strategyFilter}
              onChange={(e) =>
                setStrategyFilter(
                  e.target.value as "all" | "intraday" | "breakout" | "swing" | "scalping" | "trend_1d" | "trend_4h" | "smc_ob"
                )
              }
              aria-label="Filter Strategi"
              className="min-h-[44px] rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-200 md:min-h-0 md:px-2.5 md:py-1.5 md:text-xs"
            >
              <option value="all">Strategi: Semua</option>
              <option value="intraday">Intraday</option>
              <option value="breakout">Breakout</option>
              <option value="swing">Swing</option>
              <option value="scalping">Scalping</option>
              <option value="trend_1d">Trend 1D</option>
              <option value="trend_4h">Trend 4H</option>
              <option value="smc_ob">SMC OB</option>
            </select>

            <select
              value={directionFilter}
              onChange={(e) => setDirectionFilter(e.target.value as "all" | "LONG" | "SHORT")}
              aria-label="Filter Arah"
              className="min-h-[44px] rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-200 md:min-h-0 md:px-2.5 md:py-1.5 md:text-xs"
            >
              <option value="all">Arah: Semua</option>
              <option value="LONG">LONG</option>
              <option value="SHORT">SHORT</option>
            </select>

            <select
              value={tierFilter}
              onChange={(e) => setTierFilter(e.target.value as "signal" | "watchlist" | "all")}
              aria-label="Filter Tier"
              className="min-h-[44px] rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-200 md:min-h-0 md:px-2.5 md:py-1.5 md:text-xs"
            >
              <option value="all">Tier: Semua (Default)</option>
              <option value="signal">Tier: Likuid (Signal)</option>
              <option value="watchlist">Tier: Likuiditas Rendah (Watchlist)</option>
            </select>

            <label className="flex min-h-[44px] items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-1.5 text-slate-300 md:ml-auto md:min-h-0 md:border-0 md:bg-transparent md:p-0">
              <span>
                Min Skor: <strong className="font-mono text-slate-100">{minScore}</strong>
              </span>
              <input
                type="range"
                min={0}
                max={90}
                step={5}
                value={minScore}
                onChange={(e) => setMinScore(Number(e.target.value))}
                className="w-28 accent-emerald-500 md:w-24"
              />
            </label>
          </div>
        </section>

        {loading ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center text-slate-400">
            Memuat statistik forward-test...
          </div>
        ) : (
          <>
            {/* Primary KPIs: Expectancy (with n < 50 warning), TP1-first rate vs baseline, then secondary metrics */}
            <div className="grid grid-cols-2 gap-2.5 md:gap-3 lg:grid-cols-5">
              <div className="col-span-2 rounded-xl border border-emerald-500/30 bg-[#121826] p-3.5 md:p-4 lg:col-span-1">
                <div className="text-[11px] text-slate-400">Expectancy (Metrik Utama)</div>
                <div
                  className={`mt-1 font-mono text-lg font-bold ${
                    stats.expectancy >= 0 ? "text-emerald-400" : "text-rose-400"
                  }`}
                >
                  {stats.expectancy >= 0 ? "+" : ""}
                  {stats.expectancy.toFixed(3)}R
                </div>
                <div className="mt-1 flex items-center gap-1 text-[10px] text-slate-400">
                  <span>n = {stats.nSelesai} selesai</span>
                  {stats.nSelesai < 50 && (
                    <span className="inline-flex items-center gap-0.5 rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-300">
                      <AlertTriangle className="h-3 w-3" aria-hidden="true" /> n &lt; 50
                    </span>
                  )}
                </div>
              </div>

              <div className="rounded-xl border border-sky-500/30 bg-[#121826] p-3.5 md:p-4">
                <div className="text-[11px] text-slate-400">TP1-First Rate</div>
                <div className="mt-1 font-mono text-base font-semibold text-sky-300 md:text-lg">
                  {stats.tp1FirstRate.toFixed(1)}%
                </div>
                <div className="mt-1 text-[10px] text-slate-400">
                  n = {stats.tp1DenomCount} (termasuk Terkunci)
                  {stats.baselineTp1Rate !== null && (
                    <> • Acak: {stats.baselineTp1Rate.toFixed(1)}%</>
                  )}
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 md:p-4">
                <div className="text-[11px] text-slate-400">Win Rate (Sekunder)</div>
                <div className="mt-1 font-mono text-base font-semibold text-slate-100 md:text-lg">
                  {stats.winRate.toFixed(1)}%
                </div>
                <div className="mt-1 text-[10px] text-slate-500">realized_r &gt; 0</div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 md:p-4">
                <div className="text-[11px] text-slate-400">Profit Factor</div>
                <div className="mt-1 font-mono text-base font-semibold text-slate-100 md:text-lg">
                  {stats.profitFactor.toFixed(2)}
                </div>
                <div className="mt-1 text-[10px] text-slate-500">Gross Win / Loss</div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 md:p-4">
                <div className="text-[11px] text-slate-400">Total Kumulatif R</div>
                <div
                  className={`mt-1 font-mono text-base font-semibold md:text-lg ${
                    stats.totalR >= 0 ? "text-emerald-400" : "text-rose-400"
                  }`}
                >
                  {stats.totalR >= 0 ? "+" : ""}
                  {stats.totalR.toFixed(2)}R
                </div>
                <div className="mt-1 text-[10px] text-slate-500">Total {stats.total} sinyal</div>
              </div>
            </div>

            {/* Calibration Buckets + SL Peak-R Histogram */}
            <div className="grid gap-4 lg:grid-cols-2">
              <section className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 md:p-4">
                <h2 className="mb-3 text-sm font-semibold text-slate-100">
                  Kalibrasi Bucket Skor (60–90+)
                </h2>

                <div className="space-y-2 md:hidden">
                  {stats.buckets.map((b) => (
                    <div
                      key={b.label}
                      className="flex items-center justify-between gap-2 rounded-lg border border-slate-800/80 bg-slate-900/60 p-3 font-mono"
                    >
                      <div>
                        <div className="text-xs font-semibold text-slate-200">Skor {b.label}</div>
                        <div className="text-[11px] text-slate-400">n = {b.count} selesai</div>
                      </div>
                      <div className="text-right">
                        <div className="text-xs font-semibold text-sky-300">
                          TP1-1st {b.tp1FirstRate.toFixed(1)}%
                        </div>
                        <div
                          className={`text-[11px] ${
                            b.expectancy >= 0 ? "text-emerald-300" : "text-rose-400"
                          }`}
                        >
                          Exp {b.expectancy >= 0 ? "+" : ""}
                          {b.expectancy.toFixed(3)}R
                        </div>
                      </div>
                    </div>
                  ))}
                </div>

                <table className="hidden w-full text-left md:table">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-2">Bucket Skor</th>
                      <th className="py-2">n (Selesai)</th>
                      <th className="py-2">TP1-First Rate</th>
                      <th className="py-2 text-right">Expectancy</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70 font-mono">
                    {stats.buckets.map((b) => (
                      <tr key={b.label}>
                        <td className="py-2.5 text-slate-200">Skor {b.label}</td>
                        <td className="py-2.5 text-slate-300">{b.count}</td>
                        <td className="py-2.5 text-sky-300">{b.tp1FirstRate.toFixed(1)}%</td>
                        <td
                          className={`py-2.5 text-right ${
                            b.expectancy >= 0 ? "text-emerald-400" : "text-rose-400"
                          }`}
                        >
                          {b.expectancy >= 0 ? "+" : ""}
                          {b.expectancy.toFixed(3)}R
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>

              <section className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 md:p-4">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <h2 className="text-sm font-semibold text-slate-100">
                    Histogram Peak R (MFE) untuk Trade SL
                  </h2>
                  <span className="font-mono text-[11px] text-slate-400">
                    n = {stats.slRows.length} SL
                  </span>
                </div>
                <div className="space-y-2.5">
                  {stats.slHistogram.map((bar) => (
                    <div key={bar.label} className="space-y-1">
                      <div className="flex items-center justify-between font-mono text-[11px]">
                        <span className="text-slate-300">{bar.label}</span>
                        <span className="text-slate-400">
                          {bar.count} ({bar.pct.toFixed(1)}%)
                        </span>
                      </div>
                      <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                        <div
                          className="h-full rounded-full bg-rose-400/80"
                          style={{ width: `${Math.min(100, bar.pct)}%` }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            </div>

            {/* Evaluation List by Status Category with Pagination & CSV Export */}
            <section className="space-y-3 rounded-xl border border-slate-800 bg-[#121826] p-3.5 md:p-4">
              <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <h2 className="text-sm font-semibold text-slate-100">
                    Riwayat Evaluasi Sinyal ({tabRows.length})
                  </h2>
                  <p className="text-[11px] text-slate-400">
                    Klik <strong>Evaluasi Chart</strong> untuk melihat Live Chart lengkap dengan garis Entry / SL / TP &amp; analisa awal.
                  </p>
                </div>

                <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                  <div
                    className="no-scrollbar flex flex-nowrap gap-1 overflow-x-auto rounded-lg border border-slate-800 bg-slate-900 p-0.5"
                    role="tablist"
                    aria-label="Kategori Status Sinyal"
                  >
                    {[
                      { id: "SELESAI", label: `Selesai (${stats.nSelesai})` },
                      { id: "TERKUNCI", label: `Terkunci (${stats.terkunci.length})` },
                      { id: "BERJALAN", label: `Berjalan (${stats.berjalan.length})` },
                      { id: "SL", label: `SL (${stats.slRows.length})` },
                      { id: "TP", label: `TP/BEP/Trail (${stats.tpRows.length})` },
                    ].map((tab) => (
                      <button
                        key={tab.id}
                        type="button"
                        role="tab"
                        aria-selected={statusTab === tab.id}
                        onClick={() => {
                          setStatusTab(tab.id as typeof statusTab);
                          setPage(1);
                        }}
                        className={`min-h-[40px] shrink-0 whitespace-nowrap rounded-md px-2.5 py-1.5 text-[11px] font-medium transition md:min-h-0 md:py-1 ${
                          statusTab === tab.id
                            ? "bg-emerald-500/20 text-emerald-300"
                            : "text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        {tab.label}
                      </button>
                    ))}
                  </div>
                  <button
                    type="button"
                    onClick={handleExportCsv}
                    disabled={tabRows.length === 0}
                    className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-[11px] font-medium text-slate-200 transition hover:border-emerald-500/40 hover:text-emerald-300 active:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40 md:min-h-0"
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" /> Export CSV
                  </button>
                </div>
              </div>

              {pagedRows.length === 0 ? (
                <div className="rounded-lg border border-slate-800/80 bg-slate-900/50 p-6 text-center text-slate-400">
                  Belum ada sinyal di kategori ini.
                </div>
              ) : (
                <>
                  {/* Mobile Card Stack */}
                  <div className="space-y-2.5 md:hidden">
                    {pagedRows.map((r) => {
                      const s = r.signals;
                      if (!s) return null;
                      const cat = classifyStatus(r);
                      const realized = r.realized_r != null ? Number(r.realized_r) : null;
                      const sourceBadge = getSourceModeBadge(s.strategy_version, s.strategy_type);
                      return (
                        <article
                          key={r.signal_id}
                          className="space-y-2.5 rounded-xl border border-slate-800 bg-slate-900/60 p-3"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-sm font-bold text-slate-100">
                                  {s.assets?.base_code ?? s.assets?.symbol ?? r.signal_id.slice(0, 6)}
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
                                <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${sourceBadge.className}`}>
                                  {sourceBadge.shortLabel}
                                </span>
                                <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${outcomeBadgeClass(r.outcome, cat)}`}>
                                  {cat === "TERKUNCI" ? (isSmc3ProfileVersion(s.strategy_version) ? "BEP_ACTIVE" : "TERKUNCI (TP1)") : r.outcome}
                                </span>
                                {s.tier === "watchlist" && (
                                  <span className="rounded bg-slate-700/80 px-1.5 py-0.5 text-[10px] text-amber-300">
                                    Likuiditas Rendah
                                  </span>
                                )}
                              </div>
                              <div className="mt-0.5 text-[11px] text-slate-400">
                                <span className="capitalize">{s.strategy_type}</span> ({s.timeframe}) • Skor{" "}
                                <strong className="font-mono text-slate-200">{Math.round(s.confidence_score)}</strong>
                              </div>
                            </div>
                            <div className="shrink-0 text-right font-mono">
                              <div
                                className={`text-sm font-bold ${
                                  realized == null
                                    ? "text-sky-300"
                                    : realized >= 0
                                    ? "text-emerald-400"
                                    : "text-rose-400"
                                }`}
                              >
                                {realized == null
                                  ? cat
                                  : `${realized >= 0 ? "+" : ""}${realized.toFixed(2)}R`}
                              </div>
                              {r.highest_r_reached != null && (
                                <div className="text-[10px] text-slate-500">
                                  MFE +{Number(r.highest_r_reached).toFixed(2)}R
                                  {r.lowest_r_reached != null ? ` • MAE ${Number(r.lowest_r_reached).toFixed(2)}R` : ""}
                                </div>
                              )}
                            </div>
                          </div>

                          <div className="grid grid-cols-2 gap-1.5 rounded-lg border border-slate-800/80 bg-[#0e1420] p-2 font-mono text-[11px]">
                            <div>
                              <div className="text-[10px] text-slate-500">Plan Entry / Fill</div>
                              <div className="text-sky-300">
                                {s.entry_min}–{s.entry_max}
                              </div>
                              <div className="text-[10px] text-slate-300">
                                Fill: {r.fill_price ?? "—"}
                              </div>
                            </div>
                            <div>
                              <div className="text-[10px] text-slate-500">SL / TP1</div>
                              <div className="text-rose-400">SL: {s.stop_loss}</div>
                              <div className="text-emerald-400">TP1: {s.tp1}</div>
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center justify-between gap-1 text-[11px] text-slate-400">
                            <span>{exitSummaryText(r)}</span>
                            <span>{formatWibDateTime(r.exit_at ?? r.resolved_at ?? r.filled_at)}</span>
                          </div>

                          <button
                            type="button"
                            onClick={() => setSelectedRow(r)}
                            className="inline-flex min-h-[44px] w-full items-center justify-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 text-xs font-semibold text-emerald-300 active:bg-emerald-500/25"
                          >
                            <LineChart className="h-4 w-4" aria-hidden="true" /> Evaluasi Live Chart &amp; Analisa
                          </button>
                        </article>
                      );
                    })}
                  </div>

                  {/* Desktop Table */}
                  <div
                    tabIndex={0}
                    role="region"
                    aria-label="Tabel Riwayat Evaluasi Sinyal"
                    className="hidden overflow-x-auto md:block"
                  >
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-slate-800 text-slate-400">
                        <tr>
                          <th className="px-3 py-2.5">Pair &amp; Strategi</th>
                          <th className="px-3 py-2.5">Skor</th>
                          <th className="px-3 py-2.5">Plan Awal (Entry / SL / TP1)</th>
                          <th className="px-3 py-2.5">Masuk &amp; Exit</th>
                          <th className="px-3 py-2.5">Status / MFE / MAE</th>
                          <th className="px-3 py-2.5 text-right">Realized R</th>
                          <th className="px-3 py-2.5 text-right">Aksi</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/70">
                        {pagedRows.map((r) => {
                          const s = r.signals;
                          if (!s) return null;
                          const cat = classifyStatus(r);
                          const realized = r.realized_r != null ? Number(r.realized_r) : null;
                          const sourceBadge = getSourceModeBadge(s.strategy_version, s.strategy_type);
                          return (
                            <tr key={r.signal_id} className="hover:bg-slate-800/40">
                              <td className="px-3 py-2.5">
                                <div className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-100">
                                  <span>{s.assets?.base_code ?? s.assets?.symbol ?? r.signal_id.slice(0, 6)}</span>
                                  <span
                                    className={`rounded px-1.5 py-0.5 text-[10px] ${
                                      s.direction === "LONG"
                                        ? "bg-emerald-500/20 text-emerald-300"
                                        : "bg-rose-500/20 text-rose-300"
                                    }`}
                                  >
                                    {s.direction}
                                  </span>
                                  <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${sourceBadge.className}`}>
                                    {sourceBadge.shortLabel}
                                  </span>
                                  {s.tier === "watchlist" && (
                                    <span className="rounded bg-slate-700/80 px-1.5 py-0.5 text-[10px] text-amber-300">
                                      Likuiditas Rendah
                                    </span>
                                  )}
                                </div>
                                <div className="text-[11px] text-slate-400 capitalize">
                                  {s.strategy_type} ({s.timeframe}) • {s.assets?.symbol}
                                </div>
                              </td>
                              <td className="px-3 py-2.5 font-mono">
                                <div className="font-semibold text-slate-100">{Math.round(s.confidence_score)}/100</div>
                                <div className="text-[10px] text-slate-500">
                                  T:{Math.round(s.tech_score)} / C:{Math.round(s.context_score)}
                                </div>
                              </td>
                              <td className="px-3 py-2.5 font-mono text-[11px]">
                                <div className="text-sky-300">Entry: {s.entry_min} – {s.entry_max}</div>
                                <div className="text-rose-400">SL: {s.stop_loss}</div>
                                <div className="text-emerald-400">TP1: {s.tp1} (1:{s.initial_rr})</div>
                              </td>
                              <td className="px-3 py-2.5 text-[11px]">
                                <div className="font-mono text-slate-200">
                                  Fill: {r.fill_price ?? "—"} ({formatWibDateTime(r.filled_at)})
                                </div>
                                <div className="text-slate-400">
                                  {exitSummaryText(r)} • {formatWibDateTime(r.exit_at ?? r.resolved_at)}
                                </div>
                              </td>
                              <td className="px-3 py-2.5">
                                <span className={`inline-block rounded border px-2 py-0.5 text-[11px] font-semibold ${outcomeBadgeClass(r.outcome, cat)}`}>
                                  {cat === "TERKUNCI" ? "TERKUNCI (TP1)" : r.outcome}
                                </span>
                                <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                                  MFE {r.highest_r_reached != null ? `+${Number(r.highest_r_reached).toFixed(2)}R` : "—"}
                                  {r.lowest_r_reached != null ? ` • MAE ${Number(r.lowest_r_reached).toFixed(2)}R` : ""}
                                </div>
                              </td>
                              <td
                                className={`px-3 py-2.5 text-right font-mono font-semibold ${
                                  realized == null
                                    ? "text-sky-300"
                                    : realized >= 0
                                    ? "text-emerald-400"
                                    : "text-rose-400"
                                }`}
                              >
                                {realized == null
                                  ? cat
                                  : `${realized >= 0 ? "+" : ""}${realized.toFixed(2)}R`}
                              </td>
                              <td className="px-3 py-2.5 text-right">
                                <button
                                  type="button"
                                  onClick={() => setSelectedRow(r)}
                                  className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1.5 text-[11px] font-semibold text-emerald-300 hover:bg-emerald-500/25"
                                >
                                  <LineChart className="h-3.5 w-3.5" aria-hidden="true" /> Evaluasi Chart
                                </button>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>

                  {/* Pagination Controls */}
                  {totalPages > 1 && (
                    <div className="flex items-center justify-between border-t border-slate-800 pt-3">
                      <span className="font-mono text-[11px] text-slate-400">
                        Halaman {page} / {totalPages}
                      </span>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          disabled={page <= 1}
                          onClick={() => setPage((p) => Math.max(1, p - 1))}
                          className="inline-flex min-h-[44px] items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-3 text-xs text-slate-200 disabled:opacity-40 md:min-h-0 md:py-1.5"
                        >
                          <ChevronLeft className="h-4 w-4" aria-hidden="true" /> Sebelumnya
                        </button>
                        <button
                          type="button"
                          disabled={page >= totalPages}
                          onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                          className="inline-flex min-h-[44px] items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-3 text-xs text-slate-200 disabled:opacity-40 md:min-h-0 md:py-1.5"
                        >
                          Berikutnya <ChevronRight className="h-4 w-4" aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                  )}
                </>
              )}
            </section>
          </>
        )}
      </main>

      {/* Evaluation Live Chart Modal */}
      {selectedRow && selectedRow.signals && (
        <div
          className="fixed inset-0 z-50 flex items-end justify-center bg-black/75 backdrop-blur-xs sm:items-center sm:p-4"
          role="dialog"
          aria-modal="true"
          aria-label="Evaluasi Live Chart Sinyal"
        >
          <div className="safe-bottom flex max-h-[94dvh] w-full max-w-5xl flex-col overflow-hidden rounded-t-2xl border border-slate-800 bg-[#0f1522] sm:rounded-xl">
            <div className="flex items-start justify-between gap-2 border-b border-slate-800 px-3.5 py-3 md:px-5">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <h2 className="text-sm font-semibold text-slate-100 md:text-base">
                    {selectedRow.signals.assets?.display_name ?? selectedRow.signals.assets?.symbol} —{" "}
                    <span className="capitalize">{selectedRow.signals.strategy_type}</span> ({selectedRow.signals.timeframe})
                  </h2>
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                      selectedRow.signals.direction === "LONG"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : "bg-rose-500/20 text-rose-300"
                    }`}
                  >
                    {selectedRow.signals.direction}
                  </span>
                  <span
                    className={`rounded border px-2 py-0.5 text-[10px] font-semibold ${outcomeBadgeClass(
                      selectedRow.outcome,
                      classifyStatus(selectedRow)
                    )}`}
                  >
                    {classifyStatus(selectedRow) === "TERKUNCI" ? "TERKUNCI (TP1)" : selectedRow.outcome}
                  </span>
                </div>
                <p className="mt-0.5 text-[11px] text-slate-400">
                  Skor {Math.round(selectedRow.signals.confidence_score)}/100 (Tech {Math.round(selectedRow.signals.tech_score)} • {selectedRow.signals.market === "crypto" ? "Sent" : "Fund"} {Math.round(selectedRow.signals.context_score)}) • Versi {selectedRow.signals.strategy_version}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                <Link
                  href={`/signal/${selectedRow.signal_id}?sourceProfile=${encodeURIComponent(
                    sourceProfileId
                  )}&previewProfile=${encodeURIComponent(activePreviewProfileId)}`}
                  className="inline-flex min-h-[44px] items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-3 text-xs text-slate-200 hover:bg-slate-800 sm:min-h-0 sm:py-1.5"
                >
                  <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                  <span className="hidden sm:inline">Halaman Penuh</span>
                </Link>
                <button
                  type="button"
                  onClick={() => setSelectedRow(null)}
                  aria-label="Tutup Evaluasi Chart"
                  className="inline-flex h-11 w-11 items-center justify-center rounded-lg text-slate-400 hover:bg-slate-800 hover:text-slate-100 sm:h-8 sm:w-8"
                >
                  <X className="h-5 w-5 sm:h-4 sm:w-4" aria-hidden="true" />
                </button>
              </div>
            </div>

            <div className="flex-1 space-y-3 overflow-y-auto overscroll-contain p-3.5 md:p-5">
              <ProfilePreviewBar
                market={selectedRow.signals.market}
                symbol={selectedRow.signals.assets?.symbol ?? ""}
                tier={selectedRow.signals.tier}
                sourceProfileId={sourceProfileId}
                previewProfileId={activePreviewProfileId}
                availableProfileIds={availablePreviewProfileIds}
                hasPreviewMatch={Boolean(activePreviewRow)}
                loadingPeers={loadingPeers}
                onChangePreview={setPreviewProfileId}
                onReset={() => setPreviewProfileId(sourceProfileId)}
              />

              {activePreviewRow?.signals && (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-1.5 text-[11px] text-slate-300">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-sky-400" /> Entry ({activePreviewRow.signals.entry_min}–{activePreviewRow.signals.entry_max})
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-rose-500" /> SL ({activePreviewRow.signals.stop_loss})
                  </span>
                  {previewOverlay?.bepTriggerPrice != null && (
                    <span className="inline-flex items-center gap-1.5">
                      <span className="h-2 w-2 rounded-full bg-cyan-400" /> BEP +1.5R ({previewOverlay.bepTriggerPrice})
                    </span>
                  )}
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-emerald-400" /> TP1/2/3 ({activePreviewRow.signals.tp1} / {activePreviewRow.signals.tp2} / {activePreviewRow.signals.tp3})
                  </span>
                  {previewOb.zones.length > 0 && (
                    <span className="inline-flex items-center gap-1.5">
                      <span className="h-2 w-2 rounded-sm border border-emerald-400/70 bg-emerald-500/25" /> OB Box ({previewOb.source})
                    </span>
                  )}
                </div>
              )}

              <TradingChart
                key={`${selectedRow.signal_id}-${selectedRow.signals.timeframe}`}
                tradeMarkers={previewMarkers}
                focusRange={selectedFocus}
                market={selectedRow.signals.market}
                symbol={selectedRow.signals.assets?.symbol ?? ""}
                defaultTimeframe={selectedRow.signals.timeframe}
                obZones={previewOb.zones}
                signalOverlay={previewOverlay}
              />

              <div className="grid gap-3 md:grid-cols-2">
                <section className="space-y-2 rounded-xl border border-slate-800 bg-[#121826] p-3.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="font-semibold text-slate-100">Ringkasan Masuk &amp; Exit</h3>
                    {isPreviewMode && (
                      <span className="rounded border border-emerald-500/35 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                        Profil Asli: {sourceProfileId}
                      </span>
                    )}
                  </div>
                  <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
                    <div className="rounded bg-slate-900/70 p-2">
                      <div className="text-slate-500">Harga Fill (Masuk)</div>
                      <div className="text-sky-300">{selectedRow.fill_price ?? "—"}</div>
                      <div className="text-[10px] text-slate-500">{formatWibDateTime(selectedRow.filled_at)}</div>
                    </div>
                    <div className="rounded bg-slate-900/70 p-2">
                      <div className="text-slate-500">Hasil &amp; Exit</div>
                      <div className="text-slate-100">{selectedRow.outcome}</div>
                      <div className="text-[10px] text-slate-500">{formatWibDateTime(selectedRow.exit_at ?? selectedRow.resolved_at)}</div>
                    </div>
                    <div className="rounded bg-slate-900/70 p-2">
                      <div className="text-slate-500">Realized R (Bersih)</div>
                      <div className={Number(selectedRow.realized_r ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"}>
                        {selectedRow.realized_r != null
                          ? `${Number(selectedRow.realized_r) >= 0 ? "+" : ""}${Number(selectedRow.realized_r).toFixed(3)}R`
                          : "Berjalan"}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        Gross {selectedRow.gross_r != null ? `${Number(selectedRow.gross_r).toFixed(2)}R` : "—"} • Fee {selectedRow.fees_r != null ? `${Number(selectedRow.fees_r).toFixed(3)}R` : "—"}
                      </div>
                    </div>
                    <div className="rounded bg-slate-900/70 p-2">
                      <div className="text-slate-500">MFE / MAE</div>
                      <div className="text-emerald-300">
                        {selectedRow.highest_r_reached != null ? `+${Number(selectedRow.highest_r_reached).toFixed(2)}R` : "—"}
                        {selectedRow.lowest_r_reached != null ? ` / ${Number(selectedRow.lowest_r_reached).toFixed(2)}R` : ""}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        {selectedRow.tp1_hit_at ? "TP1 ✓ " : ""}
                        {selectedRow.tp2_hit_at ? "TP2 ✓ " : ""}
                        {selectedRow.tp3_hit_at ? "TP3 ✓" : !selectedRow.tp1_hit_at ? "Belum sentuh TP1" : ""}
                      </div>
                    </div>
                  </div>
                </section>

                <section className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 text-xs">
                  <h3 className="mb-2 font-semibold text-slate-100">Analisa Awal (Rule Breakdown)</h3>
                  <ul className="space-y-1.5">
                    {(selectedRow.signals.rule_breakdown?.checks ?? []).length === 0 ? (
                      <li className="text-[11px] text-slate-500">Tidak ada catatan rule breakdown.</li>
                    ) : (
                      (selectedRow.signals.rule_breakdown?.checks ?? []).map((chk, idx) => (
                        <li key={idx} className="flex items-start gap-2 text-[11px]">
                          {chk.passed ? (
                            <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" aria-hidden="true" />
                          ) : (
                            <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" aria-hidden="true" />
                          )}
                          <div>
                            <span className="font-medium text-slate-200">[{chk.group}]</span>{" "}
                            <span className="text-slate-400">{chk.label}</span>
                          </div>
                        </li>
                      ))
                    )}
                  </ul>
                </section>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
