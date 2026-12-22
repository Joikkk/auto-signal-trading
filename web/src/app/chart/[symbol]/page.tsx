"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import type { KLineData } from "klinecharts";
import { ArrowLeft, CheckCircle2, Lock, Sparkles, XCircle } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { TradingChart, type ObZoneOverlay } from "@/components/chart/TradingChart";
import { TakeTradeModal } from "@/components/trades/TakeTradeModal";
import { fetchRunningAssetIds } from "@/lib/active-trades";
import { analyzeCandlesOnDemand, type OnDemandAnalysis } from "@/lib/chart-analyzer";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { AssetRow, IdxFundamentalRow, Market, ObWatchlistRow, SignalRow } from "@/lib/types";

function AssetChartContent() {
  const params = useParams<{ symbol: string }>();
  const search = useSearchParams();
  const symbol = decodeURIComponent(params?.symbol ?? "BTCUSDT");
  const market = (search.get("market") === "idx" ? "idx" : "crypto") as Market;
  const requestedTf = search.get("tf") || undefined;

  const urlObInfo = useMemo(() => {
    const low = Number(search.get("obLow"));
    const high = Number(search.get("obHigh"));
    if (!Number.isFinite(low) || !Number.isFinite(high) || low <= 0 || high <= 0) return null;
    const refLow = Number(search.get("refLow"));
    const refHigh = Number(search.get("refHigh"));
    const hasRef = Number.isFinite(refLow) && Number.isFinite(refHigh) && refLow > 0 && refHigh > 0;
    const rawTs = Number(search.get("obTs"));
    const startTsMs = Number.isFinite(rawTs) && rawTs > 0 ? rawTs : null;
    return {
      low: Math.min(low, high),
      high: Math.max(low, high),
      direction: (search.get("obDir") === "BEARISH" ? "BEARISH" : "BULLISH") as "BULLISH" | "BEARISH",
      status: (search.get("obStatus") === "PREPARE_FOR_ENTRY" ? "PREPARE_FOR_ENTRY" : "WATCHLIST") as
        | "PREPARE_FOR_ENTRY"
        | "WATCHLIST",
      tfPair: search.get("obTf") || "",
      engine: search.get("obEngine") || "",
      startTsMs,
      refinedLow: hasRef ? Math.min(refLow, refHigh) : null,
      refinedHigh: hasRef ? Math.max(refLow, refHigh) : null,
      refinedSource: search.get("refSrc") || null,
    };
  }, [search]);

  const [livePrice, setLivePrice] = useState<number | null>(null);
  const [activeTf, setActiveTf] = useState<string>(requestedTf ?? (market === "crypto" ? "1h" : "1d"));
  const [analysis, setAnalysis] = useState<OnDemandAnalysis | null>(null);
  const [asset, setAsset] = useState<AssetRow | null>(null);
  const [fundamental, setFundamental] = useState<IdxFundamentalRow | null>(null);
  const [activeSignalId, setActiveSignalId] = useState<string | null>(null);
  const [dbObZones, setDbObZones] = useState<ObWatchlistRow[]>([]);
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

      // If opened without URL OB params on crypto, fetch any active WATCHLIST/PREPARE zones for this symbol
      if (market === "crypto" && !urlObInfo) {
        const found: ObWatchlistRow[] = [];
        const seen = new Set<string>();
        for (const tbl of ["smc_watchlist", "ob_watchlist"] as const) {
          try {
            const resp = await supabase
              .from(tbl)
              .select("*")
              .eq("symbol", symbol)
              .in("status", ["PREPARE_FOR_ENTRY", "WATCHLIST"])
              .order("updated_at", { ascending: false })
              .limit(3);
            if (!resp.error && Array.isArray(resp.data)) {
              for (const r of resp.data as ObWatchlistRow[]) {
                if (!seen.has(r.zone_key)) {
                  seen.add(r.zone_key);
                  found.push(r);
                }
              }
            }
          } catch {
            // ignore if table not created yet
          }
        }
        setDbObZones(found);
      }
    };
    void loadMeta();
  }, [market, symbol, urlObInfo]);

  const obOverlayZones: ObZoneOverlay[] = useMemo(() => {
    const out: ObZoneOverlay[] = [];
    if (urlObInfo) {
      const dirLabel = urlObInfo.direction === "BULLISH" ? "BUY" : "SELL";
      const tag = urlObInfo.tfPair ? ` ${urlObInfo.tfPair.replace("_", "→")}` : "";
      out.push({
        low: urlObInfo.low,
        high: urlObInfo.high,
        direction: urlObInfo.direction,
        label: `HTF OB ${dirLabel}${tag}`,
        kind: "htf",
        startTsMs: urlObInfo.startTsMs,
      });
      if (urlObInfo.refinedLow != null && urlObInfo.refinedHigh != null) {
        out.push({
          low: urlObInfo.refinedLow,
          high: urlObInfo.refinedHigh,
          direction: urlObInfo.direction,
          label: urlObInfo.refinedSource === "HTF_MID_50" ? "50% HTF OB" : "REFINED LTF OB",
          kind: "refined",
          startTsMs: urlObInfo.startTsMs,
        });
      }
      return out;
    }
    for (const z of dbObZones.slice(0, 2)) {
      const dirLabel = z.direction === "BULLISH" ? "BUY" : "SELL";
      const originTs = z.htf_ob_ts_ms != null && Number(z.htf_ob_ts_ms) > 0 ? Number(z.htf_ob_ts_ms) : null;
      out.push({
        low: Number(z.htf_ob_low),
        high: Number(z.htf_ob_high),
        direction: z.direction,
        label: `HTF OB ${dirLabel} ${z.tf_pair.replace("_", "→")}`,
        kind: "htf",
        startTsMs: originTs,
      });
      if (z.refined_ob_low != null && z.refined_ob_high != null) {
        out.push({
          low: Number(z.refined_ob_low),
          high: Number(z.refined_ob_high),
          direction: z.direction,
          label: z.refined_source === "HTF_MID_50" ? "50% HTF OB" : "REFINED LTF OB",
          kind: "refined",
          startTsMs: originTs,
        });
      }
    }
    return out;
  }, [urlObInfo, dbObZones]);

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

      {/* Monitored SMC OB Zone Banner */}
      {(urlObInfo || dbObZones.length > 0) && (() => {
        const info = urlObInfo ?? {
          low: Number(dbObZones[0].htf_ob_low),
          high: Number(dbObZones[0].htf_ob_high),
          direction: dbObZones[0].direction,
          status: dbObZones[0].status === "PREPARE_FOR_ENTRY" ? "PREPARE_FOR_ENTRY" : "WATCHLIST",
          tfPair: dbObZones[0].tf_pair,
          engine: dbObZones[0].engine ?? "SMC_OB",
          refinedLow: dbObZones[0].refined_ob_low != null ? Number(dbObZones[0].refined_ob_low) : null,
          refinedHigh: dbObZones[0].refined_ob_high != null ? Number(dbObZones[0].refined_ob_high) : null,
          refinedSource: dbObZones[0].refined_source ?? null,
        };
        const isPrep = info.status === "PREPARE_FOR_ENTRY";
        return (
          <section
            className={`flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2.5 text-xs ${
              isPrep
                ? "border-amber-500/40 bg-amber-500/10"
                : "border-sky-500/30 bg-sky-500/5"
            }`}
          >
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                className={`rounded border px-2 py-0.5 text-[10px] font-bold uppercase ${
                  isPrep
                    ? "border-amber-500/50 bg-amber-500/20 text-amber-300"
                    : "border-sky-500/40 bg-sky-500/15 text-sky-300"
                }`}
              >
                {isPrep ? "SIAP-SIAP ENTRY" : "DALAM PEMANTAUAN"}
              </span>
              <span
                className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                  info.direction === "BULLISH"
                    ? "bg-emerald-500/20 text-emerald-300"
                    : "bg-rose-500/20 text-rose-300"
                }`}
              >
                {info.direction === "BULLISH" ? "BUY OB" : "SELL OB"}
              </span>
              {info.tfPair && (
                <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-200">
                  {info.tfPair.replace("_", "→")}
                </span>
              )}
              {info.engine && (
                <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  {info.engine}
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-3 font-mono text-[11px]">
              <span className="text-slate-200">
                Area HTF OB:{" "}
                <strong className={info.direction === "BULLISH" ? "text-emerald-300" : "text-rose-300"}>
                  {info.low} – {info.high}
                </strong>
              </span>
              {info.refinedLow != null && info.refinedHigh != null && (
                <span className="text-amber-300">
                  {info.refinedSource === "HTF_MID_50" ? "50% HTF" : "Refined LTF"}:{" "}
                  <strong>
                    {info.refinedLow} – {info.refinedHigh}
                  </strong>
                </span>
              )}
            </div>
          </section>
        );
      })()}

      <div className="grid gap-3 md:gap-4 lg:grid-cols-3">
        <div className="min-w-0 lg:col-span-2">
          <TradingChart
            market={market}
            symbol={symbol}
            defaultTimeframe={requestedTf}
            obZones={obOverlayZones}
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
