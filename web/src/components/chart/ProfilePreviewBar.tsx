"use client";

import { RotateCcw } from "lucide-react";
import { getSourceModeBadge, SMC_3PROFILE_IDS } from "@/lib/smc-profiles";
import type { Market } from "@/lib/types";

interface ProfilePreviewBarProps {
  market: Market;
  symbol: string;
  tier?: "signal" | "watchlist";
  sourceProfileId: string;
  previewProfileId: string;
  availableProfileIds: string[];
  hasPreviewMatch: boolean;
  loadingPeers?: boolean;
  onChangePreview: (profileId: string) => void;
  onReset: () => void;
}

export function ProfilePreviewBar({
  market,
  symbol,
  tier,
  sourceProfileId,
  previewProfileId,
  availableProfileIds,
  hasPreviewMatch,
  loadingPeers = false,
  onChangePreview,
  onReset,
}: ProfilePreviewBarProps) {
  const isPreviewMode = previewProfileId !== sourceProfileId;
  const sourceBadge = getSourceModeBadge(sourceProfileId, null);
  const dataSourceLabel = market === "crypto" ? "Binance Vision" : "Yahoo Finance";

  const optionIds = Array.from(
    new Set([sourceProfileId, ...SMC_3PROFILE_IDS, ...availableProfileIds].filter(Boolean))
  );

  return (
    <div
      className={`space-y-2 rounded-xl border px-3 py-2.5 text-xs ${
        isPreviewMode
          ? "border-amber-500/45 bg-amber-500/10"
          : "border-slate-800 bg-slate-900/70"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        {/* Left: Locked Original Signal Source + Tier + Data Source context */}
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
            Asli / Signal Source
          </span>
          <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${sourceBadge.className}`}>
            {sourceProfileId}
          </span>
          <span
            className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${
              tier === "watchlist"
                ? "border-amber-500/40 bg-amber-500/15 text-amber-300"
                : "border-slate-700 bg-slate-800 text-slate-300"
            }`}
          >
            tier: {tier ?? "signal"}
          </span>
          <span className="rounded border border-slate-700 bg-slate-950/70 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
            Feed: {dataSourceLabel}
          </span>
          {isPreviewMode && (
            <span className="rounded border border-amber-400/60 bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-amber-200">
              Mode Preview / Banding
            </span>
          )}
        </div>

        {/* Right: UI-Only Profile Switcher + Reset Button */}
        <div className="flex flex-wrap items-center gap-1.5">
          <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-300">
            <span className="text-slate-400">Preview Chart:</span>
            <select
              value={previewProfileId}
              onChange={(e) => onChangePreview(e.target.value)}
              aria-label="Profile Switcher (Preview UI Saja)"
              className="min-h-[36px] rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 font-mono text-[11px] text-slate-100 md:min-h-0"
            >
              {optionIds.map((pid) => {
                const isOrig = pid === sourceProfileId;
                const hasData = isOrig || availableProfileIds.includes(pid);
                return (
                  <option key={pid} value={pid}>
                    {isOrig ? `★ ${pid} (Asli)` : `${pid}${hasData ? " • ada sinyal" : " • kosong"}`}
                  </option>
                );
              })}
            </select>
          </label>
          {isPreviewMode && (
            <button
              type="button"
              onClick={onReset}
              className="inline-flex min-h-[36px] items-center gap-1 rounded-lg border border-amber-500/50 bg-amber-500/20 px-2.5 py-1 text-[11px] font-semibold text-amber-200 hover:bg-amber-500/30 md:min-h-0"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" /> Reset ke Profil Asli
            </button>
          )}
        </div>
      </div>

      {isPreviewMode && (
        <div className="text-[11px]">
          {loadingPeers ? (
            <span className="text-slate-400">Memuat data pembanding untuk {symbol}...</span>
          ) : hasPreviewMatch ? (
            <span className="text-amber-200/90">
              Menampilkan overlay pembanding <strong className="font-mono">{previewProfileId}</strong> pada{" "}
              <strong className="font-mono">{symbol}</strong> (UI preview saja — profil asli{" "}
              <strong className="font-mono">{sourceProfileId}</strong> &amp; statistik performa tidak berubah).
            </span>
          ) : (
            <div className="rounded-lg border border-amber-500/30 bg-slate-950/60 px-2.5 py-1.5 text-amber-200">
              Profil <strong className="font-mono">{previewProfileId}</strong> belum memiliki sinyal/trade pada{" "}
              <strong className="font-mono">{symbol}</strong>. Candle chart tetap dipertahankan; klik{" "}
              <button type="button" onClick={onReset} className="font-semibold underline">
                Reset ke Profil Asli
              </button>{" "}
              untuk kembali ke <strong className="font-mono">{sourceProfileId}</strong>.
            </div>
          )}
        </div>
      )}
    </div>
  );
}
