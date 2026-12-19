"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { CalendarClock, LineChart, Lock } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { TakeTradeModal } from "@/components/trades/TakeTradeModal";
import { fetchRunningAssetIds } from "@/lib/active-trades";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { SignalRow } from "@/lib/types";

function getNextTradingDateLabel(holidays: Set<string>): string {
  const now = new Date();
  const d = new Date(now.toLocaleString("en-US", { timeZone: "Asia/Jakarta" }));
  for (let i = 0; i < 14; i++) {
    d.setDate(d.getDate() + 1);
    const day = d.getDay();
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    if (day !== 0 && day !== 6 && !holidays.has(iso)) {
      return d.toLocaleDateString("id-ID", {
        weekday: "long",
        day: "2-digit",
        month: "short",
        year: "numeric",
      });
    }
  }
  return "Hari Bursa Berikutnya";
}

export default function IdxNextDayPlanPage() {
  const [signals, setSignals] = useState<SignalRow[]>([]);
  const [holidays, setHolidays] = useState<Set<string>>(new Set());
  const [setupFilter, setSetupFilter] = useState<"all" | "swing" | "breakout">("all");
  const [syariahOnly, setSyariahOnly] = useState(false);
  const [liquidOnly, setLiquidOnly] = useState(false);
  const [loading, setLoading] = useState(true);
  const [tradeModalSignal, setTradeModalSignal] = useState<SignalRow | null>(null);
  const [activeTradeAssetIds, setActiveTradeAssetIds] = useState<Set<string>>(new Set());

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) {
      setLoading(false);
      return;
    }
    const load = async () => {
      setLoading(true);
      const [sigResp, calResp, runningIds] = await Promise.all([
        supabase
          .from("signals")
          .select("*, assets(id, symbol, base_code, display_name, sector, is_liquid, is_syariah, is_fca, last_price, price_change_24h_pct)")
          .eq("market", "idx")
          .in("strategy_type", ["swing", "breakout"])
          .in("validity_status", ["IDEAL", "LATE"])
          .order("confidence_score", { ascending: false })
          .limit(250),
        supabase
          .from("market_calendar")
          .select("date")
          .eq("market", "idx")
          .eq("is_trading_day", false),
        fetchRunningAssetIds(supabase),
      ]);
      setSignals((sigResp.data as SignalRow[]) ?? []);
      setHolidays(new Set((calResp.data ?? []).map((r: { date: string }) => r.date)));
      setActiveTradeAssetIds(runningIds);
      setLoading(false);
    };
    void load();
  }, []);

  const planRows = useMemo(() => {
    const bestByAsset = new Map<string, SignalRow>();
    for (const s of signals) {
      if (s.assets?.is_fca) continue;
      if (setupFilter !== "all" && s.strategy_type !== setupFilter) continue;
      if (syariahOnly && !s.assets?.is_syariah) continue;
      if (liquidOnly && !s.assets?.is_liquid) continue;
      const existing = bestByAsset.get(s.asset_id);
      if (!existing || Number(s.confidence_score) > Number(existing.confidence_score)) {
        bestByAsset.set(s.asset_id, s);
      }
    }
    return Array.from(bestByAsset.values())
      .sort((a, b) => Number(b.confidence_score) - Number(a.confidence_score))
      .slice(0, 50);
  }, [signals, setupFilter, syariahOnly, liquidOnly]);

  const nextDateLabel = useMemo(() => getNextTradingDateLabel(holidays), [holidays]);

  return (
    <div className="min-h-screen">
      <TopBar />
      <main className="mx-auto max-w-7xl space-y-5 px-4 py-6 text-xs">
        <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-sky-500/30 bg-[#121826] p-5">
          <div>
            <div className="inline-flex items-center gap-2 text-sky-300">
              <CalendarClock className="h-4 w-4" />
              <span className="font-semibold uppercase tracking-wide">IDX Next-Day Buy Plan</span>
            </div>
            <h1 className="mt-1 text-lg font-semibold text-slate-100">
              Rencana Beli Saham BEI — {nextDateLabel}
            </h1>
            <p className="mt-1 text-slate-400">
              Hingga Top 50 saham IDX terbaik (Swing &amp; Breakout, 1 saham = 1 baris, bebas FCA). Daftar ini juga dikirim otomatis ke email setiap hari bursa pukul 18:00 WIB.
            </p>
          </div>
          <span className="rounded-lg border border-sky-500/30 bg-sky-500/10 px-3 py-1.5 font-mono text-sky-300">
            {planRows.length} / 50 saham siap pantau
          </span>
        </section>

        <section className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-800 bg-[#121826] p-3.5">
          <div className="inline-flex rounded-lg border border-slate-800 bg-slate-900 p-0.5">
            {(["all", "swing", "breakout"] as const).map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setSetupFilter(t)}
                className={`rounded-md px-3 py-1 capitalize transition ${
                  setupFilter === t
                    ? "bg-sky-500/20 text-sky-300"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {t === "all" ? "Semua Setup" : t === "swing" ? "Swing / Hold" : "Breakout"}
              </button>
            ))}
          </div>

          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-200">
            <input
              type="checkbox"
              checked={syariahOnly}
              onChange={(e) => setSyariahOnly(e.target.checked)}
              className="accent-sky-400"
            />
            Hanya Syariah (ISSI)
          </label>

          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-200">
            <input
              type="checkbox"
              checked={liquidOnly}
              onChange={(e) => setLiquidOnly(e.target.checked)}
              className="accent-emerald-400"
            />
            Hanya Likuid (≥ Rp 1M/hari)
          </label>
        </section>

        {loading ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center text-slate-400">
            Memuat IDX Next-Day Buy Plan...
          </div>
        ) : planRows.length === 0 ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center text-slate-400">
            <p className="text-sm font-medium text-slate-200">
              Belum ada saham IDX yang lolos filter ketat untuk rencana beli besok.
            </p>
            <p className="mt-1">
              Pastikan Local Runner sudah menyelesaikan siklus scan penuh 982 emiten IDX.
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-slate-800 bg-[#121826]">
            <table className="w-full text-left">
              <thead className="border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="px-3 py-3">#</th>
                  <th className="px-3 py-3">Emiten</th>
                  <th className="px-3 py-3">Setup</th>
                  <th className="px-3 py-3">Skor</th>
                  <th className="px-3 py-3">Rencana Entry / SL / TP</th>
                  <th className="px-3 py-3">Batas Batal</th>
                  <th className="px-3 py-3">Alasan Utama</th>
                  <th className="px-3 py-3 text-right">Aksi</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {planRows.map((s, idx) => {
                  const missedLevel = Number(
                    (Number(s.entry_max) + 0.45 * (Number(s.tp1) - Number(s.entry_max))).toFixed(1)
                  );
                  const mainReason =
                    (s.rule_breakdown?.checks ?? []).find((c) => c.passed)?.label ??
                    "Setup teknikal valid";
                  return (
                    <tr key={s.id} className="hover:bg-slate-800/40">
                      <td className="px-3 py-3 text-slate-500">{idx + 1}</td>
                      <td className="px-3 py-3">
                        <div className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-100">
                          <span>{s.assets?.base_code ?? s.asset_id.slice(0, 6)}</span>
                          {s.assets?.is_syariah && (
                            <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] text-sky-300">
                              ISSI
                            </span>
                          )}
                          {s.assets && !s.assets.is_liquid && (
                            <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                              Non-Likuid
                            </span>
                          )}
                          {activeTradeAssetIds.has(s.asset_id) && (
                            <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                              Sedang Di-Trade
                            </span>
                          )}
                        </div>
                        <div className="font-mono text-[11px] text-slate-500">
                          Close: {s.signal_close_price}
                        </div>
                      </td>
                      <td className="px-3 py-3 capitalize text-slate-200">
                        {s.strategy_type} ({s.timeframe})
                      </td>
                      <td className="px-3 py-3 font-mono">
                        <div className="font-semibold text-emerald-300">
                          Skor {Math.round(Number(s.confidence_score))}/100
                        </div>
                        <div className="text-[10px] text-slate-500">
                          T:{Math.round(Number(s.tech_score))} / F:{Math.round(Number(s.context_score))}
                        </div>
                      </td>
                      <td className="px-3 py-3 font-mono text-[11px]">
                        <div className="text-sky-300">Entry: {s.entry_min} – {s.entry_max}</div>
                        <div className="text-rose-400">SL: {s.stop_loss}</div>
                        <div className="text-emerald-400">
                          TP: {s.tp1} / {s.tp2} / {s.tp3}
                        </div>
                      </td>
                      <td className="px-3 py-3 font-mono text-[11px] text-amber-300">
                        &gt; {missedLevel} atau &lt; {s.stop_loss}
                      </td>
                      <td className="max-w-[220px] px-3 py-3 text-[11px] text-slate-300">
                        {mainReason}
                      </td>
                      <td className="px-3 py-3 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <Link
                            href={`/signal/${s.id}`}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] text-slate-200 hover:border-slate-500"
                          >
                            <LineChart className="h-3.5 w-3.5" /> Chart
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
                              <Lock className="h-3 w-3" /> Ambil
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
