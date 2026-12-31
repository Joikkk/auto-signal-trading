"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Building2, CalendarClock, GitCompareArrows, LineChart, Lock, Search } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { TakeTradeModal } from "@/components/trades/TakeTradeModal";
import { fetchRunningAssetIds } from "@/lib/active-trades";
import {
  buildIdxChartHref,
  parseIdxPlanFromSearch,
  saveIdxReturnHref,
  serializeIdxPlanHref,
} from "@/lib/idx-nav-state";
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
  const [searchQuery, setSearchQuery] = useState("");
  const [hydrated, setHydrated] = useState(false);
  const [loading, setLoading] = useState(true);
  const [tradeModalSignal, setTradeModalSignal] = useState<SignalRow | null>(null);
  const [activeTradeAssetIds, setActiveTradeAssetIds] = useState<Set<string>>(new Set());

  // Restore IDX Plan filters from URL on mount
  useEffect(() => {
    if (typeof window !== "undefined") {
      const parsed = parseIdxPlanFromSearch(window.location.search);
      setSetupFilter(parsed.setup);
      setSyariahOnly(parsed.syariah);
      setLiquidOnly(parsed.liquid);
      setSearchQuery(parsed.q);
    }
    setHydrated(true);
  }, []);

  const currentPlanHref = useMemo(
    () =>
      serializeIdxPlanHref({
        setup: setupFilter,
        syariah: syariahOnly,
        liquid: liquidOnly,
        q: searchQuery,
      }),
    [setupFilter, syariahOnly, liquidOnly, searchQuery]
  );

  // Persist IDX Plan filters to URL & sessionStorage for Back-navigation from charts
  useEffect(() => {
    if (!hydrated || typeof window === "undefined") return;
    window.history.replaceState(window.history.state, "", currentPlanHref);
    saveIdxReturnHref(currentPlanHref);
  }, [hydrated, currentPlanHref]);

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
    const needle = searchQuery.trim().toUpperCase();
    const bestByAsset = new Map<string, SignalRow>();
    for (const s of signals) {
      if (s.assets?.is_fca) continue;
      if (setupFilter !== "all" && s.strategy_type !== setupFilter) continue;
      if (syariahOnly && !s.assets?.is_syariah) continue;
      if (liquidOnly && !s.assets?.is_liquid) continue;
      if (needle) {
        const hay = `${s.assets?.base_code ?? ""} ${s.assets?.symbol ?? ""} ${s.assets?.display_name ?? ""}`.toUpperCase();
        if (!hay.includes(needle)) continue;
      }
      const existing = bestByAsset.get(s.asset_id);
      if (!existing || Number(s.confidence_score) > Number(existing.confidence_score)) {
        bestByAsset.set(s.asset_id, s);
      }
    }
    return Array.from(bestByAsset.values())
      .sort((a, b) => Number(b.confidence_score) - Number(a.confidence_score))
      .slice(0, 50);
  }, [signals, setupFilter, syariahOnly, liquidOnly, searchQuery]);

  const nextDateLabel = useMemo(() => getNextTradingDateLabel(holidays), [holidays]);

  return (
    <div className="min-h-dvh">
      <TopBar />
      <main className="mx-auto max-w-7xl space-y-3 px-3 py-3 text-xs md:space-y-5 md:px-4 md:py-6">
        <section className="flex flex-col gap-3 rounded-xl border border-sky-500/30 bg-[#121826] p-4 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between md:p-5">
          <div className="min-w-0">
            <div className="inline-flex items-center gap-2 text-sky-300">
              <CalendarClock className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span className="font-semibold uppercase tracking-wide">IDX Next-Day Buy Plan</span>
            </div>
            <h1 className="mt-1 text-base font-semibold text-slate-100 md:text-lg">
              Rencana Beli Saham BEI — {nextDateLabel}
            </h1>
            <p className="mt-1 leading-relaxed text-slate-400">
              Hingga Top 50 saham IDX terbaik (Swing &amp; Breakout, 1 saham = 1 baris, bebas FCA). Daftar ini juga dikirim otomatis ke email setiap hari bursa pukul 18:00 WIB.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Link
              href="/idx/broksum"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200"
            >
              <Building2 className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              Broksum
            </Link>
            <Link
              href="/idx/compare"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200"
            >
              <GitCompareArrows className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              Compare
            </Link>
            <span className="w-fit shrink-0 rounded-lg border border-sky-500/30 bg-sky-500/10 px-3 py-1.5 font-mono text-sky-300">
              {planRows.length} / 50 saham siap pantau
            </span>
          </div>
        </section>

        <section className="space-y-2.5 rounded-xl border border-slate-800 bg-[#121826] p-3 md:flex md:flex-wrap md:items-center md:gap-3 md:space-y-0 md:p-3.5">
          <div className="relative min-w-[180px] flex-1 md:max-w-[220px]">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Cari emiten (BBCA, DSSA)..."
              className="h-9 w-full rounded-lg border border-slate-700 bg-slate-900 pl-8 pr-2.5 font-mono text-xs text-slate-100 placeholder:font-sans placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
            />
          </div>

          <div
            className="grid grid-cols-3 gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5 md:inline-flex"
            role="tablist"
            aria-label="Filter Setup IDX"
          >
            {(["all", "swing", "breakout"] as const).map((t) => (
              <button
                key={t}
                type="button"
                role="tab"
                aria-selected={setupFilter === t}
                onClick={() => setSetupFilter(t)}
                className={`min-h-[44px] rounded-md px-2 py-1.5 text-[11px] font-medium capitalize transition md:min-h-0 md:px-3 md:py-1 md:text-xs ${
                  setupFilter === t
                    ? "bg-sky-500/20 text-sky-300"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {t === "all" ? "Semua" : t === "swing" ? "Swing" : "Breakout"}
              </button>
            ))}
          </div>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 md:flex md:items-center md:gap-3">
            <label className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-200 md:min-h-0">
              <input
                type="checkbox"
                checked={syariahOnly}
                onChange={(e) => setSyariahOnly(e.target.checked)}
                className="h-4 w-4 accent-sky-400 md:h-3.5 md:w-3.5"
              />
              Hanya Syariah (ISSI)
            </label>

            <label className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-200 md:min-h-0">
              <input
                type="checkbox"
                checked={liquidOnly}
                onChange={(e) => setLiquidOnly(e.target.checked)}
                className="h-4 w-4 accent-emerald-400 md:h-3.5 md:w-3.5"
              />
              Likuid (≥ Rp 1M/hari)
            </label>
          </div>
        </section>

        {loading ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center text-slate-400">
            Memuat IDX Next-Day Buy Plan...
          </div>
        ) : planRows.length === 0 ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-6 text-center text-slate-400 md:p-8">
            <p className="text-sm font-medium text-slate-200">
              Belum ada saham IDX yang lolos filter ketat untuk rencana beli besok.
            </p>
            <p className="mt-1">
              Pastikan Local Runner sudah menyelesaikan siklus scan penuh 982 emiten IDX.
            </p>
          </div>
        ) : (
          <>
            {/* Mobile Card Stack */}
            <div className="space-y-3 md:hidden">
              {planRows.map((s, idx) => {
                const missedLevel = Number(
                  (Number(s.entry_max) + 0.45 * (Number(s.tp1) - Number(s.entry_max))).toFixed(1)
                );
                const mainReason =
                  (s.rule_breakdown?.checks ?? []).find((c) => c.passed)?.label ??
                  "Setup teknikal valid";
                return (
                  <article
                    key={s.id}
                    className="space-y-2.5 rounded-xl border border-slate-800 bg-[#121826] p-3.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono text-[11px] text-slate-500">#{idx + 1}</span>
                          <span className="text-sm font-bold text-slate-100">
                            {s.assets?.base_code ?? s.asset_id.slice(0, 6)}
                          </span>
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
                              Di-Trade
                            </span>
                          )}
                        </div>
                        <div className="mt-0.5 text-[11px] text-slate-400">
                          <span className="capitalize">
                            {s.strategy_type} ({s.timeframe})
                          </span>{" "}
                          • Close <span className="font-mono text-slate-200">{s.signal_close_price}</span>
                        </div>
                      </div>
                      <div className="shrink-0 text-right font-mono">
                        <div className="text-sm font-bold text-emerald-300">
                          {Math.round(Number(s.confidence_score))}
                          <span className="text-[10px] font-normal text-slate-500">/100</span>
                        </div>
                        <div className="text-[10px] text-slate-500">
                          T:{Math.round(Number(s.tech_score))} F:{Math.round(Number(s.context_score))}
                        </div>
                      </div>
                    </div>

                    <div className="grid grid-cols-2 gap-1.5 rounded-lg border border-slate-800/80 bg-slate-900/70 p-2 font-mono text-[11px]">
                      <div>
                        <div className="text-[10px] text-slate-500">Entry</div>
                        <div className="text-sky-300">
                          {s.entry_min} – {s.entry_max}
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-slate-500">SL</div>
                        <div className="text-rose-400">{s.stop_loss}</div>
                      </div>
                      <div>
                        <div className="text-[10px] text-slate-500">TP1 / TP2 / TP3</div>
                        <div className="text-emerald-400">
                          {s.tp1} / {s.tp2} / {s.tp3}
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-slate-500">Batas Batal</div>
                        <div className="text-amber-300">
                          &gt;{missedLevel} / &lt;{s.stop_loss}
                        </div>
                      </div>
                    </div>

                    <p className="text-[11px] leading-snug text-slate-300">{mainReason}</p>

                    <div className="grid grid-cols-2 gap-2">
                      <Link
                        href={buildIdxChartHref(
                          s.assets?.base_code ?? s.assets?.symbol ?? "",
                          currentPlanHref
                        )}
                        onClick={() => saveIdxReturnHref(currentPlanHref)}
                        className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 text-xs font-medium text-slate-200 active:bg-slate-800"
                      >
                        <LineChart className="h-4 w-4 text-sky-400" aria-hidden="true" /> Chart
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
              aria-label="Tabel IDX Next-Day Buy Plan"
              className="hidden overflow-x-auto rounded-xl border border-slate-800 bg-[#121826] md:block"
            >
              <table className="w-full text-left">
                <thead className="sticky top-0 border-b border-slate-800 bg-[#121826] text-slate-400">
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
                              href={buildIdxChartHref(
                                s.assets?.base_code ?? s.assets?.symbol ?? "",
                                currentPlanHref
                              )}
                              onClick={() => saveIdxReturnHref(currentPlanHref)}
                              className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] text-slate-200 hover:border-slate-500"
                            >
                              <LineChart className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" /> Chart
                            </Link>
                            <Link
                              href={`/idx/broksum?mode=ticker&ticker=${encodeURIComponent(
                                (s.assets?.base_code ?? s.assets?.symbol ?? "").replace(/\.JK$/i, "")
                              )}`}
                              className="inline-flex items-center gap-1 rounded-md border border-sky-500/35 bg-sky-500/10 px-2 py-1.5 text-[11px] text-sky-200 hover:bg-sky-500/20"
                            >
                              Broksum
                            </Link>
                            <Link
                              href={`/signal/${s.id}`}
                              className="inline-flex items-center gap-1 rounded-md border border-slate-800 bg-slate-900/70 px-2 py-1.5 text-[11px] text-slate-300 hover:border-slate-600"
                            >
                              Detail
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
