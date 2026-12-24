"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import type { KLineData } from "klinecharts";
import { ArrowLeft, Radar } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { TradingChart, type ObZoneOverlay } from "@/components/chart/TradingChart";
import { buildRadarReturnHref } from "@/lib/ob-radar-filters";
import { buildRadarChartState, detectFallbackLtfOb } from "@/lib/ob-radar-chart";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { AssetRow, Market, ObRadarRow, ObRadarTfGroup } from "@/lib/types";

function fmtPrice(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(Number(v))) return "—";
  const n = Number(v);
  if (n >= 1000) return n.toLocaleString("en-US", { maximumFractionDigits: 2 });
  if (n >= 1) return n.toLocaleString("en-US", { maximumFractionDigits: 4 });
  return n.toLocaleString("en-US", { maximumFractionDigits: 6 });
}

const SOURCE_NAMES: Record<string, string> = {
  OB_BREAKER: "Order Blocks & Breaker Blocks",
  OB_DETECTOR: "Order Block Detector (Vol)",
  SMC_LUXALGO: "SMC LuxAlgo",
};

function inferGroupFromTfParam(tfParam: string | null, obTfParam: string | null): ObRadarTfGroup | null {
  const combined = `${obTfParam ?? ""} ${tfParam ?? ""}`.toUpperCase();
  if (combined.includes("2H")) return "2H";
  if (combined.includes("H4") || combined.includes("4H")) return "H4";
  if (combined.includes("D1") || combined.includes("1D")) return "D1";
  return null;
}

function AssetChartContent() {
  const params = useParams<{ symbol: string }>();
  const search = useSearchParams();
  const symbol = decodeURIComponent(params?.symbol ?? "BTCUSDT");
  const market = (search.get("market") === "idx" ? "idx" : "crypto") as Market;
  const requestedTf = search.get("tf") || undefined;
  const requestedGroup = inferGroupFromTfParam(search.get("tf"), search.get("obTf"));

  // Minimal non-call fallback OB info from URL query (when opened directly from a radar link)
  const urlObFallback = useMemo(() => {
    const low = Number(search.get("obLow"));
    const high = Number(search.get("obHigh"));
    if (!Number.isFinite(low) || !Number.isFinite(high) || low <= 0 || high <= 0) return null;
    const rawTs = Number(search.get("obTs"));
    return {
      low: Math.min(low, high),
      high: Math.max(low, high),
      direction: (search.get("obDir") === "BEARISH" ? "BEARISH" : "BULLISH") as "BULLISH" | "BEARISH",
      startTsMs: Number.isFinite(rawTs) && rawTs > 0 ? rawTs : null,
      tfPair: search.get("obTf") || "",
    };
  }, [search]);

  const [livePrice, setLivePrice] = useState<number | null>(null);
  const [activeTf, setActiveTf] = useState<string>(requestedTf ?? (market === "crypto" ? "4h" : "1d"));
  const [loadedCandles, setLoadedCandles] = useState<KLineData[]>([]);
  const [asset, setAsset] = useState<AssetRow | null>(null);
  const [radarRows, setRadarRows] = useState<ObRadarRow[]>([]);
  const [selectedGroup, setSelectedGroup] = useState<ObRadarTfGroup | null>(requestedGroup);

  const handleLivePrice = useCallback((px: number) => setLivePrice(px), []);
  const handleCandlesLoaded = useCallback((candles: KLineData[], tf: string) => {
    setActiveTf(tf);
    setLoadedCandles(candles);
  }, []);

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    let cancelled = false;

    const load = async () => {
      const [{ data: assetData }, radarResp] = await Promise.all([
        supabase
          .from("assets")
          .select("*")
          .eq("market", market)
          .eq("symbol", symbol)
          .maybeSingle(),
        supabase
          .from("ob_radar_items")
          .select("*")
          .eq("symbol", symbol)
          .in("tf_group", ["2H", "H4", "D1"])
          .order("ob_score", { ascending: false })
          .order("updated_at", { ascending: false })
          .limit(20),
      ]);

      if (cancelled) return;
      setAsset((assetData as AssetRow) ?? null);
      if (!radarResp.error && Array.isArray(radarResp.data)) {
        const rows = radarResp.data as ObRadarRow[];
        setRadarRows(rows);
        if (!selectedGroup && rows.length > 0) {
          setSelectedGroup(rows[0].tf_group);
        }
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [market, symbol, selectedGroup]);

  const availableGroups = useMemo(() => {
    const set = new Set<ObRadarTfGroup>();
    for (const r of radarRows) set.add(r.tf_group);
    return (["2H", "H4", "D1"] as ObRadarTfGroup[]).filter((g) => set.has(g));
  }, [radarRows]);

  const activeGroup = selectedGroup ?? availableGroups[0] ?? requestedGroup ?? "H4";

  const activeRadarRow = useMemo(() => {
    const inGroup = radarRows.filter((r) => r.tf_group === activeGroup);
    if (inGroup.length > 0) return inGroup[0];
    return radarRows[0] ?? null;
  }, [radarRows, activeGroup]);

  // Build strictly NON-CALL radar chart state (merged HTF OB + LTF OB + CHoCH markers + checklist)
  const radarState = useMemo(() => {
    if (!activeRadarRow) return null;
    return buildRadarChartState(activeRadarRow, radarRows);
  }, [activeRadarRow, radarRows]);

  // Combine merged HTF OB box(es) + 1 distinct dashed LTF OB box (with read-only candle fallback)
  const chartObZones: ObZoneOverlay[] = useMemo(() => {
    const out: ObZoneOverlay[] = [];
    if (radarState) {
      out.push(...radarState.htfBoxes);
      if (radarState.ltfBox) {
        out.push(radarState.ltfBox);
      } else if (loadedCandles.length >= 15) {
        const fb = detectFallbackLtfOb(loadedCandles, activeRadarRow?.direction ?? "BULLISH");
        if (fb) {
          out.push({
            low: fb.low,
            high: fb.high,
            direction: activeRadarRow?.direction ?? "BULLISH",
            label: `LTF OB (${(activeRadarRow?.ltf ?? "15m").toUpperCase()})`,
            kind: "ltf",
            startTsMs: fb.originTsMs,
            borderStyle: "dashed",
          });
        }
      }
      return out;
    }

    if (urlObFallback) {
      out.push({
        low: urlObFallback.low,
        high: urlObFallback.high,
        direction: urlObFallback.direction,
        label: `HTF OB (${urlObFallback.direction === "BULLISH" ? "Bull" : "Bear"})`,
        kind: "htf",
        startTsMs: urlObFallback.startTsMs,
        borderStyle: "solid",
      });
    }
    return out;
  }, [radarState, urlObFallback, loadedCandles, activeRadarRow]);

  const checklist = radarState?.checklist ?? null;
  const stateBadgeClass =
    checklist?.reactionState === "BOUNCE_WITH_CHOCH"
      ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-200"
      : checklist?.reactionState === "BOUNCE"
      ? "border-amber-400/60 bg-amber-500/20 text-amber-200"
      : checklist?.reactionState === "BROKEN"
      ? "border-rose-500/50 bg-rose-500/15 text-rose-300"
      : "border-sky-500/45 bg-sky-500/15 text-sky-200";

  const trendBadgeClass =
    checklist?.trendLabel === "UP"
      ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
      : checklist?.trendLabel === "DOWN"
      ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
      : "border-slate-600 bg-slate-800 text-slate-300";

  const stochClass =
    checklist?.stochRsiLabel === "OVERSOLD"
      ? "text-emerald-300"
      : checklist?.stochRsiLabel === "OVERBOUGHT"
      ? "text-rose-300"
      : "text-slate-200";

  const [returnHref, setReturnHref] = useState<string>("/");
  useEffect(() => {
    setReturnHref(buildRadarReturnHref());
  }, []);

  return (
    <main className="mx-auto max-w-7xl space-y-3 px-3 py-3 md:space-y-4 md:px-4 md:py-5">
      {/* Clean Non-Call Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-start gap-2.5 sm:items-center sm:gap-3">
          <Link
            href={returnHref}
            className="inline-flex min-h-[44px] shrink-0 items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 px-3 text-xs font-medium text-slate-300 hover:bg-slate-800 active:bg-slate-800 md:min-h-0 md:px-2.5 md:py-1.5"
          >
            <ArrowLeft className="h-4 w-4 md:h-3.5 md:w-3.5" aria-hidden="true" /> OB Radar
          </Link>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <Radar className="h-4 w-4 text-emerald-400" aria-hidden="true" />
              <h1 className="text-sm font-semibold text-slate-100 sm:text-base">
                {asset?.display_name ?? symbol} ({activeTf.toUpperCase()})
              </h1>
              {checklist && (
                <>
                  <span className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-200">
                    {checklist.tfGroup} ({checklist.tfPair})
                  </span>
                  <span className="rounded border border-blue-500/50 bg-blue-500/15 px-2 py-0.5 font-mono text-[10px] font-bold text-blue-200">
                    OB {checklist.obScore}/3
                  </span>
                  <span className={`rounded border px-2 py-0.5 font-mono text-[10px] font-semibold ${stateBadgeClass}`}>
                    {checklist.reactionState}
                  </span>
                  {checklist.isBreaker && (
                    <span className="rounded border border-orange-500/50 bg-orange-500/20 px-2 py-0.5 font-mono text-[10px] font-bold text-orange-200">
                      BREAKER
                    </span>
                  )}
                </>
              )}
              <span className="rounded-full border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] font-medium text-slate-400">
                Non-Call • OB Radar
              </span>
            </div>
            {livePrice !== null && (
              <p className="mt-0.5 font-mono text-[11px] text-slate-400 sm:text-xs">
                Harga Live: <span className="text-slate-100">{livePrice.toLocaleString("en-US")}</span> • EMA 21 / 50 / 200 • HTF OB (merged) • LTF OB • CHoCH
              </p>
            )}
          </div>
        </div>

        {/* Independent Group Switcher (when coin exists in multiple radar groups) */}
        {availableGroups.length > 0 && (
          <div className="inline-flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
            {availableGroups.map((g) => (
              <button
                key={g}
                type="button"
                onClick={() => setSelectedGroup(g)}
                className={`rounded-md px-3 py-1.5 font-mono font-semibold transition ${
                  activeGroup === g
                    ? "bg-emerald-500/20 text-emerald-300"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {g}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Main Chart + Compact Non-Call Checklist */}
      <div className="grid gap-3 md:gap-4 lg:grid-cols-3">
        <div className="min-w-0 space-y-2 lg:col-span-2">
          {/* Compact Visual Layer Legend */}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-1.5 text-[11px] text-slate-300">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-3.5 rounded-xs border border-blue-500 bg-blue-500/25" />
              HTF OB (Merged • 1 Kotak per Klaster)
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-3.5 rounded-xs border border-dashed border-amber-400 bg-amber-500/25" />
              LTF OB ({checklist ? checklist.ltf.toUpperCase() : "M15/H1"})
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rotate-45 bg-cyan-400" />
              CHoCH (Close Body)
            </span>
          </div>

          <TradingChart
            market={market}
            symbol={symbol}
            defaultTimeframe={requestedTf ?? activeRadarRow?.htf}
            obZones={chartObZones}
            chochMarkers={radarState?.chochMarkers ?? []}
            radarMode
            onLivePrice={handleLivePrice}
            onCandlesLoaded={handleCandlesLoaded}
          />
        </div>

        <div className="min-w-0 space-y-3 text-xs md:space-y-4">
          <section className="space-y-3 rounded-xl border border-slate-800 bg-[#121826] p-4">
            <div className="flex items-center justify-between gap-2">
              <h2 className="font-semibold text-slate-100">Checklist OB Radar</h2>
              <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                No Call
              </span>
            </div>

            {!checklist ? (
              <p className="text-[11px] text-slate-400">
                Belum ada snapshot OB Radar tersimpan untuk {symbol}. Chart tetap menampilkan candle &amp; EMA 21/50/200.
              </p>
            ) : (
              <>
                <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-[10px] text-slate-500">Group / TF</div>
                    <div className="font-semibold text-slate-100">{checklist.tfGroup}</div>
                    <div className="text-[10px] text-slate-400">{checklist.tfPair}</div>
                  </div>
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-[10px] text-slate-500">OB Score</div>
                    <div className="font-bold text-blue-300">{checklist.obScore}/3</div>
                    <div className="text-[10px] text-slate-400">{radarState?.htfBoxes.length ?? 0} klaster HTF</div>
                  </div>
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-[10px] text-slate-500">Reaction State</div>
                    <div className="font-semibold text-slate-100">{checklist.reactionState}</div>
                    {checklist.isBreaker && (
                      <div className="text-[10px] font-semibold text-orange-300">Breaker Flag</div>
                    )}
                  </div>
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-[10px] text-slate-500">Trend</div>
                    <div>
                      <span className={`inline-block rounded border px-1.5 py-0.5 text-[10px] font-semibold ${trendBadgeClass}`}>
                        {checklist.trendLabel}
                      </span>
                    </div>
                    <div className="mt-0.5 text-[10px] text-slate-400">{checklist.emaAlignment ?? "—"}</div>
                  </div>
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-[10px] text-slate-500">Stoch RSI</div>
                    <div className={stochClass}>
                      K {checklist.stochRsiK?.toFixed(1) ?? "—"} / D {checklist.stochRsiD?.toFixed(1) ?? "—"}
                    </div>
                    <div className={`text-[10px] font-semibold ${stochClass}`}>
                      {checklist.stochRsiLabel}
                    </div>
                  </div>
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-[10px] text-slate-500">ADX (+DI / -DI)</div>
                    <div className="text-slate-100">{checklist.adx?.toFixed(1) ?? "—"}</div>
                    <div className="text-[10px] text-slate-400">
                      +{checklist.plusDi?.toFixed(0) ?? "—"} / -{checklist.minusDi?.toFixed(0) ?? "—"}
                    </div>
                  </div>
                </div>

                {/* Merged OB Ranges Summary */}
                <div className="space-y-1.5 rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-[11px]">
                  <div className="font-semibold text-slate-200">Zona OB Terdeteksi</div>
                  {(radarState?.htfBoxes ?? []).map((b, i) => (
                    <div key={i} className="flex items-center justify-between gap-2 font-mono">
                      <span className="text-blue-300">HTF ({b.score ?? 1}/3)</span>
                      <span className="text-slate-200">
                        {fmtPrice(b.low)} – {fmtPrice(b.high)}
                      </span>
                    </div>
                  ))}
                  {radarState?.ltfBox && (
                    <div className="flex items-center justify-between gap-2 font-mono">
                      <span className="text-amber-300">LTF ({checklist.ltf.toUpperCase()})</span>
                      <span className="text-slate-200">
                        {fmtPrice(radarState.ltfBox.low)} – {fmtPrice(radarState.ltfBox.high)}
                      </span>
                    </div>
                  )}
                  {checklist.chochLevel != null && (
                    <div className="flex items-center justify-between gap-2 font-mono">
                      <span className="text-cyan-300">CHoCH ({checklist.ltf.toUpperCase()})</span>
                      <span className="text-slate-200">
                        {fmtPrice(checklist.chochLevel)}
                        {checklist.chochAtrDist != null ? ` (+${checklist.chochAtrDist.toFixed(2)} ATR)` : ""}
                      </span>
                    </div>
                  )}
                </div>

                {/* Contributing OB Sources */}
                <div className="space-y-1">
                  <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                    Sumber OB Aktif (Merged)
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {checklist.sourcesHit.map((s) => (
                      <span
                        key={s}
                        className="rounded border border-blue-500/35 bg-blue-500/10 px-1.5 py-0.5 text-[10px] text-blue-200"
                      >
                        ✓ {SOURCE_NAMES[s] ?? s}
                      </span>
                    ))}
                  </div>
                </div>

                {/* Ichimoku Context & Non-Call Hint */}
                {checklist.ichimokuContext && (
                  <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-2.5 text-[11px] text-slate-300">
                    <span className="font-semibold text-sky-300">Ichimoku:</span> {checklist.ichimokuContext}
                  </div>
                )}
                <p className="rounded-lg border border-slate-800 bg-slate-900/40 p-2.5 text-[11px] leading-relaxed text-slate-400">
                  {checklist.contextHint}
                </p>
              </>
            )}
          </section>
        </div>
      </div>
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
