"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { ArrowLeft, CheckCircle2, Lock, XCircle } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { ProfilePreviewBar } from "@/components/chart/ProfilePreviewBar";
import { TradingChart } from "@/components/chart/TradingChart";
import { TakeTradeModal } from "@/components/trades/TakeTradeModal";
import { fetchRunningAssetIds } from "@/lib/active-trades";
import { findCalibrationBucket, isWatchZoneLimit, missedRatioFor } from "@/lib/calibration";
import { extractSignalObZones } from "@/lib/ob-extract";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import { formatSmcTtlCountdown, getSourceModeBadge } from "@/lib/smc-profiles";
import type { IdxFundamentalRow, ScoreCalibrationRow, SignalRow } from "@/lib/types";
import { computeLiveValidity, formatRelativeAge } from "@/lib/validity";

interface SignalPerfDetail {
  outcome: string;
  fill_price: number | null;
  filled_at: string | null;
  tp1_hit_at: string | null;
  tp2_hit_at: string | null;
  tp3_hit_at: string | null;
  exit_at: string | null;
  highest_r_reached: number | null;
  realized_r: number | null;
  resolved_at: string | null;
  trail_stop?: number | null;
  exit_price?: number | null;
}

function SignalDetailContent() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const initialPreviewParam = searchParams.get("previewProfile");

  const [signal, setSignal] = useState<SignalRow | null>(null);
  const [perf, setPerf] = useState<SignalPerfDetail | null>(null);
  const [fundamental, setFundamental] = useState<IdxFundamentalRow | null>(null);
  const [calibrationRows, setCalibrationRows] = useState<ScoreCalibrationRow[]>([]);
  const [peerSignals, setPeerSignals] = useState<SignalRow[]>([]);
  const [previewProfileId, setPreviewProfileId] = useState<string>("");
  const [loadingPeers, setLoadingPeers] = useState(false);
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
      const [{ data }, { data: perfData }, runningIds] = await Promise.all([
        supabase
          .from("signals")
          .select("*, assets(*)")
          .eq("id", params.id)
          .single(),
        supabase
          .from("signal_performance")
          .select("*")
          .eq("signal_id", params.id)
          .maybeSingle(),
        fetchRunningAssetIds(supabase),
      ]);
      const row = (data as SignalRow) ?? null;
      setSignal(row);
      setPerf((perfData as SignalPerfDetail) ?? null);
      if (row) {
        setAlreadyTaken(runningIds.has(row.asset_id));
        setPreviewProfileId(initialPreviewParam || row.strategy_version);
      }
      if (row?.assets?.last_price) setLivePrice(Number(row.assets.last_price));

      if (row) {
        setLoadingPeers(true);
        try {
          const { data: peerData, error: peerErr } = await supabase
            .from("signals")
            .select("*, assets(*)")
            .eq("asset_id", row.asset_id)
            .order("created_at", { ascending: false })
            .limit(60);
          if (!peerErr && Array.isArray(peerData)) {
            setPeerSignals(peerData as SignalRow[]);
          }
        } catch {
          setPeerSignals([]);
        } finally {
          setLoadingPeers(false);
        }

        try {
          const calResp = await supabase
            .from("score_calibration")
            .select("market, strategy_type, strategy_version, score_low, score_high, n, tp1_first_rate, expectancy_r, computed_at")
            .eq("market", row.market)
            .eq("strategy_type", row.strategy_type);
          if (!calResp.error && Array.isArray(calResp.data)) {
            setCalibrationRows(calResp.data as ScoreCalibrationRow[]);
          }
        } catch {
          setCalibrationRows([]);
        }
      }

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
  }, [params?.id, initialPreviewParam]);

  const sourceProfileId = signal?.strategy_version ?? "";
  const activePreviewProfileId = previewProfileId || sourceProfileId;
  const isPreviewMode = Boolean(
    sourceProfileId && activePreviewProfileId && activePreviewProfileId !== sourceProfileId
  );

  const availablePreviewProfileIds = useMemo(() => {
    const set = new Set<string>();
    if (sourceProfileId) set.add(sourceProfileId);
    for (const s of peerSignals) {
      if (s.strategy_version) set.add(s.strategy_version);
    }
    return Array.from(set);
  }, [sourceProfileId, peerSignals]);

  const activePreviewSignal = useMemo(() => {
    if (!signal) return null;
    if (!isPreviewMode) return signal;
    const matches = peerSignals.filter((s) => s.strategy_version === activePreviewProfileId);
    if (matches.length === 0) return null;
    const sameTf = matches.find((s) => s.timeframe === signal.timeframe);
    return sameTf ?? matches[0];
  }, [signal, isPreviewMode, peerSignals, activePreviewProfileId]);

  const previewOb = useMemo(
    () => extractSignalObZones(activePreviewSignal),
    [activePreviewSignal]
  );

  const previewOverlay = useMemo(() => {
    if (!activePreviewSignal) return undefined;
    const smc = activePreviewSignal.rule_breakdown?.smc_profile;
    const bepTrigger =
      smc?.bep_enabled && smc.bep_trigger_price != null
        ? Number(smc.bep_trigger_price)
        : null;
    return {
      entryMin: Number(activePreviewSignal.entry_min),
      entryMax: Number(activePreviewSignal.entry_max),
      stopLoss: Number(activePreviewSignal.stop_loss),
      bepTriggerPrice: bepTrigger,
      tp1: Number(activePreviewSignal.tp1),
      tp2: Number(activePreviewSignal.tp2),
      tp3: Number(activePreviewSignal.tp3),
      supportZones: activePreviewSignal.chart_overlays?.support_zones,
      resistanceZones: activePreviewSignal.chart_overlays?.resistance_zones,
    };
  }, [activePreviewSignal]);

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
    missedRatio: missedRatioFor(signal),
  });
  const calBucket = findCalibrationBucket(calibrationRows, signal);
  const isLimitWatch = isWatchZoneLimit(signal);
  const sourceBadge = getSourceModeBadge(signal.strategy_version, signal.strategy_type);
  const smcMeta = signal.rule_breakdown?.smc_profile;

  return (
    <div className="min-h-dvh">
      <TopBar />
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
                  {signal.assets?.display_name ?? signal.assets?.symbol} —{" "}
                  <span className="capitalize">{signal.strategy_type}</span> ({signal.timeframe})
                </h1>
                <span className={`rounded border px-2 py-0.5 font-mono text-[10px] font-semibold ${sourceBadge.className}`}>
                  {sourceBadge.label}
                </span>
                {smcMeta && (
                  <span className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                    {smcMeta.cancel_mode === "conditional"
                      ? "V4L: Cancel TP/OB • Multi-Layer"
                      : `TTL: ${formatSmcTtlCountdown(signal.expires_at, smcMeta.ltf_minutes, smcMeta.limit_ttl_bars ?? 15)}`}
                  </span>
                )}
                {smcMeta && (
                  <span className={`rounded border px-2 py-0.5 font-mono text-[10px] ${smcMeta.bep_enabled ? "border-cyan-500/40 bg-cyan-500/15 text-cyan-300" : "border-slate-700 bg-slate-900 text-slate-400"}`}>
                    BEP +1.5R: {smcMeta.bep_enabled && smcMeta.bep_trigger_price != null ? `ON @ ${smcMeta.bep_trigger_price}` : "OFF"}
                  </span>
                )}
                {isLimitWatch && !smcMeta && (
                  <span className="rounded border border-indigo-500/30 bg-indigo-500/15 px-2 py-0.5 text-[10px] font-semibold text-indigo-300">
                    Tunggu di limit order
                  </span>
                )}
                {alreadyTaken && (
                  <span className="rounded border border-sky-500/40 bg-sky-500/15 px-2 py-0.5 text-[10px] font-semibold text-sky-300">
                    Sedang Di-Trade
                  </span>
                )}
              </div>
              <p className="mt-0.5 text-[11px] text-slate-400 sm:text-xs">
                Terbit {formatRelativeAge(signal.created_at)} • Versi {signal.strategy_version}
                {signal.data_delay_seconds > 60 ? ` • Delay ${Math.round(signal.data_delay_seconds / 60)}m` : ""}
              </p>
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
            <button
              type="button"
              onClick={() => setShowTradeModal(true)}
              className="inline-flex min-h-[44px] w-full items-center justify-center gap-1.5 rounded-lg bg-emerald-500 px-4 text-xs font-semibold text-slate-950 hover:bg-emerald-400 active:bg-emerald-400 sm:w-auto md:min-h-0 md:py-2"
            >
              <Lock className="h-4 w-4 md:h-3.5 md:w-3.5" aria-hidden="true" /> Kunci &amp; Ambil Trade
            </button>
          )}
        </div>

        <div className="grid gap-3 md:gap-4 lg:grid-cols-3">
          <div className="min-w-0 space-y-2.5 lg:col-span-2">
            <ProfilePreviewBar
              market={signal.market}
              symbol={signal.assets?.symbol ?? ""}
              tier={signal.tier}
              sourceProfileId={sourceProfileId}
              previewProfileId={activePreviewProfileId}
              availableProfileIds={availablePreviewProfileIds}
              hasPreviewMatch={Boolean(activePreviewSignal)}
              loadingPeers={loadingPeers}
              onChangePreview={setPreviewProfileId}
              onReset={() => setPreviewProfileId(sourceProfileId)}
            />
            <TradingChart
              market={signal.market}
              symbol={signal.assets?.symbol ?? ""}
              defaultTimeframe={signal.timeframe}
              onLivePrice={handleLivePrice}
              obZones={previewOb.zones}
              signalOverlay={previewOverlay}
            />
          </div>

          <div className="min-w-0 space-y-3 text-xs md:space-y-4">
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
                {signal.strategy_type.startsWith("trend_") ? (
                  <>
                    <div className="rounded bg-slate-900/70 p-2">
                      <div className="text-slate-500">Trailing Stop Aktif</div>
                      <div className="text-violet-300">{perf?.trail_stop ?? signal.stop_loss}</div>
                    </div>
                    <div className="rounded bg-slate-900/70 p-2">
                      <div className="text-slate-500">Referensi 1R / 2R / 3R</div>
                      <div className="text-slate-300">{signal.tp1} / {signal.tp2} / {signal.tp3}</div>
                    </div>
                  </>
                ) : (
                  <>
                    <div className="rounded bg-slate-900/70 p-2">
                      <div className="text-slate-500">TP1 / TP2</div>
                      <div className="text-emerald-400">{signal.tp1} / {signal.tp2}</div>
                    </div>
                    <div className="rounded bg-slate-900/70 p-2">
                      <div className="text-slate-500">TP3 (Runner)</div>
                      <div className="text-emerald-400">{signal.tp3}</div>
                    </div>
                  </>
                )}
              </div>
              {signal.strategy_type.startsWith("trend_") && (
                <p className="text-[11px] text-slate-400">
                  Trend following: tanpa TP tetap. Keluar saat harga menyentuh trailing stop yang digeser tiap
                  close candle {signal.timeframe}. 1R/2R/3R hanya referensi.
                </p>
              )}

              <div className="flex justify-between border-t border-slate-800 pt-2.5 text-[11px] text-slate-300">
                <span>Gabungan: <strong>Skor {Math.round(signal.confidence_score)}/100</strong></span>
                <span>Tech: {Math.round(signal.tech_score)}</span>
                <span>{signal.market === "crypto" ? "Sent" : "Fund"}: {Math.round(signal.context_score)}</span>
              </div>

              {calBucket && calBucket.tp1_first_rate != null && (
                <div className="rounded-lg border border-slate-800 bg-slate-900/70 px-3 py-2 text-[11px] text-slate-300">
                  Peluang TP1 historis:{" "}
                  <strong className="font-mono text-emerald-300">
                    {Number(calBucket.tp1_first_rate).toFixed(1)}%
                  </strong>{" "}
                  <span className="text-slate-400">(n={calBucket.n})</span>
                  {calBucket.expectancy_r != null && (
                    <span className="ml-2 font-mono text-[10px] text-slate-400">
                      Exp: {Number(calBucket.expectancy_r) >= 0 ? "+" : ""}
                      {Number(calBucket.expectancy_r).toFixed(2)}R
                    </span>
                  )}
                </div>
              )}
            </section>

            {/* Forward-Test Outcome Card */}
            {perf && perf.outcome !== "PENDING" && (
              <section className="space-y-2 rounded-xl border border-slate-800 bg-[#121826] p-4">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-slate-100">Hasil Forward-Test</span>
                  <span
                    className={`rounded px-2 py-0.5 text-[11px] font-semibold ${
                      perf.outcome === "TP3"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : perf.outcome === "TP1_BE" || perf.outcome === "TP2_BE"
                        ? "bg-amber-500/20 text-amber-300"
                        : perf.outcome === "SL"
                        ? "bg-rose-500/20 text-rose-300"
                        : perf.outcome === "TRAIL"
                        ? "bg-violet-500/20 text-violet-300"
                        : "bg-slate-800 text-slate-300"
                    }`}
                  >
                    {perf.outcome}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-slate-500">Fill Masuk</div>
                    <div className="text-sky-300">{perf.fill_price ?? "—"}</div>
                  </div>
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-slate-500">Realized R</div>
                    <div className={Number(perf.realized_r ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"}>
                      {perf.realized_r != null
                        ? `${Number(perf.realized_r) >= 0 ? "+" : ""}${Number(perf.realized_r).toFixed(2)}R`
                        : "Berjalan"}
                    </div>
                  </div>
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-slate-500">Peak R</div>
                    <div className="text-emerald-300">
                      {perf.highest_r_reached != null ? `+${Number(perf.highest_r_reached).toFixed(2)}R` : "—"}
                    </div>
                  </div>
                  <div className="rounded bg-slate-900/70 p-2">
                    <div className="text-slate-500">Milestone</div>
                    <div className="text-slate-200">
                      {perf.tp3_hit_at
                        ? "TP1 • TP2 • TP3"
                        : perf.tp2_hit_at
                        ? "TP1 • TP2"
                        : perf.tp1_hit_at
                        ? "TP1 (BEP)"
                        : "Belum TP1"}
                    </div>
                  </div>
                </div>
              </section>
            )}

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

export default function SignalDetailPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen">
          <TopBar />
          <div className="mx-auto max-w-7xl p-6 text-xs text-slate-400">Memuat detail sinyal...</div>
        </div>
      }
    >
      <SignalDetailContent />
    </Suspense>
  );
}
