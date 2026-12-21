"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import type { KLineData } from "klinecharts";
import { ArrowLeft, CheckCircle2, Lock, Sparkles, XCircle } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { TradingChart } from "@/components/chart/TradingChart";
import { TakeTradeModal } from "@/components/trades/TakeTradeModal";
import { fetchRunningAssetIds } from "@/lib/active-trades";
import { analyzeCandlesOnDemand, type OnDemandAnalysis } from "@/lib/chart-analyzer";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { AssetRow, IdxFundamentalRow, Market, SignalRow } from "@/lib/types";

function AssetChartContent() {
  const params = useParams<{ symbol: string }>();
  const search = useSearchParams();
  const symbol = decodeURIComponent(params?.symbol ?? "BTCUSDT");
  const market = (search.get("market") === "idx" ? "idx" : "crypto") as Market;

  const [livePrice, setLivePrice] = useState<number | null>(null);
  const [activeTf, setActiveTf] = useState<string>(market === "crypto" ? "1h" : "1d");
  const [analysis, setAnalysis] = useState<OnDemandAnalysis | null>(null);
  const [asset, setAsset] = useState<AssetRow | null>(null);
  const [fundamental, setFundamental] = useState<IdxFundamentalRow | null>(null);
  const [activeSignalId, setActiveSignalId] = useState<string | null>(null);
  const [alreadyTaken, setAlreadyTaken] = useState(false);
  const [showTradeModal, setShowTradeModal] = useState(false);

  const handleLivePrice = useCallback((px: number) => setLivePrice(px), []);
  const handleCandlesLoaded = useCallback(
    (candles: KLineData[], tf: string) => {
      setActiveTf(tf);
      setAnalysis(analyzeCandlesOnDemand(candles, market));
    },
    [market]
  );

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    const loadMeta = async () => {
      const [{ data: assetData }, runningIds] = await Promise.all([
        supabase
          .from("assets")
          .select("*")
          .eq("market", market)
          .eq("symbol", symbol)
          .maybeSingle(),
        fetchRunningAssetIds(supabase),
      ]);
      const row = (assetData as AssetRow) ?? null;
      setAsset(row);
      if (row) {
        setAlreadyTaken(runningIds.has(row.id));
        const { data: sigData } = await supabase
          .from("signals")
          .select("id")
          .eq("asset_id", row.id)
          .in("validity_status", ["IDEAL", "LATE"])
          .is("rule_breakdown->>shadow", null)
          .order("confidence_score", { ascending: false })
          .limit(1)
          .maybeSingle();
        setActiveSignalId(sigData?.id ?? null);

        if (market === "idx") {
          const { data: fData } = await supabase
            .from("idx_fundamentals")
            .select("*")
            .eq("asset_id", row.id)
            .maybeSingle();
          setFundamental((fData as IdxFundamentalRow) ?? null);
        }
      }
    };
    void loadMeta();
  }, [market, symbol]);

  // Build synthetic SignalRow so TakeTradeModal can lock on-demand analysis too
  const modalSignal: SignalRow | null = useMemo(() => {
    if (!analysis || !asset) return null;
    const nowIso = new Date().toISOString();
    return {
      id: activeSignalId ?? "",
      asset_id: asset.id,
      market,
      strategy_type: activeTf === "5m" ? "scalping" : activeTf === "15m" ? "intraday" : activeTf === "1h" ? "breakout" : "swing",
      direction: analysis.direction,
      timeframe: activeTf,
      strategy_version: "on-demand",
      is_delayed_beta: market === "idx" && activeTf === "5m",
      confidence_score: analysis.score,
      tech_score: analysis.score,
      context_score: fundamental?.fundamental_score ?? 50,
      signal_close_price: livePrice ?? analysis.entryMax,
      entry_min: analysis.entryMin,
      entry_max: analysis.entryMax,
      stop_loss: analysis.stopLoss,
      tp1: analysis.tp1,
      tp2: analysis.tp2,
      tp3: analysis.tp3,
      initial_rr: analysis.rr,
      validity_status: "IDEAL",
      live_rr: analysis.rr,
      price_deviation_pct: 0,
      candle_time: nowIso,
      data_delay_seconds: 0,
      expires_at: nowIso,
      rule_breakdown: { checks: analysis.checks },
      chart_overlays: {
        support_zones: analysis.supportZones,
        resistance_zones: analysis.resistanceZones,
      },
      is_next_day_plan: false,
      created_at: nowIso,
      assets: asset,
    };
  }, [analysis, asset, activeSignalId, market, activeTf, fundamental, livePrice]);

  const recBadgeClass =
    analysis?.recommendation === "BUY (LONG)"
      ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40"
      : analysis?.recommendation === "SELL (SHORT)"
      ? "bg-rose-500/20 text-rose-300 border-rose-500/40"
      : "bg-amber-500/15 text-amber-300 border-amber-500/30";

  return (
    <main className="mx-auto max-w-7xl space-y-3 px-3 py-3 md:space-y-4 md:px-4 md:py-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-start gap-2.5 sm:items-center sm:gap-3">
          <Link
            href="/"
            className="inline-flex min-h-[44px] shrink-0 items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 px-3 text-xs font-medium text-slate-300 active:bg-slate-800 hover:bg-slate-800 md:min-h-0 md:px-2.5 md:py-1.5"
          >
            <ArrowLeft className="h-4 w-4 md:h-3.5 md:w-3.5" aria-hidden="true" /> Board
          </Link>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <h1 className="text-sm font-semibold text-slate-100 sm:text-base">
                {asset?.display_name ?? symbol} ({activeTf.toUpperCase()})
              </h1>
              {asset && !asset.is_liquid && (
                <span className="rounded bg-amber-500/15 px-2 py-0.5 text-[10px] text-amber-300">
                  Likuiditas Rendah
                </span>
              )}
              {alreadyTaken && (
                <span className="rounded border border-sky-500/40 bg-sky-500/15 px-2 py-0.5 text-[10px] font-semibold text-sky-300">
                  Sedang Di-Trade
                </span>
              )}
              {activeSignalId && (
                <Link
                  href={`/signal/${activeSignalId}`}
                  className="rounded bg-emerald-500/20 px-2 py-0.5 text-[10px] font-semibold text-emerald-300 hover:bg-emerald-500/30"
                >
                  Ada Sinyal Resmi →
                </Link>
              )}
            </div>
            {livePrice !== null && (
              <p className="mt-0.5 font-mono text-[11px] text-slate-400 sm:text-xs">
                Harga Live: <span className="text-slate-100">{livePrice.toLocaleString("en-US")}</span> • Analisa otomatis tiap ganti TF
              </p>
            )}
          </div>
        </div>

        {alreadyTaken ? (
          <Link
            href="/trades"
            className="inline-flex min-h-[44px] w-full items-center justify-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-4 text-xs font-semibold text-sky-300 hover:bg-sky-500/25 active:bg-sky-500/30 sm:w-auto md:min-h-0 md:py-2"
          >
            <CheckCircle2 className="h-4 w-4 md:h-3.5 md:w-3.5" aria-hidden="true" /> Sudah Diambil — Lihat Trade
          </Link>
        ) : (
          modalSignal && (
            <button
              type="button"
              onClick={() => setShowTradeModal(true)}
              className="inline-flex min-h-[44px] w-full items-center justify-center gap-1.5 rounded-lg bg-emerald-500 px-4 text-xs font-semibold text-slate-950 hover:bg-emerald-400 active:bg-emerald-400 sm:w-auto md:min-h-0 md:py-2"
            >
              <Lock className="h-4 w-4 md:h-3.5 md:w-3.5" aria-hidden="true" /> Kunci &amp; Ambil Trade
            </button>
          )
        )}
      </div>

      <div className="grid gap-3 md:gap-4 lg:grid-cols-3">
        <div className="min-w-0 lg:col-span-2">
          <TradingChart
            market={market}
            symbol={symbol}
            onLivePrice={handleLivePrice}
            onCandlesLoaded={handleCandlesLoaded}
            signalOverlay={
              analysis
                ? {
                    entryMin: analysis.entryMin,
                    entryMax: analysis.entryMax,
                    stopLoss: analysis.stopLoss,
                    tp1: analysis.tp1,
                    tp2: analysis.tp2,
                    tp3: analysis.tp3,
                    supportZones: analysis.supportZones,
                    resistanceZones: analysis.resistanceZones,
                  }
                : undefined
            }
          />
        </div>

        <div className="min-w-0 space-y-3 text-xs md:space-y-4">
          {!analysis ? (
            <section className="rounded-xl border border-slate-800 bg-[#121826] p-4 text-slate-400">
              Menjalankan analisa teknikal pada chart {symbol}...
            </section>
          ) : (
            <>
              <section className="space-y-3 rounded-xl border border-slate-800 bg-[#121826] p-4">
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 font-semibold text-slate-100">
                    <Sparkles className="h-3.5 w-3.5 text-emerald-400" />
                    Analisa Chart ({activeTf.toUpperCase()})
                  </span>
                  <span className={`rounded border px-2 py-0.5 text-[11px] font-semibold ${recBadgeClass}`}>
                    {analysis.recommendation}
                  </span>
                </div>

                <div className="inline-flex items-center rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-[10px] font-medium text-amber-300">
                  Analisa cepat browser — bukan sinyal engine
                </div>

                <div>
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="text-slate-400">Skor Analisa Teknikal</span>
                    <strong className="font-mono text-slate-100">Skor {analysis.score}/100</strong>
                  </div>
                  <div className="mt-1 h-2 w-full overflow-hidden rounded-full bg-slate-800">
                    <div
                      className={`h-full ${
                        analysis.score >= 65 ? "bg-emerald-400" : "bg-amber-400"
                      }`}
                      style={{ width: `${Math.min(100, analysis.score)}%` }}
                    />
                  </div>
                </div>

                <p className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5 text-[11px] leading-relaxed text-slate-300">
                  {analysis.summaryText}
                </p>

                <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-slate-500">Rekomendasi Entry</div>
                    <div className="text-sky-300">{analysis.entryMin} – {analysis.entryMax}</div>
                  </div>
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-slate-500">Stop Loss ({analysis.slPct}%)</div>
                    <div className="text-rose-400">{analysis.stopLoss}</div>
                  </div>
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-slate-500">TP1 (1:{analysis.rr}) / TP2</div>
                    <div className="text-emerald-400">{analysis.tp1} / {analysis.tp2}</div>
                  </div>
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-slate-500">TP3 (Runner)</div>
                    <div className="text-emerald-400">{analysis.tp3}</div>
                  </div>
                </div>
              </section>

              <section className="rounded-xl border border-slate-800 bg-[#121826] p-4">
                <h2 className="mb-2.5 font-semibold text-slate-100">Rule Breakdown</h2>
                <ul className="space-y-2">
                  {analysis.checks.map((chk, i) => (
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

              {market === "idx" && fundamental && (
                <section className="rounded-xl border border-slate-800 bg-[#121826] p-4">
                  <div className="mb-2 flex items-center justify-between">
                    <h2 className="font-semibold text-slate-100">Fundamental IDX</h2>
                    <span className="text-[10px] text-slate-500">
                      Skor {Math.round(fundamental.fundamental_score ?? 50)}/100
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5 font-mono text-[11px] text-slate-300">
                    <div>PER: {fundamental.per?.toFixed(1) ?? "—"}</div>
                    <div>PBV: {fundamental.pbv?.toFixed(2) ?? "—"}</div>
                    <div>ROE: {fundamental.roe_pct != null ? `${fundamental.roe_pct.toFixed(1)}%` : "—"}</div>
                    <div>DER: {fundamental.der?.toFixed(2) ?? "—"}</div>
                  </div>
                </section>
              )}
            </>
          )}
        </div>
      </div>

      {showTradeModal && modalSignal && (
        <TakeTradeModal
          signal={{ ...modalSignal, id: activeSignalId || (null as unknown as string) }}
          livePrice={livePrice}
          requireOnDemandAck={!activeSignalId}
          onClose={() => setShowTradeModal(false)}
          onSuccess={() => setAlreadyTaken(true)}
        />
      )}
    </main>
  );
}

export default function AssetChartPage() {
  return (
    <div className="min-h-screen">
      <TopBar />
      <Suspense fallback={<div className="p-6 text-xs text-slate-400">Memuat chart...</div>}>
        <AssetChartContent />
      </Suspense>
    </div>
  );
}
