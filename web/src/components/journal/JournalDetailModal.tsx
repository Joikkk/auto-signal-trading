"use client";

import { useEffect, useMemo, useState } from "react";
import {
  Ban,
  CheckCircle2,
  ExternalLink,
  Save,
  Trash2,
  X,
  ZoomIn,
} from "lucide-react";
import {
  ALL_JOURNAL_STATUSES,
  JOURNAL_STATUS_META,
  computeJournalMetrics,
  computeResultR,
  detectDirection,
  formatJournalPrice,
  formatResultR,
  normalizePair,
  parseOptionalNum,
  type JournalDirection,
  type JournalEntryRow,
  type JournalMarket,
  type JournalScreenshot,
  type JournalStatus,
} from "@/lib/journal";
import { CopyCallButton } from "./CopyCallButton";
import { ScreenshotUploader, type PendingScreenshot } from "./ScreenshotUploader";

interface JournalDetailModalProps {
  entry: JournalEntryRow | null;
  signedUrls: Record<string, string>;
  referenceSuggestions: string[];
  onClose: () => void;
  onSave: (
    id: string,
    patch: Partial<JournalEntryRow>,
    newScreenshots: PendingScreenshot[],
    removedScreenshotPaths: string[]
  ) => Promise<void>;
  onDelete: (entry: JournalEntryRow) => Promise<void>;
}

export function JournalDetailModal({
  entry,
  signedUrls,
  referenceSuggestions,
  onClose,
  onSave,
  onDelete,
}: JournalDetailModalProps) {
  const [pair, setPair] = useState("");
  const [market, setMarket] = useState<string>("");
  const [direction, setDirection] = useState<JournalDirection>("LONG");
  const [manualDir, setManualDir] = useState(true);
  const [status, setStatus] = useState<JournalStatus>("limit");
  const [tradeDate, setTradeDate] = useState("");
  const [entryPrice, setEntryPrice] = useState("");
  const [secondEntry, setSecondEntry] = useState("");
  const [secondEntryFilled, setSecondEntryFilled] = useState(false);
  const [fullTp, setFullTp] = useState("");
  const [slPrice, setSlPrice] = useState("");
  const [entryReason, setEntryReason] = useState("");
  const [reference, setReference] = useState("");
  const [tradeNotes, setTradeNotes] = useState("");

  // Close trade fields
  const [exitPrice, setExitPrice] = useState("");
  const [resultR, setResultR] = useState("");
  const [resultRManual, setResultRManual] = useState(false);
  const [pnlAmount, setPnlAmount] = useState("");

  // Screenshots
  const [existingShots, setExistingShots] = useState<JournalScreenshot[]>([]);
  const [removedPaths, setRemovedPaths] = useState<string[]>([]);
  const [pendingShots, setPendingShots] = useState<PendingScreenshot[]>([]);
  const [lightboxUrl, setLightboxUrl] = useState<string | null>(null);

  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!entry) return;
    setPair(entry.pair);
    setMarket(entry.market ?? "");
    setDirection(entry.direction);
    setManualDir(true);
    setStatus(entry.status);
    setTradeDate(entry.trade_date);
    setEntryPrice(entry.entry_price != null ? String(entry.entry_price) : "");
    setSecondEntry(entry.second_entry != null ? String(entry.second_entry) : "");
    setSecondEntryFilled(Boolean(entry.second_entry_filled));
    setFullTp(entry.full_tp != null ? String(entry.full_tp) : "");
    setSlPrice(entry.sl_price != null ? String(entry.sl_price) : "");
    setEntryReason(entry.entry_reason ?? "");
    setReference(entry.reference ?? "");
    setTradeNotes(entry.trade_notes ?? "");
    setExitPrice(entry.exit_price != null ? String(entry.exit_price) : "");
    setResultR(entry.result_r != null ? String(entry.result_r) : "");
    setResultRManual(entry.result_r != null);
    setPnlAmount(entry.pnl_amount != null ? String(entry.pnl_amount) : "");
    setExistingShots(Array.isArray(entry.screenshots) ? entry.screenshots : []);
    setRemovedPaths([]);
    setPendingShots([]);
    setLightboxUrl(null);
    setConfirmDelete(false);
    setErrorMsg(null);
  }, [entry]);

  // Close on Escape
  useEffect(() => {
    if (!entry) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (lightboxUrl) setLightboxUrl(null);
        else onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [entry, lightboxUrl, onClose]);

  const parsedEntry = parseOptionalNum(entryPrice);
  const parsedSecond = parseOptionalNum(secondEntry);
  const parsedTp = parseOptionalNum(fullTp);
  const parsedSl = parseOptionalNum(slPrice);
  const parsedExit = parseOptionalNum(exitPrice);

  // Auto-detect direction if user edits entry/tp and didn't lock manual direction
  useEffect(() => {
    if (!manualDir && parsedEntry != null && parsedTp != null) {
      setDirection(detectDirection(parsedEntry, parsedTp, direction));
    }
  }, [manualDir, parsedEntry, parsedTp, direction]);

  const metrics = useMemo(
    () =>
      computeJournalMetrics({
        direction,
        entry_price: parsedEntry,
        second_entry: parsedSecond,
        second_entry_filled: secondEntryFilled,
        sl_price: parsedSl,
        full_tp: parsedTp,
      }),
    [direction, parsedEntry, parsedSecond, secondEntryFilled, parsedSl, parsedTp]
  );

  // Auto-calculate Result R when exitPrice changes (unless manually overridden)
  useEffect(() => {
    if (resultRManual) return;
    if (parsedExit == null) return;
    const r = computeResultR({
      direction,
      entry_price: parsedEntry,
      second_entry: parsedSecond,
      second_entry_filled: secondEntryFilled,
      sl_price: parsedSl,
      exit_price: parsedExit,
    });
    if (r != null) {
      setResultR(String(r));
    }
  }, [
    resultRManual,
    direction,
    parsedEntry,
    parsedSecond,
    secondEntryFilled,
    parsedSl,
    parsedExit,
  ]);

  if (!entry) return null;

  const refPrices = [entryPrice, secondEntry, slPrice, fullTp];

  const handlePersist = async (overrideStatus?: JournalStatus) => {
    const cleanPair = normalizePair(pair);
    if (!cleanPair) {
      setErrorMsg("Pair wajib diisi.");
      return;
    }

    const nextStatus = overrideStatus ?? status;
    const parsedR = parseOptionalNum(resultR);
    const parsedPnl = parseOptionalNum(pnlAmount);

    setSaving(true);
    setErrorMsg(null);
    try {
      await onSave(
        entry.id,
        {
          pair: cleanPair,
          market: (market || null) as JournalMarket | null,
          direction,
          status: nextStatus,
          trade_date: tradeDate || entry.trade_date,
          entry_price: parsedEntry,
          second_entry: parsedSecond,
          second_entry_filled: secondEntryFilled,
          full_tp: parsedTp,
          sl_price: parsedSl,
          exit_price: parsedExit,
          result_r: parsedR,
          pnl_amount: parsedPnl,
          entry_reason: entryReason.trim() || null,
          reference: reference.trim() || null,
          trade_notes: tradeNotes.trim() || null,
          screenshots: existingShots,
          closed_at:
            nextStatus === "closed"
              ? entry.closed_at ?? new Date().toISOString()
              : nextStatus === "cancelled"
              ? null
              : entry.closed_at,
        },
        pendingShots,
        removedPaths
      );
      onClose();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Gagal menyimpan perubahan.");
    } finally {
      setSaving(false);
    }
  };

  const handleRemoveExistingShot = (path: string) => {
    setExistingShots((prev) => prev.filter((s) => s.path !== path));
    setRemovedPaths((prev) => [...prev, path]);
  };

  const handleDeleteEntry = async () => {
    setDeleting(true);
    setErrorMsg(null);
    try {
      await onDelete(entry);
      onClose();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Gagal menghapus jurnal.");
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-2 backdrop-blur-xs sm:p-4"
      onClick={onClose}
    >
      <div
        className="flex max-h-[92dvh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-slate-700/80 bg-[#0f1624] shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-[#0b101b] px-4 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-bold text-slate-100">
              {normalizePair(pair || entry.pair)}
            </span>
            <span
              className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${
                direction === "LONG"
                  ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                  : "border-rose-500/40 bg-rose-500/15 text-rose-300"
              }`}
            >
              {direction}
            </span>
            <span
              className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${JOURNAL_STATUS_META[status].badgeCls}`}
            >
              {JOURNAL_STATUS_META[status].label}
            </span>
            {entry.result_r != null && (
              <span
                className={`rounded-full px-2 py-0.5 font-mono text-[11px] font-semibold tabular-nums ${
                  Number(entry.result_r) > 0
                    ? "bg-emerald-500/15 text-emerald-300"
                    : Number(entry.result_r) < 0
                    ? "bg-rose-500/15 text-rose-300"
                    : "bg-slate-800 text-slate-300"
                }`}
              >
                {formatResultR(entry.result_r)}
              </span>
            )}
          </div>

          <div className="flex items-center gap-2">
            <CopyCallButton
              pair={pair || entry.pair}
              direction={direction}
              entry_price={parsedEntry}
              second_entry={parsedSecond}
              second_entry_filled={secondEntryFilled}
              sl_price={parsedSl}
              full_tp={parsedTp}
              rawStrings={{
                entry_price: entryPrice,
                second_entry: secondEntry,
                sl_price: slPrice,
                full_tp: fullTp,
              }}
              size="sm"
            />
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              aria-label="Tutup modal"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Scrollable Body */}
        <div className="flex-1 space-y-5 overflow-y-auto px-4 py-4 text-xs">
          {errorMsg && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-rose-200">
              {errorMsg}
            </div>
          )}

          {/* Auto-calculated TP summary bar */}
          <div className="grid grid-cols-2 gap-2 rounded-xl border border-slate-800 bg-slate-950/70 p-3 sm:grid-cols-5">
            <div>
              <p className="text-[10px] uppercase tracking-wider text-slate-500">Entry Efektif</p>
              <p className="mt-0.5 font-mono text-xs font-semibold text-slate-100 tabular-nums">
                {formatJournalPrice(metrics.effectiveEntry, refPrices)}
              </p>
            </div>
            <div>
              <p className="text-[10px] uppercase tracking-wider text-slate-500">1R Distance</p>
              <p className="mt-0.5 font-mono text-xs font-semibold text-slate-300 tabular-nums">
                {formatJournalPrice(metrics.risk1R, refPrices)}
              </p>
            </div>
            <div>
              <p className="text-[10px] uppercase tracking-wider text-emerald-400/80">
                TP 1 (1R Notif)
              </p>
              <p className="mt-0.5 font-mono text-xs font-semibold text-emerald-300 tabular-nums">
                {formatJournalPrice(metrics.tp1, refPrices)}
              </p>
            </div>
            <div>
              <p className="text-[10px] uppercase tracking-wider text-emerald-400/80">
                TP 2 (1:3)
              </p>
              <p className="mt-0.5 font-mono text-xs font-semibold text-emerald-300 tabular-nums">
                {formatJournalPrice(metrics.tp2, refPrices)}
              </p>
            </div>
            <div>
              <p className="text-[10px] uppercase tracking-wider text-emerald-400/80">
                TP 3 (Full TP){metrics.fullTpR != null ? ` · ${metrics.fullTpR}R` : ""}
              </p>
              <p className="mt-0.5 font-mono text-xs font-semibold text-emerald-200 tabular-nums">
                {formatJournalPrice(metrics.tp3, refPrices)}
              </p>
            </div>
          </div>

          {/* Core Form Fields */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <label className="space-y-1">
              <span className="text-[11px] font-medium text-slate-400">Pair *</span>
              <input
                type="text"
                value={pair}
                onChange={(e) => setPair(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
              />
            </label>

            <label className="space-y-1">
              <span className="text-[11px] font-medium text-slate-400">Market (Opsional)</span>
              <select
                value={market}
                onChange={(e) => setMarket(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
              >
                <option value="">— Kosong —</option>
                <option value="Crypto">Crypto</option>
                <option value="IDX">IDX</option>
                <option value="Lainnya">Lainnya</option>
              </select>
            </label>

            <div className="space-y-1">
              <span className="text-[11px] font-medium text-slate-400">Direction</span>
              <div className="grid grid-cols-2 gap-1.5">
                {(["LONG", "SHORT"] as const).map((d) => (
                  <button
                    key={d}
                    type="button"
                    onClick={() => {
                      setDirection(d);
                      setManualDir(true);
                    }}
                    className={`rounded-lg border py-2 text-xs font-semibold transition-colors ${
                      direction === d
                        ? d === "LONG"
                          ? "border-emerald-500/60 bg-emerald-500/20 text-emerald-200"
                          : "border-rose-500/60 bg-rose-500/20 text-rose-200"
                        : "border-slate-800 bg-slate-950 text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {d}
                  </button>
                ))}
              </div>
            </div>

            <label className="space-y-1">
              <span className="text-[11px] font-medium text-slate-400">Status</span>
              <select
                value={status}
                onChange={(e) => setStatus(e.target.value as JournalStatus)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
              >
                {ALL_JOURNAL_STATUSES.map((st) => (
                  <option key={st} value={st}>
                    {JOURNAL_STATUS_META[st].label}
                  </option>
                ))}
              </select>
            </label>

            <label className="space-y-1">
              <span className="text-[11px] font-medium text-slate-400">Trade Date</span>
              <input
                type="date"
                value={tradeDate}
                onChange={(e) => setTradeDate(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
              />
            </label>

            <label className="space-y-1">
              <span className="text-[11px] font-medium text-slate-400">Entry Price</span>
              <input
                type="text"
                inputMode="decimal"
                value={entryPrice}
                onChange={(e) => {
                  setEntryPrice(e.target.value);
                  setManualDir(false);
                }}
                placeholder="0.00"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono text-xs text-slate-100 tabular-nums focus:border-emerald-500 focus:outline-none"
              />
            </label>

            <label className="space-y-1">
              <span className="text-[11px] font-medium text-slate-400">Full TP (TP 3)</span>
              <input
                type="text"
                inputMode="decimal"
                value={fullTp}
                onChange={(e) => {
                  setFullTp(e.target.value);
                  setManualDir(false);
                }}
                placeholder="0.00"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono text-xs text-slate-100 tabular-nums focus:border-emerald-500 focus:outline-none"
              />
            </label>

            <label className="space-y-1">
              <span className="text-[11px] font-medium text-slate-400">SL Price</span>
              <input
                type="text"
                inputMode="decimal"
                value={slPrice}
                onChange={(e) => setSlPrice(e.target.value)}
                placeholder="0.00"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono text-xs text-slate-100 tabular-nums focus:border-emerald-500 focus:outline-none"
              />
            </label>

            <div className="space-y-1 sm:col-span-2">
              <span className="text-[11px] font-medium text-slate-400">
                Second Entry / Entry 15m (Opsional)
              </span>
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  inputMode="decimal"
                  value={secondEntry}
                  onChange={(e) => setSecondEntry(e.target.value)}
                  placeholder="Kosongkan jika 1 entry"
                  className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono text-xs text-slate-100 tabular-nums focus:border-emerald-500 focus:outline-none"
                />
                <label className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-[11px] text-slate-300">
                  <input
                    type="checkbox"
                    checked={secondEntryFilled}
                    onChange={(e) => setSecondEntryFilled(e.target.checked)}
                    className="h-3.5 w-3.5 accent-emerald-500"
                  />
                  Filled (Avg)
                </label>
              </div>
            </div>

            <label className="space-y-1 sm:col-span-2">
              <span className="text-[11px] font-medium text-slate-400">Reference</span>
              <input
                type="text"
                list="journal-modal-reference-list"
                value={reference}
                onChange={(e) => setReference(e.target.value)}
                placeholder="Mis. OB Radar, Analisa Mandiri, Kanal X..."
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
              />
              <datalist id="journal-modal-reference-list">
                {referenceSuggestions.map((ref) => (
                  <option key={ref} value={ref} />
                ))}
              </datalist>
            </label>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="space-y-1">
              <span className="text-[11px] font-medium text-slate-400">Entry Reason</span>
              <textarea
                rows={3}
                value={entryReason}
                onChange={(e) => setEntryReason(e.target.value)}
                placeholder="Alasan masuk setup..."
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
              />
            </label>

            <label className="space-y-1">
              <span className="text-[11px] font-medium text-slate-400">
                Trade Notes / Evaluasi Post-Trade
              </span>
              <textarea
                rows={3}
                value={tradeNotes}
                onChange={(e) => setTradeNotes(e.target.value)}
                placeholder="Catatan eksekusi, emosi, pelajaran..."
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
              />
            </label>
          </div>

          {/* Close Trade Panel */}
          <div className="space-y-3 rounded-xl border border-violet-500/30 bg-violet-500/5 p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-xs font-semibold text-violet-200">
                  Close Trade &amp; Realized Result
                </h3>
                <p className="text-[11px] text-slate-400">
                  Isi Exit Price untuk hitung Result R otomatis, atau override manual (mis. partial TP / BE).
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => void handlePersist("closed")}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/50 bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  Tutup Trade (Closed)
                </button>
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => void handlePersist("cancelled")}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-300 hover:border-amber-500/40 hover:text-amber-200 disabled:opacity-50"
                >
                  <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                  Cancel
                </button>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <label className="space-y-1">
                <span className="text-[11px] font-medium text-slate-400">Exit Price</span>
                <input
                  type="text"
                  inputMode="decimal"
                  value={exitPrice}
                  onChange={(e) => {
                    setExitPrice(e.target.value);
                    setResultRManual(false);
                  }}
                  placeholder="Harga keluar"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono text-xs text-slate-100 tabular-nums focus:border-violet-400 focus:outline-none"
                />
              </label>

              <label className="space-y-1">
                <span className="flex items-center justify-between text-[11px] font-medium text-slate-400">
                  <span>Result R (Override Manual)</span>
                  {resultRManual && (
                    <button
                      type="button"
                      onClick={() => setResultRManual(false)}
                      className="text-[10px] text-emerald-400 hover:underline"
                    >
                      Auto
                    </button>
                  )}
                </span>
                <input
                  type="text"
                  inputMode="decimal"
                  value={resultR}
                  onChange={(e) => {
                    setResultR(e.target.value);
                    setResultRManual(true);
                  }}
                  placeholder="mis. 3.0, -1, 0"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono text-xs text-slate-100 tabular-nums focus:border-violet-400 focus:outline-none"
                />
              </label>

              <label className="space-y-1">
                <span className="text-[11px] font-medium text-slate-400">
                  PnL Nominal (Opsional)
                </span>
                <input
                  type="text"
                  inputMode="decimal"
                  value={pnlAmount}
                  onChange={(e) => setPnlAmount(e.target.value)}
                  placeholder="mis. 150 atau -50"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono text-xs text-slate-100 tabular-nums focus:border-violet-400 focus:outline-none"
                />
              </label>
            </div>
          </div>

          {/* Screenshots Gallery + Add More (After) */}
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-semibold text-slate-200">
                Screenshots ({existingShots.length + pendingShots.length})
              </h3>
              <span className="text-[11px] text-slate-400">
                Bisa langsung Ctrl+V / Cmd+V untuk tambah screenshot After
              </span>
            </div>

            {existingShots.length > 0 && (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {existingShots.map((shot) => {
                  const url = signedUrls[shot.path];
                  return (
                    <div
                      key={shot.path}
                      className="overflow-hidden rounded-xl border border-slate-800 bg-slate-950"
                    >
                      <div className="relative aspect-video w-full bg-slate-900">
                        {url ? (
                          // eslint-disable-next-line @next/next/no-img-element
                          <img
                            src={url}
                            alt={shot.label || "Screenshot"}
                            onClick={() => setLightboxUrl(url)}
                            className="h-full w-full cursor-zoom-in object-cover transition-transform hover:scale-[1.02]"
                          />
                        ) : (
                          <div className="flex h-full items-center justify-center text-[11px] text-slate-500">
                            Memuat gambar...
                          </div>
                        )}
                        <span className="absolute left-2 top-2 rounded bg-black/70 px-1.5 py-0.5 text-[10px] font-medium text-slate-200">
                          {shot.label || "Chart"}
                        </span>
                      </div>
                      <div className="flex items-center justify-between px-2.5 py-1.5">
                        <div className="flex items-center gap-1.5">
                          {url && (
                            <>
                              <button
                                type="button"
                                onClick={() => setLightboxUrl(url)}
                                className="inline-flex items-center gap-1 text-[11px] text-slate-300 hover:text-white"
                              >
                                <ZoomIn className="h-3 w-3" /> Zoom
                              </button>
                              <a
                                href={url}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-slate-200"
                              >
                                <ExternalLink className="h-3 w-3" /> Tab
                              </a>
                            </>
                          )}
                        </div>
                        <button
                          type="button"
                          onClick={() => handleRemoveExistingShot(shot.path)}
                          className="rounded p-1 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300"
                          title="Hapus screenshot"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            <ScreenshotUploader
              items={pendingShots}
              onChange={setPendingShots}
              defaultLabel="After"
              listenPaste={Boolean(entry)}
              compact
            />
          </div>
        </div>

        {/* Footer Actions */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 bg-[#0b101b] px-4 py-3">
          <div>
            {!confirmDelete ? (
              <button
                type="button"
                onClick={() => setConfirmDelete(true)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-500/20"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Hapus Jurnal
              </button>
            ) : (
              <div className="flex items-center gap-2">
                <span className="text-xs text-rose-300">Yakin hapus permanen?</span>
                <button
                  type="button"
                  disabled={deleting}
                  onClick={() => void handleDeleteEntry()}
                  className="rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-500 disabled:opacity-50"
                >
                  {deleting ? "Menghapus..." : "Ya, Hapus"}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmDelete(false)}
                  className="rounded-lg border border-slate-700 px-2.5 py-1.5 text-xs text-slate-300"
                >
                  Batal
                </button>
              </div>
            )}
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-700 bg-slate-900 px-3.5 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800"
            >
              Tutup
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={() => void handlePersist()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              {saving ? "Menyimpan..." : "Simpan Perubahan"}
            </button>
          </div>
        </div>
      </div>

      {/* Lightbox */}
      {lightboxUrl && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-black/90 p-4"
          onClick={(e) => {
            e.stopPropagation();
            setLightboxUrl(null);
          }}
        >
          <button
            type="button"
            onClick={() => setLightboxUrl(null)}
            className="absolute right-4 top-4 rounded-full bg-slate-900/90 p-2 text-slate-200 hover:bg-slate-800"
            aria-label="Tutup lightbox"
          >
            <X className="h-5 w-5" />
          </button>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={lightboxUrl}
            alt="Full chart screenshot"
            className="max-h-[90dvh] max-w-[95vw] rounded-lg border border-slate-700 object-contain"
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
    </div>
  );
}
