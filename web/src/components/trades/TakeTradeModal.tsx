"use client";

import { useState } from "react";
import { AlertTriangle, Lock, X } from "lucide-react";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { SignalRow } from "@/lib/types";
import { estimateLiquidationPrice } from "@/lib/validity";

export function TakeTradeModal({
  signal,
  livePrice,
  requireOnDemandAck = false,
  onClose,
  onSuccess,
}: {
  signal: SignalRow;
  livePrice?: number | null;
  requireOnDemandAck?: boolean;
  onClose: () => void;
  onSuccess?: () => void;
}) {
  const [entryPrice, setEntryPrice] = useState(
    String(livePrice ?? signal.entry_max)
  );
  const [capital, setCapital] = useState(signal.market === "idx" ? "10000000" : "1000");
  const [riskPct, setRiskPct] = useState("1");
  const [leverage, setLeverage] = useState("1");
  const [notes, setNotes] = useState("");
  const [onDemandAck, setOnDemandAck] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const entryNum = Number(entryPrice) || signal.entry_max;
  const sl = Number(signal.stop_loss);
  const levNum = signal.market === "idx" ? 1 : Math.max(1, Number(leverage) || 1);
  const riskPerUnit = Math.abs(entryNum - sl);
  const riskAmount = ((Number(capital) || 0) * (Number(riskPct) || 0)) / 100;

  const rawUnits = riskPerUnit > 0 ? riskAmount / riskPerUnit : 0;
  const positionSize =
    signal.market === "idx"
      ? Math.floor(rawUnits / 100) // lots (1 lot = 100 lembar)
      : Number(rawUnits.toFixed(4));

  const liqPrice =
    signal.market === "crypto"
      ? estimateLiquidationPrice(signal.direction, entryNum, levNum)
      : null;

  // PRD v1.1 Sec 5.6: Block confirmation if liquidation price is closer than SL!
  const liqCloserThanSl =
    liqPrice !== null &&
    (signal.direction === "LONG" ? liqPrice >= sl : liqPrice <= sl);

  const handleConfirm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (liqCloserThanSl || (requireOnDemandAck && !onDemandAck)) return;
    setError(null);
    const supabase = getSupabaseBrowserClient();
    if (!supabase) {
      setError("Supabase belum dikonfigurasi.");
      return;
    }
    const { data: userData } = await supabase.auth.getUser();
    if (!userData.user) {
      setError("Silakan login terlebih dahulu.");
      return;
    }

    setSaving(true);
    const { error: insertErr } = await supabase.from("active_trades").insert({
      user_id: userData.user.id,
      signal_id: signal.id || null,
      asset_id: signal.asset_id,
      market: signal.market,
      strategy_type: signal.strategy_type,
      direction: signal.direction,
      actual_entry_price: entryNum,
      locked_sl: signal.stop_loss,
      locked_tp1: signal.tp1,
      locked_tp2: signal.tp2,
      locked_tp3: signal.tp3,
      position_size: positionSize,
      leverage: levNum,
      liquidation_price: liqPrice,
      status: "OPEN",
      notes: notes.trim() || null,
    });
    setSaving(false);

    if (insertErr) {
      setError(insertErr.message);
      return;
    }
    onSuccess?.();
    onClose();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/70 backdrop-blur-xs sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Kunci dan Ambil Trade"
    >
      <form
        onSubmit={handleConfirm}
        className="safe-bottom max-h-[90dvh] w-full max-w-md space-y-4 overflow-y-auto overscroll-contain rounded-t-2xl border border-slate-800 bg-[#121826] p-4 pb-[max(1rem,env(safe-area-inset-bottom,0px))] text-xs sm:rounded-xl sm:p-5"
      >
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h2 className="text-sm font-semibold text-slate-100">
              Kunci &amp; Ambil Trade — {signal.assets?.base_code ?? signal.asset_id.slice(0, 6)}
            </h2>
            <p className="mt-0.5 text-[11px] text-slate-400">
              {signal.strategy_type.toUpperCase()} • {signal.direction} ({signal.timeframe}) — Angka SL/TP terkunci permanen.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Tutup Modal"
            className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-slate-800 hover:text-slate-100 active:bg-slate-800 sm:h-8 sm:w-8 sm:rounded"
          >
            <X className="h-5 w-5 sm:h-4 sm:w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="grid grid-cols-2 gap-2 rounded-lg border border-slate-800 bg-slate-900/70 p-3 font-mono text-[11px]">
          <div>SL Terkunci: <span className="text-rose-400">{signal.stop_loss}</span></div>
          <div>TP1 (1.5R): <span className="text-emerald-400">{signal.tp1}</span></div>
          <div>TP2 (2.5R): <span className="text-emerald-400">{signal.tp2}</span></div>
          <div>TP3 (4.0R): <span className="text-emerald-400">{signal.tp3}</span></div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="mb-1 block text-slate-400">Harga Entry Aktual</label>
            <input
              type="number"
              step="any"
              required
              value={entryPrice}
              onChange={(e) => setEntryPrice(e.target.value)}
              className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-base text-slate-100 sm:min-h-0 sm:px-2.5 sm:py-1.5 sm:text-xs"
            />
          </div>
          <div>
            <label className="mb-1 block text-slate-400">
              Modal ({signal.market === "idx" ? "IDR" : "USDT"})
            </label>
            <input
              type="number"
              step="any"
              value={capital}
              onChange={(e) => setCapital(e.target.value)}
              className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-base text-slate-100 sm:min-h-0 sm:px-2.5 sm:py-1.5 sm:text-xs"
            />
          </div>
          <div>
            <label className="mb-1 block text-slate-400">Risiko per Trade (%)</label>
            <input
              type="number"
              step="0.1"
              value={riskPct}
              onChange={(e) => setRiskPct(e.target.value)}
              className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-base text-slate-100 sm:min-h-0 sm:px-2.5 sm:py-1.5 sm:text-xs"
            />
          </div>
          {signal.market === "crypto" && (
            <div>
              <label className="mb-1 block text-slate-400">Leverage (x)</label>
              <input
                type="number"
                min="1"
                max="100"
                step="1"
                value={leverage}
                onChange={(e) => setLeverage(e.target.value)}
                className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-base text-slate-100 sm:min-h-0 sm:px-2.5 sm:py-1.5 sm:text-xs"
              />
            </div>
          )}
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
          <div className="flex justify-between gap-2 text-slate-300">
            <span>Estimasi Ukuran Posisi:</span>
            <strong className="font-mono text-emerald-300">
              {positionSize.toLocaleString("en-US")} {signal.market === "idx" ? "lot (×100 lbr)" : "unit"}
            </strong>
          </div>
          {liqPrice !== null && (
            <div className="mt-1 flex justify-between gap-2 text-slate-400">
              <span>Estimasi Harga Likuidasi ({levNum}x):</span>
              <strong className={`font-mono ${liqCloserThanSl ? "text-rose-400" : "text-amber-300"}`}>
                {liqPrice}
              </strong>
            </div>
          )}
        </div>

        {liqCloserThanSl && (
          <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-rose-300">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              <strong>Konfirmasi Diblokir:</strong> Harga likuidasi ({liqPrice}) lebih dekat dari Stop Loss ({sl}). Turunkan leverage agar SL selalu tercapai sebelum likuidasi.
            </span>
          </div>
        )}

        <div>
          <label className="mb-1 block text-slate-400">Catatan Pribadi (opsional)</label>
          <input
            type="text"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Mis. Entry breakout volume besar"
            className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-100 sm:min-h-0 sm:px-2.5 sm:py-1.5 sm:text-xs"
          />
        </div>

        {requireOnDemandAck && (
          <label className="flex cursor-pointer items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-[11px] text-amber-200">
            <input
              type="checkbox"
              checked={onDemandAck}
              onChange={(e) => setOnDemandAck(e.target.checked)}
              className="mt-0.5 h-4 w-4 shrink-0 accent-amber-400"
            />
            <span>
              Saya paham ini adalah <strong>analisa cepat browser — bukan sinyal engine</strong> dan tetap ingin mengunci trade ini.
            </span>
          </label>
        )}

        {error && <div className="text-rose-400">{error}</div>}

        <button
          type="submit"
          disabled={saving || liqCloserThanSl || (requireOnDemandAck && !onDemandAck)}
          className="inline-flex min-h-[48px] w-full items-center justify-center gap-1.5 rounded-lg bg-emerald-500 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-emerald-400 active:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50 sm:min-h-[40px] sm:py-2 sm:text-xs"
        >
          <Lock className="h-4 w-4 sm:h-3.5 sm:w-3.5" aria-hidden="true" />
          {saving ? "Menyimpan..." : "Kunci & Simpan ke Active Trades"}
        </button>
      </form>
    </div>
  );
}
