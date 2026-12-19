"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { TradingChart } from "@/components/chart/TradingChart";
import type { Market } from "@/lib/types";

function AssetChartContent() {
  const params = useParams<{ symbol: string }>();
  const search = useSearchParams();
  const symbol = decodeURIComponent(params?.symbol ?? "BTCUSDT");
  const market = (search.get("market") === "idx" ? "idx" : "crypto") as Market;
  const [livePrice, setLivePrice] = useState<number | null>(null);

  return (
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
            <h1 className="text-base font-semibold text-slate-100">
              {symbol} ({market === "crypto" ? "KRIPTO" : "SAHAM IDX"})
            </h1>
            {livePrice !== null && (
              <p className="font-mono text-xs text-emerald-300">
                Harga terakhir: {livePrice.toLocaleString("en-US")}
              </p>
            )}
          </div>
        </div>
      </div>

      <TradingChart market={market} symbol={symbol} onLivePrice={setLivePrice} />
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
