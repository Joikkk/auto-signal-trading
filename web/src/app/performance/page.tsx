"use client";

import { useEffect, useMemo, useState } from "react";
import { TopBar } from "@/components/TopBar";
import { getSupabaseBrowserClient } from "@/lib/supabase";

interface PerfJoinRow {
  signal_id: string;
  outcome: string;
  realized_r: number | null;
  signals: {
    market: string;
    strategy_type: string;
    confidence_score: number;
    strategy_version: string;
  } | null;
}

export default function PerformancePage() {
  const [rows, setRows] = useState<PerfJoinRow[]>([]);
  const [marketFilter, setMarketFilter] = useState<"all" | "crypto" | "idx">("all");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    const load = async () => {
      setLoading(true);
      const { data } = await supabase
        .from("signal_performance")
        .select("signal_id, outcome, realized_r, signals(market, strategy_type, confidence_score, strategy_version)")
        .order("updated_at", { ascending: false })
        .limit(500);
      setRows((data as unknown as PerfJoinRow[]) ?? []);
      setLoading(false);
    };
    void load();
  }, []);

  const stats = useMemo(() => {
    const filtered = rows.filter(
      (r) => marketFilter === "all" || r.signals?.market === marketFilter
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

    // Score bucket calibration (PRD v1.1 Sec 5.7)
    const buckets = [
      { label: "65 – 74", min: 65, max: 74.99 },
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
      fillRate: total > 0 ? (filled / total) * 100 : 0,
      winRate: filled > 0 ? (wins.length / filled) * 100 : 0,
      profitFactor: pf,
      avgR: filled > 0 ? totalR / filled : 0,
      totalR,
      buckets,
    };
  }, [rows, marketFilter]);

  return (
    <div className="min-h-screen">
      <TopBar />
      <main className="mx-auto max-w-7xl space-y-5 px-4 py-6 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-lg font-semibold text-slate-100">Auto Forward-Test Analytics</h1>
            <p className="text-slate-400">
              Pelacakan shadow otomatis seluruh sinyal terbit (exit bertahap 1/3 + BE setelah TP1, bersih setelah biaya).
            </p>
          </div>
          <div className="inline-flex rounded-lg border border-slate-800 bg-slate-900 p-0.5">
            {(["all", "crypto", "idx"] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setMarketFilter(m)}
                className={`rounded-md px-3 py-1 uppercase ${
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
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              {[
                { label: "Total / Terisi", val: `${stats.total} / ${stats.filled}` },
                { label: "Win Rate", val: `${stats.winRate.toFixed(1)}%` },
                { label: "Profit Factor", val: stats.profitFactor.toFixed(2) },
                { label: "Rata-rata R (Bersih)", val: `${stats.avgR >= 0 ? "+" : ""}${stats.avgR.toFixed(3)}R` },
                { label: "Total Kumulatif R", val: `${stats.totalR >= 0 ? "+" : ""}${stats.totalR.toFixed(2)}R` },
              ].map((card) => (
                <div key={card.label} className="rounded-xl border border-slate-800 bg-[#121826] p-4">
                  <div className="text-slate-400">{card.label}</div>
                  <div className="mt-1 font-mono text-lg font-semibold text-slate-100">{card.val}</div>
                </div>
              ))}
            </div>

            <section className="rounded-xl border border-slate-800 bg-[#121826] p-4">
              <h2 className="mb-3 text-sm font-semibold text-slate-100">Kalibrasi Skor vs Win Rate Nyata</h2>
              <table className="w-full text-left">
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
          </>
        )}
      </main>
    </div>
  );
}
