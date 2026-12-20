"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { CheckCircle2, Download, ExternalLink, LineChart, X, XCircle } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { TradingChart } from "@/components/chart/TradingChart";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { ChartZoneOverlay, Market } from "@/lib/types";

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
  gross_r: number | null;
  fees_r: number | null;
  realized_r: number | null;
  resolved_at: string | null;
  updated_at: string | null;
  signals: {
    id: string;
    market: Market;
    strategy_type: string;
    direction: "LONG" | "SHORT";
    timeframe: string;
    confidence_score: number;
    tech_score: number;
    context_score: number;
    strategy_version: string;
    entry_min: number;
    entry_max: number;
    stop_loss: number;
    tp1: number;
    tp2: number;
    tp3: number;
    initial_rr: number;
    created_at: string;
    rule_breakdown: {
      checks?: Array<{ group: string; label: string; passed: boolean }>;
    } | null;
    chart_overlays: {
      support_zones?: ChartZoneOverlay[];
      resistance_zones?: ChartZoneOverlay[];
    } | null;
    assets: {
      symbol: string;
      base_code: string;
      display_name: string;
      last_price: number | null;
    } | null;
  } | null;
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

function outcomeBadgeClass(outcome: string): string {
  if (outcome === "TP3") return "border-emerald-500/40 bg-emerald-500/20 text-emerald-300";
  if (outcome === "TP1_BE" || outcome === "TP2_BE") {
    return "border-amber-500/40 bg-amber-500/15 text-amber-300";
  }
  if (outcome === "SL") return "border-rose-500/40 bg-rose-500/15 text-rose-300";
  return "border-slate-700 bg-slate-800 text-slate-300";
}

function exitSummaryText(row: PerfJoinRow): string {
  const sig = row.signals;
  if (!sig) return row.outcome;
  if (row.outcome === "SL") return `Kena SL (${sig.stop_loss})`;
  if (row.outcome === "TP1_BE") return `Hit TP1 (${sig.tp1}) → BEP (${row.fill_price ?? sig.entry_max})`;
  if (row.outcome === "TP2_BE") return `Hit TP1 & TP2 (${sig.tp2}) → BEP (${row.fill_price ?? sig.entry_max})`;
  if (row.outcome === "TP3") return `Full Target TP3 (${sig.tp3})`;
  if (row.outcome === "TIMEOUT") return "Tutup Timeout";
  return row.outcome;
}

export default function PerformancePage() {
  const [rows, setRows] = useState<PerfJoinRow[]>([]);
  const [marketFilter, setMarketFilter] = useState<"all" | "crypto" | "idx">("all");
  const [outcomeFilter, setOutcomeFilter] = useState<"all" | "sl" | "tp">("all");
  const [selectedRow, setSelectedRow] = useState<PerfJoinRow | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    const load = async () => {
      setLoading(true);
      const { data } = await supabase
        .from("signal_performance")
        .select(
          "signal_id, outcome, fill_price, filled_at, tp1_hit_at, tp2_hit_at, tp3_hit_at, exit_at, highest_r_reached, gross_r, fees_r, realized_r, resolved_at, updated_at, signals(id, market, strategy_type, direction, timeframe, confidence_score, tech_score, context_score, strategy_version, entry_min, entry_max, stop_loss, tp1, tp2, tp3, initial_rr, created_at, rule_breakdown, chart_overlays, assets(symbol, base_code, display_name, last_price))"
        )
        .order("updated_at", { ascending: false })
        .limit(500);
      setRows((data as unknown as PerfJoinRow[]) ?? []);
      setLoading(false);
    };
    void load();
  }, []);

  const stats = useMemo(() => {
    const filtered = rows.filter(
      (r) =>
        (marketFilter === "all" || r.signals?.market === marketFilter) &&
        Number(r.signals?.confidence_score ?? 0) >= 75
    );
    const resolved = filtered.filter(
      (r) => !["PENDING", "OPEN", "NO_FILL"].includes(r.outcome) && r.realized_r != null
    );
    const total = filtered.length;
    const filled = resolved.length;
    const wins = resolved.filter((r) => Number(r.realized_r) > 0);
    const losses = resolved.filter((r) => Number(r.realized_r) <= 0);
    const grossWin = wins.reduce((acc, r) => acc + Number(r.realized_r), 0);
    const grossLoss = Math.abs(losses.reduce((acc, r) => acc + Number(r.realized_r), 0));
    const totalR = resolved.reduce((acc, r) => acc + Number(r.realized_r), 0);
    const pf = grossLoss > 0 ? grossWin / grossLoss : grossWin > 0 ? 99 : 0;

    // Score bucket calibration for >= 75 signals only (matches KPI cards 1:1)
    const buckets = [
      { label: "75 – 84", min: 75, max: 84.99 },
      { label: "85+", min: 85, max: 100 },
    ].map((b) => {
      const sub = resolved.filter((r) => {
        const sc = Number(r.signals?.confidence_score ?? 0);
        return sc >= b.min && sc <= b.max;
      });
      const w = sub.filter((r) => Number(r.realized_r) > 0).length;
      return {
        label: b.label,
        count: sub.length,
        winRate: sub.length > 0 ? (w / sub.length) * 100 : 0,
        avgR: sub.length > 0 ? sub.reduce((a, r) => a + Number(r.realized_r), 0) / sub.length : 0,
      };
    });

    return {
      total,
      filled,
      resolved,
      slCount: resolved.filter((r) => r.outcome === "SL").length,
      tpCount: resolved.filter((r) => ["TP1_BE", "TP2_BE", "TP3"].includes(r.outcome)).length,
      fillRate: total > 0 ? (filled / total) * 100 : 0,
      winRate: filled > 0 ? (wins.length / filled) * 100 : 0,
      profitFactor: pf,
      avgR: filled > 0 ? totalR / filled : 0,
      totalR,
      buckets,
    };
  }, [rows, marketFilter]);

  const visibleResolved = useMemo(() => {
    return stats.resolved.filter((r) => {
      if (outcomeFilter === "sl") return r.outcome === "SL";
      if (outcomeFilter === "tp") return ["TP1_BE", "TP2_BE", "TP3"].includes(r.outcome);
      return true;
    });
  }, [stats.resolved, outcomeFilter]);

  const handleExportCsv = () => {
    if (visibleResolved.length === 0) return;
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
      "fill_price",
      "highest_r_reached",
      "gross_r",
      "fees_r",
      "realized_r",
      "filled_at",
      "exit_at",
      "created_at",
    ];
    const lines = [headers.join(",")];
    for (const r of visibleResolved) {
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
          r.fill_price,
          r.highest_r_reached,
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
    a.download = `auto-signal-performance-${marketFilter}-${outcomeFilter}-${dateTag}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  return (
    <div className="min-h-dvh">
      <TopBar />
      <main className="mx-auto max-w-7xl space-y-4 px-3 py-3 text-xs md:space-y-5 md:px-4 md:py-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
          <div>
            <h1 className="text-base font-semibold text-slate-100 md:text-lg">Auto Forward-Test Analytics</h1>
            <p className="text-slate-400">
              Hanya menghitung sinyal dengan <strong>Skor Gabungan ≥ 75/100</strong> (sinyal ≥ 65 tetap tampil di papan sinyal; trade aktif tidak dihapus). Exit bertahap 1/3 + BE setelah TP1, bersih setelah biaya.
            </p>
          </div>
          <div
            className="grid grid-cols-3 gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5 sm:inline-flex"
            role="tablist"
            aria-label="Filter Pasar Performa"
          >
            {(["all", "crypto", "idx"] as const).map((m) => (
              <button
                key={m}
                type="button"
                role="tab"
                aria-selected={marketFilter === m}
                onClick={() => setMarketFilter(m)}
                className={`min-h-[44px] rounded-md px-3 py-1.5 uppercase transition md:min-h-0 md:py-1 ${
                  marketFilter === m
                    ? "bg-emerald-500/20 text-emerald-300"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {m === "all" ? "Semua" : m}
              </button>
            ))}
          </div>
        </div>

        {loading ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center text-slate-400">
            Memuat statistik forward-test...
          </div>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-2.5 md:gap-3 lg:grid-cols-5">
              {[
                { label: "Total / Terisi", val: `${stats.total} / ${stats.filled}` },
                { label: "Win Rate", val: `${stats.winRate.toFixed(1)}%` },
                { label: "Profit Factor", val: stats.profitFactor.toFixed(2) },
                { label: "Rata-rata R (Bersih)", val: `${stats.avgR >= 0 ? "+" : ""}${stats.avgR.toFixed(3)}R` },
                { label: "Total Kumulatif R", val: `${stats.totalR >= 0 ? "+" : ""}${stats.totalR.toFixed(2)}R` },
              ].map((card, i) => (
                <div
                  key={card.label}
                  className={`rounded-xl border border-slate-800 bg-[#121826] p-3.5 md:p-4 ${
                    i === 4 ? "col-span-2 lg:col-span-1" : ""
                  }`}
                >
                  <div className="text-[11px] text-slate-400">{card.label}</div>
                  <div className="mt-1 font-mono text-base font-semibold text-slate-100 md:text-lg">
                    {card.val}
                  </div>
                </div>
              ))}
            </div>

            <section className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 md:p-4">
              <h2 className="mb-3 text-sm font-semibold text-slate-100">Kalibrasi Skor vs Win Rate Nyata</h2>

              {/* Mobile Compact List */}
              <div className="space-y-2 md:hidden">
                {stats.buckets.map((b) => (
                  <div
                    key={b.label}
                    className="flex items-center justify-between gap-2 rounded-lg border border-slate-800/80 bg-slate-900/60 p-3 font-mono"
                  >
                    <div>
                      <div className="text-xs font-semibold text-slate-200">Skor {b.label}</div>
                      <div className="text-[11px] text-slate-400">{b.count} sampel terisi</div>
                    </div>
                    <div className="text-right">
                      <div className="text-xs font-semibold text-emerald-300">
                        WR {b.winRate.toFixed(1)}%
                      </div>
                      <div className="text-[11px] text-slate-300">
                        {b.avgR >= 0 ? "+" : ""}
                        {b.avgR.toFixed(3)}R
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              {/* Desktop Table */}
              <table className="hidden w-full text-left md:table">
                <thead className="border-b border-slate-800 text-slate-400">
                  <tr>
                    <th className="py-2">Rentang Skor</th>
                    <th className="py-2">Sampel Terisi</th>
                    <th className="py-2">Win Rate</th>
                    <th className="py-2 text-right">Rata-rata R</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 font-mono">
                  {stats.buckets.map((b) => (
                    <tr key={b.label}>
                      <td className="py-2.5 text-slate-200">Skor {b.label}</td>
                      <td className="py-2.5 text-slate-300">{b.count}</td>
                      <td className="py-2.5 text-emerald-300">{b.winRate.toFixed(1)}%</td>
                      <td className="py-2.5 text-right text-slate-200">
                        {b.avgR >= 0 ? "+" : ""}
                        {b.avgR.toFixed(3)}R
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>

            {/* Resolved Signals Evaluation List */}
            <section className="space-y-3 rounded-xl border border-slate-800 bg-[#121826] p-3.5 md:p-4">
              <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <h2 className="text-sm font-semibold text-slate-100">
                    Riwayat Evaluasi Sinyal Selesai ({visibleResolved.length})
                  </h2>
                  <p className="text-[11px] text-slate-400">
                    Klik <strong>Evaluasi Chart</strong> untuk melihat Live Chart lengkap dengan garis Entry / SL / TP &amp; analisa awal.
                  </p>
                </div>

                <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                  <div
                    className="grid grid-cols-3 gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5 sm:inline-flex"
                    role="tablist"
                    aria-label="Filter Hasil Sinyal"
                  >
                    {[
                      { id: "all", label: `Semua (${stats.filled})` },
                      { id: "sl", label: `SL (${stats.slCount})` },
                      { id: "tp", label: `TP/BEP (${stats.tpCount})` },
                    ].map((tab) => (
                      <button
                        key={tab.id}
                        type="button"
                        role="tab"
                        aria-selected={outcomeFilter === tab.id}
                        onClick={() => setOutcomeFilter(tab.id as "all" | "sl" | "tp")}
                        className={`min-h-[44px] rounded-md px-2.5 py-1.5 text-[11px] font-medium transition md:min-h-0 md:py-1 ${
                          outcomeFilter === tab.id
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
                    disabled={visibleResolved.length === 0}
                    className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-[11px] font-medium text-slate-200 transition hover:border-emerald-500/40 hover:text-emerald-300 active:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40 md:min-h-0"
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" /> Export CSV
                  </button>
                </div>
              </div>

              {visibleResolved.length === 0 ? (
                <div className="rounded-lg border border-slate-800/80 bg-slate-900/50 p-6 text-center text-slate-400">
                  Belum ada sinyal selesai di kategori ini.
                </div>
              ) : (
                <>
                  {/* Mobile Card Stack */}
                  <div className="space-y-2.5 md:hidden">
                    {visibleResolved.map((r) => {
                      const s = r.signals;
                      if (!s) return null;
                      const realized = Number(r.realized_r ?? 0);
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
                                <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${outcomeBadgeClass(r.outcome)}`}>
                                  {r.outcome}
                                </span>
                              </div>
                              <div className="mt-0.5 text-[11px] text-slate-400">
                                <span className="capitalize">{s.strategy_type}</span> ({s.timeframe}) • Skor{" "}
                                <strong className="font-mono text-slate-200">{Math.round(s.confidence_score)}</strong>
                              </div>
                            </div>
                            <div className="shrink-0 text-right font-mono">
                              <div className={`text-sm font-bold ${realized >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                                {realized >= 0 ? "+" : ""}
                                {realized.toFixed(2)}R
                              </div>
                              {r.highest_r_reached != null && (
                                <div className="text-[10px] text-slate-500">
                                  Peak +{Number(r.highest_r_reached).toFixed(2)}R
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
                            <span>{formatWibDateTime(r.exit_at ?? r.resolved_at)}</span>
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
                    aria-label="Tabel Riwayat Evaluasi Sinyal Selesai"
                    className="hidden overflow-x-auto md:block"
                  >
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-slate-800 text-slate-400">
                        <tr>
                          <th className="px-3 py-2.5">Pair &amp; Strategi</th>
                          <th className="px-3 py-2.5">Skor</th>
                          <th className="px-3 py-2.5">Plan Awal (Entry / SL / TP1)</th>
                          <th className="px-3 py-2.5">Masuk &amp; Exit</th>
                          <th className="px-3 py-2.5">Hasil</th>
                          <th className="px-3 py-2.5 text-right">Realized R</th>
                          <th className="px-3 py-2.5 text-right">Aksi</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/70">
                        {visibleResolved.map((r) => {
                          const s = r.signals;
                          if (!s) return null;
                          const realized = Number(r.realized_r ?? 0);
                          return (
                            <tr key={r.signal_id} className="hover:bg-slate-800/40">
                              <td className="px-3 py-2.5">
                                <div className="flex items-center gap-1.5 font-semibold text-slate-100">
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
                                <span className={`inline-block rounded border px-2 py-0.5 text-[11px] font-semibold ${outcomeBadgeClass(r.outcome)}`}>
                                  {r.outcome}
                                </span>
                                {r.highest_r_reached != null && (
                                  <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                                    Peak +{Number(r.highest_r_reached).toFixed(2)}R
                                  </div>
                                )}
                              </td>
                              <td
                                className={`px-3 py-2.5 text-right font-mono font-semibold ${
                                  realized >= 0 ? "text-emerald-400" : "text-rose-400"
                                }`}
                              >
                                {realized >= 0 ? "+" : ""}
                                {realized.toFixed(2)}R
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
            {/* Modal Header */}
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
                  <span className={`rounded border px-2 py-0.5 text-[10px] font-semibold ${outcomeBadgeClass(selectedRow.outcome)}`}>
                    {selectedRow.outcome}
                  </span>
                </div>
                <p className="mt-0.5 text-[11px] text-slate-400">
                  Skor {Math.round(selectedRow.signals.confidence_score)}/100 (Tech {Math.round(selectedRow.signals.tech_score)} • {selectedRow.signals.market === "crypto" ? "Sent" : "Fund"} {Math.round(selectedRow.signals.context_score)}) • Terbit {formatWibDateTime(selectedRow.signals.created_at)}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                <Link
                  href={`/signal/${selectedRow.signal_id}`}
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

            {/* Modal Scrollable Body */}
            <div className="flex-1 space-y-3 overflow-y-auto overscroll-contain p-3.5 md:p-5">
              {/* Chart Overlay Legend */}
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-1.5 text-[11px] text-slate-300">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-sky-400" /> Entry ({selectedRow.signals.entry_min}–{selectedRow.signals.entry_max})
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-rose-500" /> SL ({selectedRow.signals.stop_loss})
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-emerald-400" /> TP1/2/3 ({selectedRow.signals.tp1} / {selectedRow.signals.tp2} / {selectedRow.signals.tp3})
                </span>
              </div>

              {/* Live Chart with Entry / SL / TP & S&R Marks */}
              <TradingChart
                key={`${selectedRow.signal_id}-${selectedRow.signals.timeframe}`}
                market={selectedRow.signals.market}
                symbol={selectedRow.signals.assets?.symbol ?? ""}
                defaultTimeframe={selectedRow.signals.timeframe}
                signalOverlay={{
                  entryMin: Number(selectedRow.signals.entry_min),
                  entryMax: Number(selectedRow.signals.entry_max),
                  stopLoss: Number(selectedRow.signals.stop_loss),
                  tp1: Number(selectedRow.signals.tp1),
                  tp2: Number(selectedRow.signals.tp2),
                  tp3: Number(selectedRow.signals.tp3),
                  supportZones: selectedRow.signals.chart_overlays?.support_zones,
                  resistanceZones: selectedRow.signals.chart_overlays?.resistance_zones,
                }}
              />

              {/* Execution & Rule Breakdown Grid */}
              <div className="grid gap-3 md:grid-cols-2">
                <section className="space-y-2 rounded-xl border border-slate-800 bg-[#121826] p-3.5 text-xs">
                  <h3 className="font-semibold text-slate-100">Ringkasan Masuk &amp; Exit</h3>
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
                          : "—"}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        Gross {selectedRow.gross_r != null ? `${Number(selectedRow.gross_r).toFixed(2)}R` : "—"} • Fee {selectedRow.fees_r != null ? `${Number(selectedRow.fees_r).toFixed(3)}R` : "—"}
                      </div>
                    </div>
                    <div className="rounded bg-slate-900/70 p-2">
                      <div className="text-slate-500">Peak R Tercapai</div>
                      <div className="text-emerald-300">
                        {selectedRow.highest_r_reached != null ? `+${Number(selectedRow.highest_r_reached).toFixed(2)}R` : "—"}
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
