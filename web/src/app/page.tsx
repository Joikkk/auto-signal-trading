"use client";

import { useEffect, useState } from "react";
import { TopBar } from "@/components/TopBar";
import { getSupabaseBrowserClient, isSupabaseConfigured } from "@/lib/supabase";

interface AssetRow {
  id: string;
  symbol: string;
  base_code: string;
  display_name: string;
  sector: string | null;
  is_liquid: boolean;
  is_syariah: boolean;
  last_price: number | null;
  price_change_24h_pct: number | null;
  avg_daily_value: number | null;
}

export default function HomePage() {
  const [market, setMarket] = useState<"crypto" | "idx">("crypto");
  const [assets, setAssets] = useState<AssetRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [authRequired, setAuthRequired] = useState(false);

  const configured = isSupabaseConfigured();

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) {
      setLoading(false);
      return;
    }

    let cancelled = false;
    const load = async () => {
      setLoading(true);
      const { data: sessionData } = await supabase.auth.getSession();
      if (!sessionData.session) {
        if (!cancelled) {
          setAuthRequired(true);
          setAssets([]);
          setLoading(false);
        }
        return;
      }
      setAuthRequired(false);
      const { data } = await supabase
        .from("assets")
        .select(
          "id, symbol, base_code, display_name, sector, is_liquid, is_syariah, last_price, price_change_24h_pct, avg_daily_value"
        )
        .eq("market", market)
        .eq("is_liquid", true)
        .order("avg_daily_value", { ascending: false, nullsFirst: false })
        .limit(50);

      if (!cancelled) {
        setAssets((data as AssetRow[]) ?? []);
        setLoading(false);
      }
    };

    void load();
    return () => {
      cancelled = true;
    };
  }, [market]);

  return (
    <div className="min-h-screen">
      <TopBar activeMarket={market} onMarketChange={setMarket} />

      <main className="mx-auto max-w-7xl space-y-6 px-4 py-6">
        <section className="rounded-xl border border-slate-800 bg-[#121826] p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-lg font-semibold text-slate-100">
                {market === "crypto"
                  ? "Kripto USDⓈ-M Perpetual — Stage-1 Universe (Top 50 Likuid)"
                  : "Saham IDX (BEI) — Stage-1 Universe (Top 50 Likuid)"}
              </h1>
              <p className="mt-1 text-xs text-slate-400">
                Sprint 1 Foundation aktif: Master universe, Heartbeat Local Runner, dan cache OHLCV.
                Mesin sinyal multi-strategi &amp; KLineChart workspace menyusul di Sprint 2–4.
              </p>
            </div>
            <span className="rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-300">
              {assets.length} aset terpantau
            </span>
          </div>
        </section>

        {!configured ? (
          <section className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-5 text-sm text-amber-200">
            <h2 className="font-semibold">Konfigurasi Supabase Belum Terpasang</h2>
            <p className="mt-1 text-xs text-amber-200/80">
              Tambahkan <code className="rounded bg-slate-900 px-1.5 py-0.5">NEXT_PUBLIC_SUPABASE_URL</code> dan{" "}
              <code className="rounded bg-slate-900 px-1.5 py-0.5">NEXT_PUBLIC_SUPABASE_ANON_KEY</code> di Vercel
              Environment Variables (atau <code className="rounded bg-slate-900 px-1.5 py-0.5">web/.env.local</code>) lalu redeploy.
            </p>
          </section>
        ) : authRequired ? (
          <section className="rounded-xl border border-slate-800 bg-[#121826] p-6 text-center">
            <p className="text-sm text-slate-300">
              Silakan masuk dengan akun Supabase Anda untuk melihat data pasar &amp; sinyal.
            </p>
            <a
              href="/login"
              className="mt-4 inline-block rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
            >
              Masuk ke Dashboard
            </a>
          </section>
        ) : loading ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center text-sm text-slate-400">
            Memuat daftar aset {market === "crypto" ? "Kripto" : "IDX"}...
          </div>
        ) : assets.length === 0 ? (
          <div className="rounded-xl border border-slate-800 bg-[#121826] p-8 text-center text-sm text-slate-400">
            Belum ada aset tersimpan di Supabase. Jalankan Local Runner (<code className="text-slate-200">docker compose up -d</code>) untuk mengisi Stage-1 Universe.
          </div>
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
                  <th className="px-4 py-3">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {assets.map((asset, idx) => (
                  <tr key={asset.id} className="hover:bg-slate-800/40">
                    <td className="px-4 py-3 text-slate-500">{idx + 1}</td>
                    <td className="px-4 py-3">
                      <div className="font-semibold text-slate-100">{asset.base_code}</div>
                      <div className="text-[11px] text-slate-500">{asset.symbol}</div>
                    </td>
                    <td className="px-4 py-3 text-right font-mono text-slate-200">
                      {asset.last_price != null ? asset.last_price.toLocaleString("en-US") : "—"}
                    </td>
                    <td
                      className={`px-4 py-3 text-right font-mono ${
                        (asset.price_change_24h_pct ?? 0) >= 0
                          ? "text-emerald-400"
                          : "text-rose-400"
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
                    <td className="px-4 py-3">
                      <span className="rounded bg-emerald-500/15 px-2 py-0.5 text-[11px] text-emerald-300">
                        Likuid
                      </span>
                      {asset.is_syariah && (
                        <span className="ml-1.5 rounded bg-sky-500/15 px-2 py-0.5 text-[11px] text-sky-300">
                          ISSI
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </main>
    </div>
  );
}
