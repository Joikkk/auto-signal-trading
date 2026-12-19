"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, CheckCircle2, Lock, XCircle } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { TradingChart } from "@/components/chart/TradingChart";
import { TakeTradeModal } from "@/components/trades/TakeTradeModal";
import { fetchRunningAssetIds } from "@/lib/active-trades";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { IdxFundamentalRow, SignalRow } from "@/lib/types";
import { computeLiveValidity, formatRelativeAge } from "@/lib/validity";

export default function SignalDetailPage() {
  const params = useParams<{ id: string }>();
  const [signal, setSignal] = useState<SignalRow | null>(null);
  const [fundamental, setFundamental] = useState<IdxFundamentalRow | null>(null);
  const [livePrice, setLivePrice] = useState<number | null>(null);
  const [showTradeModal, setShowTradeModal] = useState(false);
  const [alreadyTaken, setAlreadyTaken] = useState(false);
  const [loading, setLoading] = useState(true);

  const handleLivePrice = useCallback((px: number) => setLivePrice(px), []);

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase || !params?.id) return;

    const load = async () => {
      setLoading(true);
      const [{ data }, runningIds] = await Promise.all([
        supabase
          .from("signals")
          .select("*, assets(*)")
          .eq("id", params.id)
          .single(),
        fetchRunningAssetIds(supabase),
      ]);
      const row = (data as SignalRow) ?? null;
      setSignal(row);
      if (row) setAlreadyTaken(runningIds.has(row.asset_id));
      if (row?.assets?.last_price) setLivePrice(Number(row.assets.last_price));

      if (row && row.market === "idx") {
        const { data: fData } = await supabase
          .from("idx_fundamentals")
          .select("*")
          .eq("asset_id", row.asset_id)
          .maybeSingle();
        setFundamental((fData as IdxFundamentalRow) ?? null);
      }
      setLoading(false);
    };
    void load();
  }, [params?.id]);

  if (loading) {
    return (
      <div className="min-h-screen">
        <TopBar />
        <div className="mx-auto max-w-7xl p-6 text-xs text-slate-400">Memuat detail sinyal...</div>
      </div>
    );
  }

  if (!signal) {
    return (
      <div className="min-h-screen">
        <TopBar />
        <div className="mx-auto max-w-7xl p-6 text-xs text-slate-400">
          Sinyal tidak ditemukan. <Link href="/" className="text-emerald-400 underline">Kembali ke Board</Link>
        </div>
      </div>
    );
  }

  const currentPx = livePrice ?? Number(signal.signal_close_price);
  const live = computeLiveValidity({
    direction: signal.direction,
    entryMin: Number(signal.entry_min),
    entryMax: Number(signal.entry_max),
    stopLoss: Number(signal.stop_loss),
    tp1: Number(signal.tp1),
    currentPrice: currentPx,
    expiresAt: signal.expires_at,
  });

  return (
    <div className="min-h-screen">
      <TopBar />
      <main className="mx-auto max-w-7xl space-y-4 px-4 py-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <Link
              href="/"
              className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
            >
              <ArrowLeft className="h-3.5 w-3.5" /> Board
            </Link>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-base font-semibold text-slate-100">
                  {signal.assets?.display_name ?? signal.assets?.symbol} —{" "}
                  <span className="capitalize">{signal.strategy_type}</span> ({signal.timeframe})
                </h1>
                {alreadyTaken && (
                  <span className="rounded border border-sky-500/40 bg-sky-500/15 px-2 py-0.5 text-[10px] font-semibold text-sky-300">
                    Sedang Di-Trade
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-400">
                Terbit {formatRelativeAge(signal.created_at)} • Versi {signal.strategy_version}
                {signal.data_delay_seconds > 60 ? ` • Delay data ${Math.round(signal.data_delay_seconds / 60)}m` : ""}
              </p>
            </div>
          </div>

          {alreadyTaken ? (
            <Link
              href="/trades"
              className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-4 py-2 text-xs font-semibold text-sky-300 hover:bg-sky-500/25"
            >
              <CheckCircle2 className="h-3.5 w-3.5" /> Sudah Diambil — Lihat Trade
            </Link>
          ) : (
            <button
              type="button"
              onClick={() => setShowTradeModal(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
            >
              <Lock className="h-3.5 w-3.5" /> Kunci &amp; Ambil Trade
            </button>
          )}
        </div>

        <div className="grid gap-4 lg:grid-cols-3">
          <div className="lg:col-span-2">
            <TradingChart
              market={signal.market}
              symbol={signal.assets?.symbol ?? ""}
              defaultTimeframe={signal.timeframe}
              onLivePrice={handleLivePrice}
              signalOverlay={{
                entryMin: Number(signal.entry_min),
                entryMax: Number(signal.entry_max),
                stopLoss: Number(signal.stop_loss),
                tp1: Number(signal.tp1),
                tp2: Number(signal.tp2),
                tp3: Number(signal.tp3),
                supportZones: signal.chart_overlays?.support_zones,
                resistanceZones: signal.chart_overlays?.resistance_zones,
              }}
            />
          </div>

          <div className="space-y-4 text-xs">
            {/* Live Validity & Immutable Trade Plan */}
            <section className="rounded-xl border border-slate-800 bg-[#121826] p-4 space-y-3">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-100">Status Entry Live</span>
                <span
                  className={`rounded px-2 py-0.5 text-[11px] font-semibold ${
                    live.status === "IDEAL"
                      ? "bg-emerald-500/20 text-emerald-300"
                      : live.status === "LATE"
                      ? "bg-amber-500/20 text-amber-300"
                      : "bg-slate-800 text-slate-400"
                  }`}
                >
                  {live.status}
                </span>
              </div>

              {live.nearSlWarning && (
                <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-2 text-[11px] text-amber-300">
                  Dekat SL — tidak disarankan masuk.
                </div>
              )}

              <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
                <div className="rounded bg-slate-900/70 p-2">
                  <div className="text-slate-500">Harga Live</div>
                  <div className="text-slate-100">{currentPx}</div>
                </div>
                <div className="rounded bg-slate-900/70 p-2">
                  <div className="text-slate-500">Live R:R (Awal 1:{signal.initial_rr})</div>
                  <div className="text-emerald-300">1 : {live.liveRr}</div>
                </div>
                <div className="rounded bg-slate-900/70 p-2">
                  <div className="text-slate-500">Entry Zone</div>
                  <div className="text-sky-300">{signal.entry_min} – {signal.entry_max}</div>
                </div>
                <div className="rounded bg-slate-900/70 p-2">
                  <div className="text-slate-500">Stop Loss</div>
                  <div className="text-rose-400">{signal.stop_loss}</div>
                </div>
                <div className="rounded bg-slate-900/70 p-2">
                  <div className="text-slate-500">TP1 / TP2</div>
                  <div className="text-emerald-400">{signal.tp1} / {signal.tp2}</div>
                </div>
                <div className="rounded bg-slate-900/70 p-2">
                  <div className="text-slate-500">TP3 (Runner)</div>
                  <div className="text-emerald-400">{signal.tp3}</div>
                </div>
              </div>

              <div className="flex justify-between border-t border-slate-800 pt-2.5 text-[11px] text-slate-300">
                <span>Gabungan: <strong>Skor {Math.round(signal.confidence_score)}/100</strong></span>
                <span>Tech: {Math.round(signal.tech_score)}</span>
                <span>{signal.market === "crypto" ? "Sent" : "Fund"}: {Math.round(signal.context_score)}</span>
              </div>
            </section>

            {/* Transparent Rule Breakdown */}
            <section className="rounded-xl border border-slate-800 bg-[#121826] p-4">
              <h2 className="mb-2.5 font-semibold text-slate-100">Rule Breakdown</h2>
              <ul className="space-y-2">
                {(signal.rule_breakdown?.checks ?? []).map((chk, i) => (
                  <li key={i} className="flex items-start gap-2 text-[11px]">
                    {chk.passed ? (
                      <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                    ) : (
                      <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
                    )}
                    <div>
                      <span className="font-medium text-slate-200">[{chk.group}]</span>{" "}
                      <span className="text-slate-400">{chk.label}</span>
                    </div>
                  </li>
                ))}
              </ul>
            </section>

            {/* IDX Fundamental Card */}
            {signal.market === "idx" && fundamental && (
              <section className="rounded-xl border border-slate-800 bg-[#121826] p-4">
                <div className="mb-2 flex items-center justify-between">
                  <h2 className="font-semibold text-slate-100">Fundamental IDX</h2>
                  <span className="text-[10px] text-slate-500">
                    {fundamental.data_source} • {Math.round((fundamental.completeness_ratio ?? 0) * 100)}% lengkap
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-1.5 font-mono text-[11px] text-slate-300">
                  <div>PER: {fundamental.per?.toFixed(1) ?? "—"}</div>
                  <div>PBV: {fundamental.pbv?.toFixed(2) ?? "—"}</div>
                  <div>ROE: {fundamental.roe_pct != null ? `${fundamental.roe_pct.toFixed(1)}%` : "—"}</div>
                  <div>DER: {fundamental.der?.toFixed(2) ?? "—"}</div>
                  <div>NPM: {fundamental.npm_pct != null ? `${fundamental.npm_pct.toFixed(1)}%` : "—"}</div>
                  <div>Div: {fundamental.dividend_yield_pct != null ? `${fundamental.dividend_yield_pct.toFixed(1)}%` : "—"}</div>
                </div>
              </section>
            )}
          </div>
        </div>
      </main>

      {showTradeModal && (
        <TakeTradeModal
          signal={signal}
          livePrice={currentPx}
          onClose={() => setShowTradeModal(false)}
          onSuccess={() => setAlreadyTaken(true)}
        />
      )}
    </div>
  );
}
