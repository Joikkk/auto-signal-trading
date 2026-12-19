"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Lock } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { ActiveTradeRow } from "@/lib/types";

const RUNNING = new Set(["OPEN", "HIT_TP1", "HIT_TP2"]);

export default function TradesPage() {
  const [trades, setTrades] = useState<ActiveTradeRow[]>([]);
  const [loading, setLoading] = useState(true);

  const loadTrades = async () => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    setLoading(true);
    const { data } = await supabase
      .from("active_trades")
      .select("*, assets(symbol, base_code, last_price)")
      .order("opened_at", { ascending: false });
    setTrades((data as ActiveTradeRow[]) ?? []);
    setLoading(false);
  };

  useEffect(() => {
    void loadTrades();
  }, []);

  const closeManual = async (t: ActiveTradeRow) => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    const closePx = Number(t.assets?.last_price ?? t.actual_entry_price);
    const entry = Number(t.actual_entry_price);
    const pnl =
      t.direction === "LONG"
        ? ((closePx - entry) / entry) * 100
        : ((entry - closePx) / entry) * 100;

    await supabase
      .from("active_trades")
      .update({
        status: "CLOSED_MANUAL",
        close_price: closePx,
        realized_pnl_pct: Number(pnl.toFixed(3)),
        closed_at: new Date().toISOString(),
      })
      .eq("id", t.id);
    void loadTrades();
  };

  const running = trades.filter((t) => RUNNING.has(t.status));
  const closed = trades.filter((t) => !RUNNING.has(t.status));

  return (
    <div className="min-h-dvh">
      <TopBar />
      <main className="mx-auto max-w-7xl space-y-4 px-3 py-3 text-xs md:space-y-6 md:px-4 md:py-6">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h1 className="text-base font-semibold text-slate-100 md:text-lg">Active Trades &amp; Trade Journal</h1>
            <p className="text-slate-400">
              Posisi yang dikunci permanen dari sinyal — tidak pernah ter-reset oleh sinyal baru.
            </p>
          </div>
          <span className="w-fit shrink-0 rounded-md border border-slate-800 bg-slate-900 px-3 py-1.5 font-mono text-slate-300">
            {running.length} berjalan • {closed.length} selesai
          </span>
        </div>

        {loading ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center text-slate-400">
            Memuat trade journal...
          </div>
        ) : running.length === 0 ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-6 text-center text-slate-400 md:p-8">
            Belum ada posisi aktif. Klik <strong>Ambil Trade</strong> pada sinyal di{" "}
            <Link href="/" className="text-emerald-400 underline">Board</Link>.
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2 md:gap-4">
            {running.map((t) => {
              const livePx = Number(t.assets?.last_price ?? t.actual_entry_price);
              const entry = Number(t.actual_entry_price);
              const floatPct =
                t.direction === "LONG"
                  ? ((livePx - entry) / entry) * 100
                  : ((entry - livePx) / entry) * 100;
              return (
                <article
                  key={t.id}
                  className="space-y-3 rounded-xl border border-slate-800 bg-[#121826] p-3.5 md:p-4"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Lock className="h-3.5 w-3.5 shrink-0 text-emerald-400" aria-hidden="true" />
                      <strong className="text-sm text-slate-100">
                        {t.assets?.base_code ?? t.asset_id.slice(0, 6)}
                      </strong>
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                          t.direction === "LONG"
                            ? "bg-emerald-500/20 text-emerald-300"
                            : "bg-rose-500/20 text-rose-300"
                        }`}
                      >
                        {t.direction} {t.leverage > 1 ? `${t.leverage}x` : ""}
                      </span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                        {t.status}
                      </span>
                    </div>
                    <span
                      className={`shrink-0 font-mono text-sm font-semibold ${
                        floatPct >= 0 ? "text-emerald-400" : "text-rose-400"
                      }`}
                    >
                      {floatPct >= 0 ? "+" : ""}
                      {floatPct.toFixed(2)}%
                    </span>
                  </div>

                  {t.has_reversal_warning && (
                    <div className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 p-2 text-[11px] text-amber-300">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>{t.reversal_note ?? "Reversal / Exit Warning terdeteksi."}</span>
                    </div>
                  )}

                  <div className="grid grid-cols-2 gap-2 rounded-lg border border-slate-800/80 bg-slate-900/60 p-2.5 font-mono text-[11px] text-slate-300">
                    <div>Entry: <span className="text-sky-300">{t.actual_entry_price}</span></div>
                    <div>Live: <span className="text-slate-100">{livePx}</span></div>
                    <div>SL: <span className="text-rose-400">{t.locked_sl}</span></div>
                    <div>TP1/2/3: <span className="text-emerald-400">{t.locked_tp1} / {t.locked_tp2} / {t.locked_tp3}</span></div>
                    {t.position_size != null && (
                      <div>Ukuran: {t.position_size} {t.market === "idx" ? "lot" : "unit"}</div>
                    )}
                    {t.liquidation_price != null && (
                      <div>Likuidasi: <span className="text-amber-300">{t.liquidation_price}</span></div>
                    )}
                  </div>

                  {t.notes && <p className="text-[11px] text-slate-400">Catatan: {t.notes}</p>}

                  <div className="grid grid-cols-2 gap-2 pt-1 sm:flex sm:justify-end">
                    {t.signal_id && (
                      <Link
                        href={`/signal/${t.signal_id}`}
                        className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-slate-700 px-3 text-xs font-medium text-slate-300 hover:bg-slate-800 active:bg-slate-800 md:min-h-0 md:rounded-md md:px-2.5 md:py-1 md:text-[11px]"
                      >
                        Lihat Chart
                      </Link>
                    )}
                    <button
                      type="button"
                      onClick={() => void closeManual(t)}
                      className={`inline-flex min-h-[44px] items-center justify-center rounded-lg bg-slate-800 px-3 text-xs font-medium text-slate-200 hover:bg-rose-500/20 hover:text-rose-300 active:bg-rose-500/25 md:min-h-0 md:rounded-md md:px-2.5 md:py-1 md:text-[11px] ${
                        t.signal_id ? "" : "col-span-2"
                      }`}
                    >
                      Tutup Manual
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        )}

        {closed.length > 0 && (
          <section className="space-y-2.5">
            <h2 className="text-sm font-semibold text-slate-200">Riwayat Trade Selesai</h2>

            {/* Mobile Card List */}
            <div className="space-y-2.5 md:hidden">
              {closed.map((t) => (
                <article
                  key={t.id}
                  className="flex items-center justify-between gap-3 rounded-xl border border-slate-800 bg-[#121826] p-3"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-sm font-semibold text-slate-100">
                        {t.assets?.base_code ?? t.asset_id.slice(0, 6)}
                      </span>
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                          t.direction === "LONG"
                            ? "bg-emerald-500/20 text-emerald-300"
                            : "bg-rose-500/20 text-rose-300"
                        }`}
                      >
                        {t.direction}
                      </span>
                      <span className="inline-flex items-center gap-1 text-[10px] text-slate-400">
                        <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                        {t.status}
                      </span>
                    </div>
                    <div className="mt-1 font-mono text-[11px] text-slate-400">
                      {t.actual_entry_price} → {t.close_price ?? "—"}
                    </div>
                  </div>
                  <div
                    className={`shrink-0 font-mono text-sm font-semibold ${
                      (t.realized_pnl_pct ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"
                    }`}
                  >
                    {t.realized_pnl_pct != null
                      ? `${t.realized_pnl_pct >= 0 ? "+" : ""}${t.realized_pnl_pct.toFixed(2)}%`
                      : "—"}
                  </div>
                </article>
              ))}
            </div>

            {/* Desktop Table */}
            <div
              tabIndex={0}
              role="region"
              aria-label="Tabel Riwayat Trade Selesai"
              className="hidden overflow-x-auto rounded-xl border border-slate-800 bg-[#121826] md:block"
            >
              <table className="w-full text-left text-xs">
                <thead className="sticky top-0 border-b border-slate-800 bg-[#121826] text-slate-400">
                  <tr>
                    <th className="px-4 py-2.5">Aset</th>
                    <th className="px-4 py-2.5">Arah</th>
                    <th className="px-4 py-2.5">Entry → Close</th>
                    <th className="px-4 py-2.5">Status</th>
                    <th className="px-4 py-2.5 text-right">Realized PnL</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {closed.map((t) => (
                    <tr key={t.id}>
                      <td className="px-4 py-2.5 font-semibold text-slate-200">
                        {t.assets?.base_code ?? t.asset_id.slice(0, 6)}
                      </td>
                      <td className="px-4 py-2.5">{t.direction}</td>
                      <td className="px-4 py-2.5 font-mono">
                        {t.actual_entry_price} → {t.close_price ?? "—"}
                      </td>
                      <td className="px-4 py-2.5">
                        <span className="inline-flex items-center gap-1">
                          <CheckCircle2 className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                          {t.status}
                        </span>
                      </td>
                      <td
                        className={`px-4 py-2.5 text-right font-mono font-semibold ${
                          (t.realized_pnl_pct ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"
                        }`}
                      >
                        {t.realized_pnl_pct != null
                          ? `${t.realized_pnl_pct >= 0 ? "+" : ""}${t.realized_pnl_pct.toFixed(2)}%`
                          : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
