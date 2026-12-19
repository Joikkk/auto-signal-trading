"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { LineChart, Lock, Star } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { TakeTradeModal } from "@/components/trades/TakeTradeModal";
import { fetchRunningAssetIds } from "@/lib/active-trades";
import { getSupabaseBrowserClient, isSupabaseConfigured } from "@/lib/supabase";
import type { AssetRow, Market, ScoreMode, SignalRow, StrategyType } from "@/lib/types";
import { computeLiveValidity, formatRelativeAge } from "@/lib/validity";

export default function HomePage() {
  const [market, setMarket] = useState<Market>("crypto");
  const [viewTab, setViewTab] = useState<"signals" | "watchlist" | "universe">("signals");
  const [scoreMode, setScoreMode] = useState<ScoreMode>("combined");
  const [strategyFilter, setStrategyFilter] = useState<"all" | StrategyType>("all");
  const [directionFilter, setDirectionFilter] = useState<"ALL" | "LONG">("ALL");
  const [syariahOnly, setSyariahOnly] = useState(false);
  const [validityFilter, setValidityFilter] = useState<"active" | "ideal" | "all">("active");
  const [minScore, setMinScore] = useState(65);

  const [signals, setSignals] = useState<SignalRow[]>([]);
  const [assets, setAssets] = useState<AssetRow[]>([]);
  const [watchlistIds, setWatchlistIds] = useState<Set<string>>(new Set());
  const [activeTradeAssetIds, setActiveTradeAssetIds] = useState<Set<string>>(new Set());
  const [userId, setUserId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [authRequired, setAuthRequired] = useState(false);
  const [tradeModalSignal, setTradeModalSignal] = useState<SignalRow | null>(null);

  const configured = isSupabaseConfigured();

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) {
      setLoading(false);
      return;
    }

    let cancelled = false;
    const loadAll = async () => {
      setLoading(true);
      const { data: sessionData } = await supabase.auth.getSession();
      const uid = sessionData.session?.user?.id ?? null;
      if (!uid) {
        if (!cancelled) {
          setAuthRequired(true);
          setLoading(false);
        }
        return;
      }
      setAuthRequired(false);
      setUserId(uid);

      const [sigResp, assetResp, wlResp, runningIds] = await Promise.all([
        supabase
          .from("signals")
          .select("*, assets(id, symbol, base_code, display_name, sector, is_liquid, is_syariah, last_price, price_change_24h_pct)")
          .eq("market", market)
          .order("created_at", { ascending: false })
          .limit(200),
        supabase
          .from("assets")
          .select("id, market, symbol, base_code, display_name, sector, tick_size, is_liquid, is_syariah, is_fca, last_price, price_change_24h_pct, avg_daily_value")
          .eq("market", market)
          .eq("is_active", true)
          .order("avg_daily_value", { ascending: false, nullsFirst: false })
          .limit(100),
        supabase.from("user_watchlists").select("asset_id").eq("user_id", uid),
        fetchRunningAssetIds(supabase),
      ]);

      if (!cancelled) {
        setSignals((sigResp.data as SignalRow[]) ?? []);
        setAssets((assetResp.data as AssetRow[]) ?? []);
        setWatchlistIds(new Set((wlResp.data ?? []).map((r: { asset_id: string }) => r.asset_id)));
        setActiveTradeAssetIds(runningIds);
        setLoading(false);
      }
    };

    void loadAll();
    const channel = supabase
      .channel(`signals-board-${market}`)
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "signals", filter: `market=eq.${market}` },
        () => void loadAll()
      )
      .subscribe();

    return () => {
      cancelled = true;
      void supabase.removeChannel(channel);
    };
  }, [market]);

  const toggleWatchlist = async (assetId: string) => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase || !userId) return;
    if (watchlistIds.has(assetId)) {
      await supabase.from("user_watchlists").delete().eq("user_id", userId).eq("asset_id", assetId);
      setWatchlistIds((prev) => {
        const next = new Set(prev);
        next.delete(assetId);
        return next;
      });
    } else {
      await supabase.from("user_watchlists").insert({ user_id: userId, asset_id: assetId });
      setWatchlistIds((prev) => new Set(prev).add(assetId));
    }
  };

  const scoreFor = (s: SignalRow) =>
    scoreMode === "technical"
      ? Number(s.tech_score)
      : scoreMode === "context"
      ? Number(s.context_score)
      : Number(s.confidence_score);

  // PRD v1.1 Sec 5.1: Dynamic Top 50, strictly 1 asset = 1 row (highest score in selected mode)
  const top50Signals = useMemo(() => {
    const filtered = signals.filter((s) => {
      if (strategyFilter !== "all" && s.strategy_type !== strategyFilter) return false;
      if (market === "crypto" && directionFilter === "LONG" && s.direction !== "LONG") return false;
      if (market === "idx" && syariahOnly && !s.assets?.is_syariah) return false;
      if (validityFilter === "active" && !["IDEAL", "LATE"].includes(s.validity_status)) return false;
      if (validityFilter === "ideal" && s.validity_status !== "IDEAL") return false;
      if (scoreFor(s) < minScore) return false;
      return true;
    });

    const bestByAsset = new Map<string, SignalRow>();
    for (const s of filtered) {
      const existing = bestByAsset.get(s.asset_id);
      if (!existing || scoreFor(s) > scoreFor(existing)) {
        bestByAsset.set(s.asset_id, s);
      }
    }
    return Array.from(bestByAsset.values())
      .sort((a, b) => scoreFor(b) - scoreFor(a))
      .slice(0, 50);
  }, [signals, strategyFilter, directionFilter, syariahOnly, validityFilter, minScore, scoreMode, market]);

  const watchlistAssets = useMemo(
    () => assets.filter((a) => watchlistIds.has(a.id)),
    [assets, watchlistIds]
  );

  const universeAssets = useMemo(
    () =>
      assets
        .filter((a) => a.is_liquid && (market !== "idx" || !syariahOnly || a.is_syariah))
        .slice(0, 50),
    [assets, market, syariahOnly]
  );

  return (
    <div className="min-h-screen">
      <TopBar activeMarket={market} onMarketChange={setMarket} />

      <main className="mx-auto max-w-7xl space-y-5 px-4 py-5">
        {/* View Tabs & Summary */}
        <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-[#121826] p-4">
          <div className="flex flex-wrap items-center gap-2 text-xs font-medium">
            <button
              type="button"
              onClick={() => setViewTab("signals")}
              className={`rounded-lg px-3 py-1.5 transition ${
                viewTab === "signals"
                  ? "bg-emerald-500/20 text-emerald-300"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              }`}
            >
              Top 50 Sinyal ({top50Signals.length})
            </button>
            <button
              type="button"
              onClick={() => setViewTab("watchlist")}
              className={`rounded-lg px-3 py-1.5 transition ${
                viewTab === "watchlist"
                  ? "bg-amber-500/20 text-amber-300"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              }`}
            >
              My Watchlist ({watchlistAssets.length})
            </button>
            <button
              type="button"
              onClick={() => setViewTab("universe")}
              className={`rounded-lg px-3 py-1.5 transition ${
                viewTab === "universe"
                  ? "bg-sky-500/20 text-sky-300"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              }`}
            >
              Universe Likuid ({universeAssets.length})
            </button>
          </div>

          <div className="text-xs text-slate-400">
            {market === "crypto"
              ? "Kripto • 1 Aset = 1 Baris (Strict Threshold ≥ 65 & R:R ≥ 1:1.5)"
              : "Saham IDX (BEI) • 1 Aset = 1 Baris (Delay Data Intraday ~15m)"}
          </div>
        </section>

        {/* Filter Bar */}
        {viewTab === "signals" && (
          <section className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-800 bg-[#121826] p-3.5 text-xs">
            <select
              value={scoreMode}
              onChange={(e) => setScoreMode(e.target.value as ScoreMode)}
              className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-200"
            >
              <option value="combined">Metode: Gabungan</option>
              <option value="technical">Metode: Teknikal</option>
              <option value="context">
                Metode: {market === "crypto" ? "Sentimen" : "Fundamental"}
              </option>
            </select>

            <select
              value={strategyFilter}
              onChange={(e) => setStrategyFilter(e.target.value as "all" | StrategyType)}
              className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-200"
            >
              <option value="all">Tipe: Semua Strategi</option>
              <option value="scalping">Scalping</option>
              <option value="intraday">Intraday</option>
              <option value="breakout">Breakout</option>
              <option value="swing">Swing / Hold</option>
            </select>

            {market === "crypto" ? (
              <select
                value={directionFilter}
                onChange={(e) => setDirectionFilter(e.target.value as "ALL" | "LONG")}
                className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-200"
              >
                <option value="ALL">Arah: LONG &amp; SHORT</option>
                <option value="LONG">Arah: LONG saja</option>
              </select>
            ) : (
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-200">
                <input
                  type="checkbox"
                  checked={syariahOnly}
                  onChange={(e) => setSyariahOnly(e.target.checked)}
                  className="accent-sky-400"
                />
                Hanya Syariah (ISSI)
              </label>
            )}

            <select
              value={validityFilter}
              onChange={(e) => setValidityFilter(e.target.value as "active" | "ideal" | "all")}
              className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-200"
            >
              <option value="active">Status: IDEAL + LATE</option>
              <option value="ideal">Status: Hanya IDEAL</option>
              <option value="all">Status: Termasuk Riwayat</option>
            </select>

            <label className="ml-auto inline-flex items-center gap-2 text-slate-300">
              <span>Min Skor: <strong>{minScore}/100</strong></span>
              <input
                type="range"
                min={65}
                max={95}
                step={5}
                value={minScore}
                onChange={(e) => setMinScore(Number(e.target.value))}
                className="w-24 accent-emerald-500"
              />
            </label>
          </section>
        )}

        {!configured ? (
          <section className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-5 text-sm text-amber-200">
            Tambahkan <code>NEXT_PUBLIC_SUPABASE_URL</code> dan <code>NEXT_PUBLIC_SUPABASE_ANON_KEY</code> di Vercel.
          </section>
        ) : authRequired ? (
          <section className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center">
            <p className="text-sm text-slate-300">Silakan masuk dengan akun Supabase Anda.</p>
            <Link
              href="/login"
              className="mt-4 inline-block rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
            >
              Masuk ke Dashboard
            </Link>
          </section>
        ) : loading ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center text-xs text-slate-400">
            Memuat data pasar...
          </div>
        ) : viewTab === "signals" ? (
          top50Signals.length === 0 ? (
            <div className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center text-xs text-slate-400">
              <p className="text-sm font-medium text-slate-200">
                Belum ada sinyal aktif yang lolos Strict Threshold (Skor ≥ {minScore}/100 &amp; R:R ≥ 1:1.5).
              </p>
              <p className="mt-1">
                Sistem tidak memaksakan sinyal lemah. Kamu tetap bisa membuka tab{" "}
                <button
                  type="button"
                  onClick={() => setViewTab("universe")}
                  className="text-emerald-400 underline"
                >
                  Universe Likuid
                </button>{" "}
                untuk membuka Live Chart KLineChart aset mana pun.
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto rounded-xl border border-slate-800 bg-[#121826]">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 text-slate-400">
                  <tr>
                    <th className="px-3 py-3">#</th>
                    <th className="px-3 py-3">Aset</th>
                    <th className="px-3 py-3">Strategi</th>
                    <th className="px-3 py-3">Status &amp; Freshness</th>
                    <th className="px-3 py-3">Skor</th>
                    <th className="px-3 py-3">Entry Zone / SL / TP1</th>
                    <th className="px-3 py-3 text-right">Aksi</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {top50Signals.map((s, idx) => {
                    const score = Math.round(scoreFor(s));
                    const curPrice = s.assets?.last_price ?? s.signal_close_price;
                    const live = computeLiveValidity({
                      direction: s.direction,
                      entryMin: Number(s.entry_min),
                      entryMax: Number(s.entry_max),
                      stopLoss: Number(s.stop_loss),
                      tp1: Number(s.tp1),
                      currentPrice: Number(curPrice),
                      expiresAt: s.expires_at,
                    });
                    const badgeClass =
                      live.status === "IDEAL"
                        ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                        : live.status === "LATE"
                        ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                        : "bg-slate-800 text-slate-400 border-slate-700";

                    return (
                      <tr key={s.id} className="hover:bg-slate-800/40">
                        <td className="px-3 py-3 text-slate-500">{idx + 1}</td>
                        <td className="px-3 py-3">
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => void toggleWatchlist(s.asset_id)}
                              className="text-slate-500 hover:text-amber-400"
                              title="Pin Watchlist"
                            >
                              <Star
                                className={`h-3.5 w-3.5 ${
                                  watchlistIds.has(s.asset_id) ? "fill-amber-400 text-amber-400" : ""
                                }`}
                              />
                            </button>
                            <div>
                              <div className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-100">
                                <span>{s.assets?.base_code ?? s.asset_id.slice(0, 6)}</span>
                                <span
                                  className={`rounded px-1.5 py-0.5 text-[10px] ${
                                    s.direction === "LONG"
                                      ? "bg-emerald-500/20 text-emerald-300"
                                      : "bg-rose-500/20 text-rose-300"
                                  }`}
                                >
                                  {s.direction}
                                </span>
                                {activeTradeAssetIds.has(s.asset_id) && (
                                  <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                                    Sedang Di-Trade
                                  </span>
                                )}
                              </div>
                              <div className="text-[11px] text-slate-500">{s.assets?.symbol}</div>
                            </div>
                          </div>
                        </td>
                        <td className="px-3 py-3">
                          <div className="capitalize text-slate-200">
                            {s.strategy_type} ({s.timeframe})
                          </div>
                          {s.is_delayed_beta && (
                            <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                              Delayed / Beta
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-3">
                          <span className={`inline-block rounded border px-2 py-0.5 text-[11px] font-medium ${badgeClass}`}>
                            {live.status}
                            {live.status === "LATE" ? ` • R:R 1:${live.liveRr}` : ""}
                          </span>
                          {live.nearSlWarning && (
                            <div className="mt-0.5 text-[10px] text-amber-400">Dekat SL</div>
                          )}
                          <div className="mt-0.5 text-[10px] text-slate-500">
                            {formatRelativeAge(s.created_at)}
                            {s.data_delay_seconds > 60 ? ` • delay ${Math.round(s.data_delay_seconds / 60)}m` : ""}
                          </div>
                        </td>
                        <td className="px-3 py-3">
                          <div className="font-mono font-semibold text-slate-100">Skor {score}/100</div>
                          <div className="mt-1 h-1.5 w-20 overflow-hidden rounded-full bg-slate-800">
                            <div
                              className="h-full bg-emerald-400"
                              style={{ width: `${Math.min(100, score)}%` }}
                            />
                          </div>
                        </td>
                        <td className="px-3 py-3 font-mono text-[11px]">
                          <div className="text-sky-300">
                            Entry: {s.entry_min} – {s.entry_max}
                          </div>
                          <div className="text-rose-400">SL: {s.stop_loss}</div>
                          <div className="text-emerald-400">
                            TP1: {s.tp1} (1:{s.initial_rr})
                          </div>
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
          )
        ) : (
          <div className="overflow-x-auto rounded-xl border border-slate-800 bg-[#121826]">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="px-4 py-3">#</th>
                  <th className="px-4 py-3">Simbol</th>
                  <th className="px-4 py-3 text-right">Harga Terakhir</th>
                  <th className="px-4 py-3 text-right">24h %</th>
                  <th className="px-4 py-3 text-right">
                    {market === "crypto" ? "Vol 24h (USD)" : "Avg Val 20D (IDR)"}
                  </th>
                  <th className="px-4 py-3 text-right">Aksi</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {(viewTab === "watchlist" ? watchlistAssets : universeAssets).map((asset, idx) => (
                  <tr key={asset.id} className="hover:bg-slate-800/40">
                    <td className="px-4 py-3 text-slate-500">{idx + 1}</td>
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => void toggleWatchlist(asset.id)}
                          className="text-slate-500 hover:text-amber-400"
                        >
                          <Star
                            className={`h-3.5 w-3.5 ${
                              watchlistIds.has(asset.id) ? "fill-amber-400 text-amber-400" : ""
                            }`}
                          />
                        </button>
                        <div>
                          <div className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-100">
                            <span>{asset.base_code}</span>
                            {asset.is_syariah && (
                              <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] text-sky-300">
                                ISSI
                              </span>
                            )}
                            {activeTradeAssetIds.has(asset.id) && (
                              <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                                Sedang Di-Trade
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] text-slate-500">{asset.symbol}</div>
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right font-mono text-slate-200">
                      {asset.last_price != null ? asset.last_price.toLocaleString("en-US") : "—"}
                    </td>
                    <td
                      className={`px-4 py-3 text-right font-mono ${
                        (asset.price_change_24h_pct ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"
                      }`}
                    >
                      {asset.price_change_24h_pct != null
                        ? `${asset.price_change_24h_pct >= 0 ? "+" : ""}${asset.price_change_24h_pct.toFixed(2)}%`
                        : "—"}
                    </td>
                    <td className="px-4 py-3 text-right font-mono text-slate-300">
                      {asset.avg_daily_value != null
                        ? Math.round(asset.avg_daily_value).toLocaleString("en-US")
                        : "—"}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <Link
                        href={`/chart/${encodeURIComponent(asset.symbol)}?market=${asset.market}`}
                        className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] text-slate-200 hover:border-emerald-500/50 hover:text-emerald-300"
                      >
                        <LineChart className="h-3.5 w-3.5" /> Buka Chart
                      </Link>
                    </td>
                  </tr>
                ))}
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
