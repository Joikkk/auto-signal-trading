"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  BookOpen,
  Calendar,
  CheckCircle2,
  FolderKanban,
  GripVertical,
  Image as ImageIcon,
  LayoutGrid,
  List,
  LogIn,
  Plus,
  RefreshCw,
  Search,
  Send,
  X,
} from "lucide-react";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import {
  ACTIVE_KANBAN_STATUSES,
  ALL_JOURNAL_STATUSES,
  JOURNAL_STATUS_META,
  computeJournalMetrics,
  computeMonthlySummary,
  detectDirection,
  formatCallTemplate,
  formatJournalPrice,
  formatResultR,
  normalizePair,
  parseOptionalNum,
  todayLocalIso,
  type JournalDirection,
  type JournalEntryRow,
  type JournalMarket,
  type JournalScreenshot,
  type JournalStatus,
} from "@/lib/journal";
import { CopyCallButton } from "./CopyCallButton";
import { JournalDetailModal } from "./JournalDetailModal";
import { ScreenshotUploader, type PendingScreenshot } from "./ScreenshotUploader";

type JournalTab = "running" | "history" | "input" | "list" | "monthly";

const SCREENSHOT_BUCKET = "journal-screenshots";

const TAB_ITEMS: Array<{
  id: JournalTab;
  label: string;
  icon: typeof FolderKanban;
}> = [
  { id: "running", label: "Running Trade", icon: FolderKanban },
  { id: "history", label: "Call History", icon: LayoutGrid },
  { id: "input", label: "Input Call", icon: Plus },
  { id: "list", label: "List Data", icon: List },
  { id: "monthly", label: "Monthly", icon: BarChart3 },
];

function extFromFile(file: File): string {
  const fromName = file.name.split(".").pop()?.toLowerCase();
  if (fromName && /^[a-z0-9]{2,5}$/.test(fromName)) return fromName;
  if (file.type === "image/jpeg") return "jpg";
  if (file.type === "image/webp") return "webp";
  return "png";
}

function resultRColorCls(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(Number(val))) {
    return "text-slate-500";
  }
  const n = Number(val);
  if (n > 0) return "text-emerald-400";
  if (n < 0) return "text-rose-400";
  return "text-slate-300";
}

export function JournalWorkspace() {
  const [activeTab, setActiveTab] = useState<JournalTab>("running");
  const [userId, setUserId] = useState<string | null>(null);
  const [authChecked, setAuthChecked] = useState(false);

  const [entries, setEntries] = useState<JournalEntryRow[]>([]);
  const [signedUrls, setSignedUrls] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [migrationMissing, setMigrationMissing] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [toastMsg, setToastMsg] = useState<string | null>(null);

  const [selectedEntry, setSelectedEntry] = useState<JournalEntryRow | null>(null);

  // Drag & Drop state (Kanban)
  const [dragEntryId, setDragEntryId] = useState<string | null>(null);
  const [dragOverCol, setDragOverCol] = useState<JournalStatus | null>(null);

  // Filters for Call History & List Data
  const [historySearch, setHistorySearch] = useState("");
  const [historyStatus, setHistoryStatus] = useState<string>("all");
  const [historyDir, setHistoryDir] = useState<string>("all");
  const [historyMarket, setHistoryMarket] = useState<string>("all");

  const [listSearch, setListSearch] = useState("");
  const [listStatus, setListStatus] = useState<string>("all");
  const [listDir, setListDir] = useState<string>("all");
  const [listMarket, setListMarket] = useState<string>("all");
  const [listMonth, setListMonth] = useState<string>("all");

  // Input Call form state (PRD order)
  const [fPair, setFPair] = useState("");
  const [fMarket, setFMarket] = useState<string>("");
  const [fDirection, setFDirection] = useState<JournalDirection>("LONG");
  const [fDirManual, setFDirManual] = useState(false);
  const [fStatus, setFStatus] = useState<JournalStatus>("limit");
  const [fTradeDate, setFTradeDate] = useState(todayLocalIso());
  const [fSecondEntry, setFSecondEntry] = useState("");
  const [fSecondFilled, setFSecondFilled] = useState(false);
  const [fEntryPrice, setFEntryPrice] = useState("");
  const [fFullTp, setFFullTp] = useState("");
  const [fSlPrice, setFSlPrice] = useState("");
  const [fEntryReason, setFEntryReason] = useState("");
  const [fReference, setFReference] = useState("");
  const [fTradeNotes, setFTradeNotes] = useState("");
  const [fScreenshots, setFScreenshots] = useState<PendingScreenshot[]>([]);
  const [submitting, setSubmitting] = useState(false);

  const showToast = useCallback((msg: string) => {
    setToastMsg(msg);
    window.setTimeout(() => {
      setToastMsg((cur) => (cur === msg ? null : cur));
    }, 2600);
  }, []);

  // Resolve signed URLs for all screenshot paths in batch
  const resolveSignedUrls = useCallback(async (rows: JournalEntryRow[]) => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    const allPaths = Array.from(
      new Set(
        rows.flatMap((r) =>
          Array.isArray(r.screenshots) ? r.screenshots.map((s) => s.path).filter(Boolean) : []
        )
      )
    );
    if (allPaths.length === 0) return;

    const { data, error } = await supabase.storage
      .from(SCREENSHOT_BUCKET)
      .createSignedUrls(allPaths, 3600);

    if (error || !data) return;
    const nextMap: Record<string, string> = {};
    for (const item of data) {
      if (item.path && item.signedUrl) {
        nextMap[item.path] = item.signedUrl;
      }
    }
    setSignedUrls((prev) => ({ ...prev, ...nextMap }));
  }, []);

  const loadEntries = useCallback(async () => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) {
      setLoading(false);
      setAuthChecked(true);
      return;
    }

    setLoading(true);
    setErrorBanner(null);

    const { data: userData } = await supabase.auth.getUser();
    const uid = userData.user?.id ?? null;
    setUserId(uid);
    setAuthChecked(true);

    if (!uid) {
      setEntries([]);
      setLoading(false);
      return;
    }

    const { data, error } = await supabase
      .from("journal_entries")
      .select("*")
      .order("trade_date", { ascending: false })
      .order("created_at", { ascending: false });

    if (error) {
      const msg = error.message || "";
      if (
        error.code === "42P01" ||
        error.code === "PGRST205" ||
        msg.toLowerCase().includes("journal_entries")
      ) {
        setMigrationMissing(true);
      } else {
        setErrorBanner(msg || "Gagal memuat data jurnal.");
      }
      setEntries([]);
      setLoading(false);
      return;
    }

    setMigrationMissing(false);
    const normalized: JournalEntryRow[] = ((data ?? []) as JournalEntryRow[]).map((row) => ({
      ...row,
      entry_price: row.entry_price != null ? Number(row.entry_price) : null,
      second_entry: row.second_entry != null ? Number(row.second_entry) : null,
      full_tp: row.full_tp != null ? Number(row.full_tp) : null,
      sl_price: row.sl_price != null ? Number(row.sl_price) : null,
      exit_price: row.exit_price != null ? Number(row.exit_price) : null,
      result_r: row.result_r != null ? Number(row.result_r) : null,
      pnl_amount: row.pnl_amount != null ? Number(row.pnl_amount) : null,
      screenshots: Array.isArray(row.screenshots) ? row.screenshots : [],
    }));
    setEntries(normalized);
    setLoading(false);
    void resolveSignedUrls(normalized);
  }, [resolveSignedUrls]);

  useEffect(() => {
    void loadEntries();
  }, [loadEntries]);

  // Auto-detect direction on Input Call form
  const fParsedEntry = parseOptionalNum(fEntryPrice);
  const fParsedSecond = parseOptionalNum(fSecondEntry);
  const fParsedTp = parseOptionalNum(fFullTp);
  const fParsedSl = parseOptionalNum(fSlPrice);

  useEffect(() => {
    if (!fDirManual && fParsedEntry != null && fParsedTp != null) {
      setFDirection(detectDirection(fParsedEntry, fParsedTp, fDirection));
    }
  }, [fDirManual, fParsedEntry, fParsedTp, fDirection]);

  const fMetrics = useMemo(
    () =>
      computeJournalMetrics({
        direction: fDirection,
        entry_price: fParsedEntry,
        second_entry: fParsedSecond,
        second_entry_filled: fSecondFilled,
        sl_price: fParsedSl,
        full_tp: fParsedTp,
      }),
    [fDirection, fParsedEntry, fParsedSecond, fSecondFilled, fParsedSl, fParsedTp]
  );

  const fTemplatePreview = useMemo(
    () =>
      formatCallTemplate(
        {
          pair: fPair || "PAIR",
          direction: fDirection,
          entry_price: fParsedEntry,
          second_entry: fParsedSecond,
          second_entry_filled: fSecondFilled,
          sl_price: fParsedSl,
          full_tp: fParsedTp,
        },
        {
          entry_price: fEntryPrice,
          second_entry: fSecondEntry,
          sl_price: fSlPrice,
          full_tp: fFullTp,
        }
      ),
    [
      fPair,
      fDirection,
      fParsedEntry,
      fParsedSecond,
      fSecondFilled,
      fParsedSl,
      fParsedTp,
      fEntryPrice,
      fSecondEntry,
      fSlPrice,
      fFullTp,
    ]
  );

  const uploadPendingScreenshots = useCallback(
    async (
      uid: string,
      entryId: string,
      pending: PendingScreenshot[]
    ): Promise<JournalScreenshot[]> => {
      if (pending.length === 0) return [];
      const supabase = getSupabaseBrowserClient();
      if (!supabase) return [];

      const uploaded: JournalScreenshot[] = [];
      for (let i = 0; i < pending.length; i += 1) {
        const item = pending[i];
        const ext = extFromFile(item.file);
        const path = `${uid}/${entryId}/${Date.now()}-${i}.${ext}`;
        const { error } = await supabase.storage
          .from(SCREENSHOT_BUCKET)
          .upload(path, item.file, {
            cacheControl: "3600",
            upsert: false,
            contentType: item.file.type || "image/png",
          });
        if (error) {
          throw new Error(`Gagal upload screenshot (${item.label}): ${error.message}`);
        }
        uploaded.push({
          path,
          label: item.label || "Before",
          uploaded_at: new Date().toISOString(),
        });
      }
      return uploaded;
    },
    []
  );

  const resetInputForm = useCallback((nextStatus: JournalStatus = "limit") => {
    setFPair("");
    setFMarket("");
    setFDirection("LONG");
    setFDirManual(false);
    setFStatus(nextStatus);
    setFTradeDate(todayLocalIso());
    setFSecondEntry("");
    setFSecondFilled(false);
    setFEntryPrice("");
    setFFullTp("");
    setFSlPrice("");
    setFEntryReason("");
    setFReference("");
    setFTradeNotes("");
    setFScreenshots((prev) => {
      prev.forEach((p) => URL.revokeObjectURL(p.previewUrl));
      return [];
    });
  }, []);

  const handleCreateEntry = async (e: React.FormEvent) => {
    e.preventDefault();
    const supabase = getSupabaseBrowserClient();
    if (!supabase || !userId) return;

    const cleanPair = normalizePair(fPair);
    if (!cleanPair) {
      setErrorBanner("Pair wajib diisi (contoh: BTCUSDT, XAUUSD, BBCA).");
      return;
    }

    setSubmitting(true);
    setErrorBanner(null);

    try {
      const insertPayload = {
        user_id: userId,
        pair: cleanPair,
        market: (fMarket || null) as JournalMarket | null,
        direction: fDirection,
        status: fStatus,
        trade_date: fTradeDate || todayLocalIso(),
        entry_price: fParsedEntry,
        second_entry: fParsedSecond,
        second_entry_filled: fSecondFilled,
        full_tp: fParsedTp,
        sl_price: fParsedSl,
        entry_reason: fEntryReason.trim() || null,
        reference: fReference.trim() || null,
        trade_notes: fTradeNotes.trim() || null,
        screenshots: [] as JournalScreenshot[],
        closed_at: fStatus === "closed" ? new Date().toISOString() : null,
      };

      const { data: inserted, error: insErr } = await supabase
        .from("journal_entries")
        .insert(insertPayload)
        .select("*")
        .single();

      if (insErr || !inserted) {
        throw new Error(insErr?.message || "Gagal menyimpan call.");
      }

      if (fScreenshots.length > 0) {
        const uploaded = await uploadPendingScreenshots(userId, inserted.id, fScreenshots);
        const { error: updErr } = await supabase
          .from("journal_entries")
          .update({ screenshots: uploaded })
          .eq("id", inserted.id);
        if (updErr) {
          throw new Error(`Call tersimpan, tapi gagal tautkan screenshot: ${updErr.message}`);
        }
      }

      resetInputForm("limit");
      await loadEntries();
      showToast(`Call ${cleanPair} berhasil disimpan!`);
      setActiveTab(ACTIVE_KANBAN_STATUSES.includes(fStatus) ? "running" : "history");
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Gagal menyimpan call.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleStatusMove = async (entryId: string, nextStatus: JournalStatus) => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;

    // Optimistic update
    setEntries((prev) =>
      prev.map((row) =>
        row.id === entryId
          ? {
              ...row,
              status: nextStatus,
              closed_at: nextStatus === "closed" ? new Date().toISOString() : row.closed_at,
            }
          : row
      )
    );

    const { error } = await supabase
      .from("journal_entries")
      .update({
        status: nextStatus,
        ...(nextStatus === "closed" ? { closed_at: new Date().toISOString() } : {}),
      })
      .eq("id", entryId);

    if (error) {
      setErrorBanner(`Gagal ubah status: ${error.message}`);
      void loadEntries();
      return;
    }

    showToast(`Status diubah ke ${JOURNAL_STATUS_META[nextStatus].label}`);
  };

  const handleSaveDetail = async (
    id: string,
    patch: Partial<JournalEntryRow>,
    newScreenshots: PendingScreenshot[],
    removedScreenshotPaths: string[]
  ) => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase || !userId) return;

    let finalShots = Array.isArray(patch.screenshots) ? [...patch.screenshots] : [];

    if (newScreenshots.length > 0) {
      const uploaded = await uploadPendingScreenshots(userId, id, newScreenshots);
      finalShots = [...finalShots, ...uploaded];
    }

    if (removedScreenshotPaths.length > 0) {
      await supabase.storage.from(SCREENSHOT_BUCKET).remove(removedScreenshotPaths);
    }

    const { error } = await supabase
      .from("journal_entries")
      .update({
        ...patch,
        screenshots: finalShots,
      })
      .eq("id", id);

    if (error) {
      throw new Error(error.message);
    }

    await loadEntries();
    showToast("Perubahan jurnal disimpan.");
  };

  const handleDeleteEntry = async (entry: JournalEntryRow) => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;

    const paths = (entry.screenshots ?? []).map((s) => s.path).filter(Boolean);
    if (paths.length > 0) {
      await supabase.storage.from(SCREENSHOT_BUCKET).remove(paths);
    }

    const { error } = await supabase.from("journal_entries").delete().eq("id", entry.id);
    if (error) {
      throw new Error(error.message);
    }

    await loadEntries();
    showToast(`Jurnal ${entry.pair} dihapus.`);
  };

  const openInputWithStatus = (st: JournalStatus) => {
    setFStatus(st);
    setActiveTab("input");
  };

  // Derived data
  const referenceSuggestions = useMemo(() => {
    const set = new Set<string>();
    for (const e of entries) {
      if (e.reference?.trim()) set.add(e.reference.trim());
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [entries]);

  const activeCount = useMemo(
    () => entries.filter((e) => ACTIVE_KANBAN_STATUSES.includes(e.status)).length,
    [entries]
  );
  const closedCount = useMemo(
    () => entries.filter((e) => e.status === "closed").length,
    [entries]
  );

  const kanbanColumns = useMemo(() => {
    const map: Record<JournalStatus, JournalEntryRow[]> = {
      watchlist: [],
      limit: [],
      running: [],
      risk_free: [],
      closed: [],
      cancelled: [],
    };
    for (const e of entries) {
      if (map[e.status]) map[e.status].push(e);
    }
    return map;
  }, [entries]);

  const filteredHistory = useMemo(() => {
    const q = historySearch.trim().toLowerCase();
    return entries.filter((e) => {
      if (q && !e.pair.toLowerCase().includes(q) && !(e.reference ?? "").toLowerCase().includes(q)) {
        return false;
      }
      if (historyStatus !== "all" && e.status !== historyStatus) return false;
      if (historyDir !== "all" && e.direction !== historyDir) return false;
      if (historyMarket !== "all") {
        if (historyMarket === "none" && e.market != null) return false;
        if (historyMarket !== "none" && e.market !== historyMarket) return false;
      }
      return true;
    });
  }, [entries, historySearch, historyStatus, historyDir, historyMarket]);

  const availableMonths = useMemo(() => {
    const s = new Set<string>();
    for (const e of entries) {
      const m = (e.trade_date || "").slice(0, 7);
      if (m) s.add(m);
    }
    return Array.from(s).sort((a, b) => b.localeCompare(a));
  }, [entries]);

  const filteredList = useMemo(() => {
    const q = listSearch.trim().toLowerCase();
    return entries.filter((e) => {
      if (q && !e.pair.toLowerCase().includes(q) && !(e.reference ?? "").toLowerCase().includes(q)) {
        return false;
      }
      if (listStatus !== "all" && e.status !== listStatus) return false;
      if (listDir !== "all" && e.direction !== listDir) return false;
      if (listMarket !== "all") {
        if (listMarket === "none" && e.market != null) return false;
        if (listMarket !== "none" && e.market !== listMarket) return false;
      }
      if (listMonth !== "all" && !(e.trade_date || "").startsWith(listMonth)) return false;
      return true;
    });
  }, [entries, listSearch, listStatus, listDir, listMarket, listMonth]);

  const monthlyReport = useMemo(() => computeMonthlySummary(entries), [entries]);

  return (
    <div className="space-y-4 md:space-y-5">
      {/* Header Bar */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <BookOpen className="h-5 w-5 text-emerald-400" aria-hidden="true" />
            <h1 className="text-base font-semibold text-slate-100 md:text-lg">
              Trade Journal
            </h1>
            <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 font-mono text-[11px] text-slate-300 tabular-nums">
              {activeCount} aktif · {closedCount} closed
            </span>
          </div>
          <p className="mt-0.5 text-xs text-slate-400">
            Catat setup, kelola posisi Kanban, salin template call 1-klik, dan pantau performa bulanan.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void loadEntries()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900/80 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800 hover:text-white"
            title="Muat ulang data jurnal"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            <span className="hidden sm:inline">Refresh</span>
          </button>
          <button
            type="button"
            onClick={() => openInputWithStatus("limit")}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
          >
            <Plus className="h-3.5 w-3.5" />
            Input Call
          </button>
        </div>
      </div>

      {/* Toast */}
      {toastMsg && (
        <div className="flex items-center justify-between rounded-xl border border-emerald-500/40 bg-emerald-500/15 px-3.5 py-2 text-xs text-emerald-200">
          <span className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
            {toastMsg}
          </span>
          <button type="button" onClick={() => setToastMsg(null)} className="text-emerald-300 hover:text-white">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Error Banner */}
      {errorBanner && (
        <div className="flex items-center justify-between rounded-xl border border-rose-500/40 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-200">
          <span className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
            {errorBanner}
          </span>
          <button type="button" onClick={() => setErrorBanner(null)} className="text-rose-300 hover:text-white">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Migration Missing Banner */}
      {migrationMissing && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-xs text-amber-200">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <div className="space-y-1">
              <p className="font-semibold text-amber-100">
                Tabel <code>public.journal_entries</code> belum ada di Supabase
              </p>
              <p className="text-amber-200/85">
                Jalankan file migrasi{" "}
                <code className="rounded bg-slate-950 px-1.5 py-0.5 font-mono text-[11px] text-amber-300">
                  supabase/migrations/20270102000001_trade_journal.sql
                </code>{" "}
                di Supabase SQL Editor terlebih dahulu, lalu klik <strong>Refresh</strong>.
              </p>
            </div>
          </div>
        </div>
      )}

      {/* Auth Gate */}
      {authChecked && !userId ? (
        <div className="rounded-2xl border border-slate-800 bg-[#121826] p-8 text-center">
          <LogIn className="mx-auto h-7 w-7 text-emerald-400" />
          <h2 className="mt-2 text-sm font-semibold text-slate-100">
            Login diperlukan untuk mengakses Trade Journal
          </h2>
          <p className="mt-1 text-xs text-slate-400">
            Data jurnal &amp; screenshot disimpan privat per akun (RLS Supabase).
          </p>
          <Link
            href="/login"
            className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
          >
            <LogIn className="h-3.5 w-3.5" />
            Masuk Sekarang
          </Link>
        </div>
      ) : (
        <>
          {/* 5-Tab Bar */}
          <div className="flex items-center gap-1 overflow-x-auto rounded-xl border border-slate-800 bg-[#0d1320] p-1">
            {TAB_ITEMS.map((tab) => {
              const Icon = tab.icon;
              const isActive = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-2 text-xs font-medium transition-colors ${
                    isActive
                      ? "bg-slate-800 text-white shadow-xs ring-1 ring-emerald-500/30"
                      : "text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                  }`}
                >
                  <Icon
                    className={`h-3.5 w-3.5 ${isActive ? "text-emerald-400" : "text-slate-500"}`}
                    aria-hidden="true"
                  />
                  <span>{tab.label}</span>
                  {tab.id === "running" && activeCount > 0 && (
                    <span className="rounded-full bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300 tabular-nums">
                      {activeCount}
                    </span>
                  )}
                  {tab.id === "history" && entries.length > 0 && (
                    <span className="rounded-full bg-slate-700/70 px-1.5 py-0.5 font-mono text-[10px] text-slate-300 tabular-nums">
                      {entries.length}
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          {/* ================================================================= */}
          {/* TAB 1: RUNNING TRADE (4-Column Kanban)                            */}
          {/* ================================================================= */}
          {activeTab === "running" && (
            <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2 xl:grid-cols-4">
              {ACTIVE_KANBAN_STATUSES.map((colStatus) => {
                const meta = JOURNAL_STATUS_META[colStatus];
                const colRows = kanbanColumns[colStatus];
                const isDropTarget = dragOverCol === colStatus;

                return (
                  <section
                    key={colStatus}
                    onDragOver={(e) => {
                      e.preventDefault();
                      setDragOverCol(colStatus);
                    }}
                    onDragLeave={() => {
                      if (dragOverCol === colStatus) setDragOverCol(null);
                    }}
                    onDrop={(e) => {
                      e.preventDefault();
                      setDragOverCol(null);
                      const id = e.dataTransfer.getData("text/plain") || dragEntryId;
                      setDragEntryId(null);
                      if (id) {
                        const existing = entries.find((r) => r.id === id);
                        if (existing && existing.status !== colStatus) {
                          void handleStatusMove(id, colStatus);
                        }
                      }
                    }}
                    className={`flex min-h-[360px] flex-col rounded-xl border bg-[#101725] p-3 transition-colors ${
                      isDropTarget
                        ? "border-emerald-400/70 bg-emerald-500/5"
                        : "border-slate-800/90"
                    }`}
                  >
                    {/* Column Header */}
                    <div className="mb-3 flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className={`h-2 w-2 rounded-full ${meta.dotCls}`} />
                        <h2 className="text-xs font-semibold text-slate-100">{meta.label}</h2>
                        <span className="rounded-full bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300 tabular-nums">
                          {colRows.length}
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={() => openInputWithStatus(colStatus)}
                        className="inline-flex items-center gap-1 rounded-md border border-slate-800 bg-slate-900/90 px-2 py-1 text-[11px] text-slate-300 hover:border-emerald-500/40 hover:text-white"
                      >
                        <Plus className="h-3 w-3" />
                        New item
                      </button>
                    </div>

                    {/* Cards */}
                    <div className="flex-1 space-y-2.5">
                      {loading ? (
                        <div className="rounded-lg border border-slate-800/60 bg-slate-950/50 p-4 text-center text-[11px] text-slate-500">
                          Memuat...
                        </div>
                      ) : colRows.length === 0 ? (
                        <div className="flex h-28 flex-col items-center justify-center rounded-lg border border-dashed border-slate-800/80 text-center text-[11px] text-slate-500">
                          <span>Kosong</span>
                          <span className="mt-0.5 text-[10px] text-slate-600">
                            Drag kartu ke sini atau klik + New item
                          </span>
                        </div>
                      ) : (
                        colRows.map((row) => {
                          const m = computeJournalMetrics(row);
                          const refPx = [
                            row.entry_price,
                            row.second_entry,
                            row.sl_price,
                            row.full_tp,
                          ];
                          return (
                            <article
                              key={row.id}
                              draggable
                              onDragStart={(e) => {
                                setDragEntryId(row.id);
                                e.dataTransfer.setData("text/plain", row.id);
                                e.dataTransfer.effectAllowed = "move";
                              }}
                              onDragEnd={() => {
                                setDragEntryId(null);
                                setDragOverCol(null);
                              }}
                              onClick={() => setSelectedEntry(row)}
                              className="group cursor-pointer space-y-2.5 rounded-xl border border-slate-800 bg-[#151e30] p-3 transition-colors hover:border-slate-600"
                            >
                              {/* Top Row */}
                              <div className="flex items-start justify-between gap-2">
                                <div className="flex min-w-0 items-center gap-1.5">
                                  <GripVertical
                                    className="h-3.5 w-3.5 shrink-0 cursor-grab text-slate-600 group-hover:text-slate-400"
                                    aria-hidden="true"
                                  />
                                  <strong className="truncate font-mono text-xs font-bold text-slate-100">
                                    {row.pair}
                                  </strong>
                                  <span
                                    className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                      row.direction === "LONG"
                                        ? "bg-emerald-500/15 text-emerald-300"
                                        : "bg-rose-500/15 text-rose-300"
                                    }`}
                                  >
                                    {row.direction}
                                  </span>
                                </div>
                                <span className="shrink-0 font-mono text-[10px] text-slate-400 tabular-nums">
                                  {row.trade_date}
                                </span>
                              </div>

                              {/* Price Summary */}
                              <div className="grid grid-cols-2 gap-x-2 gap-y-1 rounded-lg bg-slate-950/60 px-2.5 py-2 font-mono text-[11px] tabular-nums">
                                <div>
                                  <span className="text-slate-500">Entry: </span>
                                  <span className="text-slate-200">
                                    {formatJournalPrice(m.effectiveEntry, refPx)}
                                  </span>
                                </div>
                                <div>
                                  <span className="text-rose-400/80">SL: </span>
                                  <span className="text-rose-300">
                                    {formatJournalPrice(row.sl_price, refPx)}
                                  </span>
                                </div>
                                <div>
                                  <span className="text-emerald-400/80">TP1: </span>
                                  <span className="text-emerald-300">
                                    {formatJournalPrice(m.tp1, refPx)}
                                  </span>
                                </div>
                                <div>
                                  <span className="text-emerald-400/80">TP3: </span>
                                  <span className="text-emerald-200">
                                    {formatJournalPrice(m.tp3, refPx)}
                                  </span>
                                </div>
                              </div>

                              {row.reference && (
                                <p className="truncate text-[11px] text-slate-400">
                                  Ref: <span className="text-slate-300">{row.reference}</span>
                                </p>
                              )}

                              {/* Action Footer */}
                              <div
                                className="flex flex-wrap items-center justify-between gap-1.5 border-t border-slate-800/80 pt-2"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <CopyCallButton
                                  pair={row.pair}
                                  direction={row.direction}
                                  entry_price={row.entry_price}
                                  second_entry={row.second_entry}
                                  second_entry_filled={row.second_entry_filled}
                                  sl_price={row.sl_price}
                                  full_tp={row.full_tp}
                                  label="Copy"
                                />

                                <div className="flex items-center gap-1">
                                  <select
                                    aria-label="Pindah status"
                                    value={row.status}
                                    onChange={(e) =>
                                      void handleStatusMove(row.id, e.target.value as JournalStatus)
                                    }
                                    className="rounded-md border border-slate-700 bg-slate-900 px-1.5 py-1 text-[10px] text-slate-200 focus:border-emerald-500 focus:outline-none"
                                  >
                                    {ALL_JOURNAL_STATUSES.map((st) => (
                                      <option key={st} value={st}>
                                        → {JOURNAL_STATUS_META[st].shortLabel}
                                      </option>
                                    ))}
                                  </select>
                                  <button
                                    type="button"
                                    onClick={() => setSelectedEntry(row)}
                                    className="rounded-md border border-violet-500/40 bg-violet-500/15 px-2 py-1 text-[10px] font-medium text-violet-200 hover:bg-violet-500/25"
                                  >
                                    Close
                                  </button>
                                </div>
                              </div>
                            </article>
                          );
                        })
                      )}
                    </div>
                  </section>
                );
              })}
            </div>
          )}

          {/* ================================================================= */}
          {/* TAB 2: CALL HISTORY (Responsive Gallery Grid)                     */}
          {/* ================================================================= */}
          {activeTab === "history" && (
            <div className="space-y-4">
              {/* Filter Bar */}
              <div className="flex flex-wrap items-center gap-2.5 rounded-xl border border-slate-800 bg-[#101725] p-3">
                <div className="relative min-w-[200px] flex-1">
                  <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-500" />
                  <input
                    type="text"
                    value={historySearch}
                    onChange={(e) => setHistorySearch(e.target.value)}
                    placeholder="Cari Pair atau Reference..."
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 py-1.5 pl-8 pr-3 text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                  />
                </div>

                <select
                  value={historyStatus}
                  onChange={(e) => setHistoryStatus(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-emerald-500 focus:outline-none"
                >
                  <option value="all">Semua Status</option>
                  {ALL_JOURNAL_STATUSES.map((st) => (
                    <option key={st} value={st}>
                      {JOURNAL_STATUS_META[st].label}
                    </option>
                  ))}
                </select>

                <select
                  value={historyDir}
                  onChange={(e) => setHistoryDir(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-emerald-500 focus:outline-none"
                >
                  <option value="all">Long &amp; Short</option>
                  <option value="LONG">Long</option>
                  <option value="SHORT">Short</option>
                </select>

                <select
                  value={historyMarket}
                  onChange={(e) => setHistoryMarket(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-emerald-500 focus:outline-none"
                >
                  <option value="all">Semua Market</option>
                  <option value="Crypto">Crypto</option>
                  <option value="IDX">IDX</option>
                  <option value="Lainnya">Lainnya</option>
                  <option value="none">Tanpa Market</option>
                </select>

                <span className="ml-auto font-mono text-[11px] text-slate-400 tabular-nums">
                  {filteredHistory.length} / {entries.length} call
                </span>
              </div>

              {filteredHistory.length === 0 ? (
                <div className="rounded-xl border border-slate-800 bg-[#101725] p-10 text-center text-xs text-slate-400">
                  Belum ada data jurnal yang cocok dengan filter ini.
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-5">
                  {filteredHistory.map((row) => {
                    const firstShot = row.screenshots?.[0];
                    const thumbUrl = firstShot ? signedUrls[firstShot.path] : undefined;
                    const meta = JOURNAL_STATUS_META[row.status];

                    return (
                      <article
                        key={row.id}
                        onClick={() => setSelectedEntry(row)}
                        className="group flex cursor-pointer flex-col overflow-hidden rounded-xl border border-slate-800 bg-[#121a2b] transition-colors hover:border-slate-600"
                      >
                        {/* 16:9 Thumbnail */}
                        <div className="relative aspect-video w-full overflow-hidden bg-slate-950">
                          {thumbUrl ? (
                            // eslint-disable-next-line @next/next/no-img-element
                            <img
                              src={thumbUrl}
                              alt={`${row.pair} chart`}
                              className="h-full w-full object-cover transition-transform duration-200 group-hover:scale-[1.03]"
                            />
                          ) : (
                            <div className="flex h-full flex-col items-center justify-center gap-1 bg-gradient-to-br from-slate-900 to-slate-950 text-slate-600">
                              <ImageIcon className="h-6 w-6" aria-hidden="true" />
                              <span className="text-[10px]">No Screenshot</span>
                            </div>
                          )}

                          {row.screenshots.length > 1 && (
                            <span className="absolute bottom-2 right-2 rounded bg-black/75 px-1.5 py-0.5 font-mono text-[10px] text-slate-200">
                              +{row.screenshots.length - 1} foto
                            </span>
                          )}

                          <span
                            className={`absolute left-2 top-2 rounded border px-1.5 py-0.5 text-[10px] font-semibold backdrop-blur-xs ${
                              row.direction === "LONG"
                                ? "border-emerald-500/40 bg-emerald-950/80 text-emerald-300"
                                : "border-rose-500/40 bg-rose-950/80 text-rose-300"
                            }`}
                          >
                            {row.direction}
                          </span>
                        </div>

                        {/* Card Info */}
                        <div className="flex flex-1 flex-col justify-between gap-2.5 p-3">
                          <div className="space-y-1.5">
                            <div className="flex items-center justify-between gap-1.5">
                              <strong className="truncate font-mono text-xs font-bold text-slate-100">
                                {row.pair}
                              </strong>
                              <span
                                className={`font-mono text-xs font-bold tabular-nums ${resultRColorCls(
                                  row.result_r
                                )}`}
                              >
                                {formatResultR(row.result_r)}
                              </span>
                            </div>

                            <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                              <span
                                className={`rounded-full border px-1.5 py-0.5 font-medium ${meta.badgeCls}`}
                              >
                                {meta.label}
                              </span>
                              {row.market && (
                                <span className="rounded bg-slate-800/90 px-1.5 py-0.5 text-slate-300">
                                  {row.market}
                                </span>
                              )}
                              <span className="ml-auto font-mono text-slate-400 tabular-nums">
                                {row.trade_date}
                              </span>
                            </div>
                          </div>

                          <div
                            className="flex items-center justify-between border-t border-slate-800/80 pt-2"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <span className="truncate text-[10px] text-slate-500">
                              {row.reference || "—"}
                            </span>
                            <CopyCallButton
                              pair={row.pair}
                              direction={row.direction}
                              entry_price={row.entry_price}
                              second_entry={row.second_entry}
                              second_entry_filled={row.second_entry_filled}
                              sl_price={row.sl_price}
                              full_tp={row.full_tp}
                              label="Copy"
                            />
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* ================================================================= */}
          {/* TAB 3: INPUT CALL (Fast Form + Live TP & Template Preview)        */}
          {/* ================================================================= */}
          {activeTab === "input" && (
            <form
              onSubmit={(e) => void handleCreateEntry(e)}
              className="grid gap-4 lg:grid-cols-12"
            >
              {/* Left Form Fields */}
              <div className="space-y-4 rounded-2xl border border-slate-800 bg-[#101725] p-4 lg:col-span-7">
                <div className="flex items-center justify-between border-b border-slate-800 pb-3">
                  <div>
                    <h2 className="text-sm font-semibold text-slate-100">Input Call Baru</h2>
                    <p className="text-[11px] text-slate-400">
                      Isi Entry, SL, dan Full TP — arah Long/Short &amp; TP 1–3 dihitung otomatis.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => resetInputForm("limit")}
                    className="rounded-lg border border-slate-800 px-2.5 py-1 text-[11px] text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                  >
                    Reset Form
                  </button>
                </div>

                {/* 1. Pair & Market */}
                <div className="grid gap-3 sm:grid-cols-3">
                  <label className="space-y-1 sm:col-span-2">
                    <span className="text-[11px] font-medium text-slate-300">
                      Pair / Ticker <span className="text-rose-400">*</span>
                    </span>
                    <input
                      type="text"
                      required
                      value={fPair}
                      onChange={(e) => setFPair(e.target.value)}
                      placeholder="Contoh: BTCUSDT, BEATUSDT, XAUUSD, BBCA"
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs uppercase text-slate-100 placeholder:normal-case placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                    />
                  </label>

                  <label className="space-y-1">
                    <span className="text-[11px] font-medium text-slate-400">
                      Market (Opsional)
                    </span>
                    <select
                      value={fMarket}
                      onChange={(e) => setFMarket(e.target.value)}
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
                    >
                      <option value="">— Kosong —</option>
                      <option value="Crypto">Crypto</option>
                      <option value="IDX">IDX</option>
                      <option value="Lainnya">Lainnya</option>
                    </select>
                  </label>
                </div>

                {/* 2. Direction + Status + Trade Date */}
                <div className="grid gap-3 sm:grid-cols-3">
                  <div className="space-y-1">
                    <span className="flex items-center justify-between text-[11px] font-medium text-slate-300">
                      <span>Direction</span>
                      <span className="text-[10px] text-slate-500">
                        {fDirManual ? "Manual" : "Auto"}
                      </span>
                    </span>
                    <div className="grid grid-cols-2 gap-1.5">
                      {(["LONG", "SHORT"] as const).map((d) => (
                        <button
                          key={d}
                          type="button"
                          onClick={() => {
                            setFDirection(d);
                            setFDirManual(true);
                          }}
                          className={`rounded-lg border py-2 text-xs font-semibold transition-colors ${
                            fDirection === d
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
                    <span className="text-[11px] font-medium text-slate-300">Status</span>
                    <select
                      value={fStatus}
                      onChange={(e) => setFStatus(e.target.value as JournalStatus)}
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
                    <span className="text-[11px] font-medium text-slate-300">Trade Date</span>
                    <input
                      type="date"
                      value={fTradeDate}
                      onChange={(e) => setFTradeDate(e.target.value)}
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
                    />
                  </label>
                </div>

                {/* 3. Second Entry (PRD Order) */}
                <div className="space-y-1">
                  <span className="text-[11px] font-medium text-slate-400">
                    Second Entry / Entry 15m (Opsional)
                  </span>
                  <div className="flex items-center gap-2">
                    <input
                      type="text"
                      inputMode="decimal"
                      value={fSecondEntry}
                      onChange={(e) => setFSecondEntry(e.target.value)}
                      placeholder="Kosongkan jika hanya 1 entry"
                      className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 tabular-nums placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                    />
                    <label className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-[11px] text-slate-300">
                      <input
                        type="checkbox"
                        checked={fSecondFilled}
                        onChange={(e) => setFSecondFilled(e.target.checked)}
                        className="h-3.5 w-3.5 accent-emerald-500"
                      />
                      Filled (Avg Entry)
                    </label>
                  </div>
                </div>

                {/* 4, 5, 6. Entry Price, Full TP, SL Price */}
                <div className="grid gap-3 sm:grid-cols-3">
                  <label className="space-y-1">
                    <span className="text-[11px] font-medium text-slate-300">
                      Entry Price (Limit)
                    </span>
                    <input
                      type="text"
                      inputMode="decimal"
                      value={fEntryPrice}
                      onChange={(e) => {
                        setFEntryPrice(e.target.value);
                        setFDirManual(false);
                      }}
                      placeholder="Contoh: 0.4498"
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 tabular-nums placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                    />
                  </label>

                  <label className="space-y-1">
                    <span className="text-[11px] font-medium text-emerald-300">
                      Full TP (TP 3)
                    </span>
                    <input
                      type="text"
                      inputMode="decimal"
                      value={fFullTp}
                      onChange={(e) => {
                        setFFullTp(e.target.value);
                        setFDirManual(false);
                      }}
                      placeholder="Contoh: 0.3574"
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 tabular-nums placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                    />
                  </label>

                  <label className="space-y-1">
                    <span className="text-[11px] font-medium text-rose-300">SL Price</span>
                    <input
                      type="text"
                      inputMode="decimal"
                      value={fSlPrice}
                      onChange={(e) => setFSlPrice(e.target.value)}
                      placeholder="Contoh: 0.4648"
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 tabular-nums placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                    />
                  </label>
                </div>

                {/* 7. Entry Reason */}
                <label className="block space-y-1">
                  <span className="text-[11px] font-medium text-slate-300">Entry Reason</span>
                  <textarea
                    rows={2}
                    value={fEntryReason}
                    onChange={(e) => setFEntryReason(e.target.value)}
                    placeholder="Contoh: HTF 4H Bearish OB + LTF 15M CHoCH konfirmasi..."
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                  />
                </label>

                {/* 8. Reference (Autocomplete) */}
                <label className="block space-y-1">
                  <span className="text-[11px] font-medium text-slate-300">Reference</span>
                  <input
                    type="text"
                    list="journal-reference-datalist"
                    value={fReference}
                    onChange={(e) => setFReference(e.target.value)}
                    placeholder="Mis. OB Radar, Analisa Mandiri, Kanal X..."
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                  />
                  <datalist id="journal-reference-datalist">
                    {referenceSuggestions.map((ref) => (
                      <option key={ref} value={ref} />
                    ))}
                  </datalist>
                </label>

                {/* 9. Trade Notes */}
                <label className="block space-y-1">
                  <span className="text-[11px] font-medium text-slate-300">Trade Notes</span>
                  <textarea
                    rows={2}
                    value={fTradeNotes}
                    onChange={(e) => setFTradeNotes(e.target.value)}
                    placeholder="Catatan tambahan / plan manajemen risiko..."
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                  />
                </label>

                {/* 10. Multi-Screenshot Uploader (Ctrl+V active) */}
                <div className="space-y-1.5">
                  <span className="text-[11px] font-medium text-slate-300">
                    Screenshots Chart (Before / Setup)
                  </span>
                  <ScreenshotUploader
                    items={fScreenshots}
                    onChange={setFScreenshots}
                    defaultLabel="Before"
                    listenPaste={activeTab === "input" && !selectedEntry}
                  />
                </div>

                {/* Submit Button */}
                <div className="flex items-center justify-end gap-2 border-t border-slate-800 pt-3">
                  <button
                    type="submit"
                    disabled={submitting}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-5 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                  >
                    <Send className="h-3.5 w-3.5" />
                    {submitting ? "Menyimpan..." : "Simpan Call ke Jurnal"}
                  </button>
                </div>
              </div>

              {/* Right Live Preview: Auto TP1-3 + Copy Call Template */}
              <div className="space-y-4 lg:col-span-5">
                <div className="rounded-2xl border border-slate-800 bg-[#101725] p-4">
                  <h3 className="text-xs font-semibold text-slate-100">
                    Kalkulasi Otomatis (1R &amp; TP 1–3)
                  </h3>
                  <p className="mt-0.5 text-[11px] text-slate-400">
                    Menggunakan Entry Efektif{" "}
                    <span className="font-mono text-slate-200">
                      {formatJournalPrice(fMetrics.effectiveEntry, [
                        fEntryPrice,
                        fSecondEntry,
                        fSlPrice,
                        fFullTp,
                      ])}
                    </span>
                    {fSecondFilled && fParsedSecond != null ? " (Avg 2 Entry)" : ""}
                  </p>

                  {!fMetrics.isValidSl && fParsedEntry != null && fParsedSl != null && (
                    <div className="mt-2.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-2 text-[11px] text-amber-200">
                      Posisi SL tidak searah dengan {fDirection} (
                      {fDirection === "LONG" ? "SL harus < Entry" : "SL harus > Entry"}).
                    </div>
                  )}

                  <div className="mt-3 grid grid-cols-2 gap-2.5">
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                      <p className="text-[10px] uppercase tracking-wider text-slate-500">
                        TP 1 (1R Notif / 1:1)
                      </p>
                      <p className="mt-1 font-mono text-sm font-bold text-emerald-300 tabular-nums">
                        {formatJournalPrice(fMetrics.tp1, [
                          fEntryPrice,
                          fSecondEntry,
                          fSlPrice,
                          fFullTp,
                        ])}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                      <p className="text-[10px] uppercase tracking-wider text-slate-500">
                        TP 2 (TP1 / 1:3)
                      </p>
                      <p className="mt-1 font-mono text-sm font-bold text-emerald-300 tabular-nums">
                        {formatJournalPrice(fMetrics.tp2, [
                          fEntryPrice,
                          fSecondEntry,
                          fSlPrice,
                          fFullTp,
                        ])}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                      <p className="text-[10px] uppercase tracking-wider text-slate-500">
                        TP 3 (Full TP)
                      </p>
                      <p className="mt-1 font-mono text-sm font-bold text-emerald-200 tabular-nums">
                        {formatJournalPrice(fMetrics.tp3, [
                          fEntryPrice,
                          fSecondEntry,
                          fSlPrice,
                          fFullTp,
                        ])}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                      <p className="text-[10px] uppercase tracking-wider text-slate-500">
                        Full R:R
                      </p>
                      <p className="mt-1 font-mono text-sm font-bold text-sky-300 tabular-nums">
                        {fMetrics.fullTpR != null ? `${fMetrics.fullTpR}R` : "—"}
                      </p>
                    </div>
                  </div>
                </div>

                {/* Live Copy Call Template Preview */}
                <div className="rounded-2xl border border-slate-800 bg-[#101725] p-4">
                  <div className="mb-2.5 flex items-center justify-between gap-2">
                    <h3 className="text-xs font-semibold text-slate-100">
                      Preview Template Call (Discord / Telegram)
                    </h3>
                    <CopyCallButton
                      pair={fPair || "PAIR"}
                      direction={fDirection}
                      entry_price={fParsedEntry}
                      second_entry={fParsedSecond}
                      second_entry_filled={fSecondFilled}
                      sl_price={fParsedSl}
                      full_tp={fParsedTp}
                      rawStrings={{
                        entry_price: fEntryPrice,
                        second_entry: fSecondEntry,
                        sl_price: fSlPrice,
                        full_tp: fFullTp,
                      }}
                      size="sm"
                    />
                  </div>
                  <pre className="overflow-x-auto whitespace-pre-wrap rounded-xl border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-slate-200">
                    {fTemplatePreview}
                  </pre>
                </div>
              </div>
            </form>
          )}

          {/* ================================================================= */}
          {/* TAB 4: LIST DATA (Dense Tabular Table)                            */}
          {/* ================================================================= */}
          {activeTab === "list" && (
            <div className="space-y-3">
              {/* Filter Bar */}
              <div className="flex flex-wrap items-center gap-2.5 rounded-xl border border-slate-800 bg-[#101725] p-3">
                <div className="relative min-w-[200px] flex-1">
                  <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-500" />
                  <input
                    type="text"
                    value={listSearch}
                    onChange={(e) => setListSearch(e.target.value)}
                    placeholder="Cari Pair atau Reference..."
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 py-1.5 pl-8 pr-3 text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                  />
                </div>

                <select
                  value={listMonth}
                  onChange={(e) => setListMonth(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-200 focus:border-emerald-500 focus:outline-none"
                >
                  <option value="all">Semua Bulan</option>
                  {availableMonths.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>

                <select
                  value={listStatus}
                  onChange={(e) => setListStatus(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-emerald-500 focus:outline-none"
                >
                  <option value="all">Semua Status</option>
                  {ALL_JOURNAL_STATUSES.map((st) => (
                    <option key={st} value={st}>
                      {JOURNAL_STATUS_META[st].label}
                    </option>
                  ))}
                </select>

                <select
                  value={listDir}
                  onChange={(e) => setListDir(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-emerald-500 focus:outline-none"
                >
                  <option value="all">Long &amp; Short</option>
                  <option value="LONG">Long</option>
                  <option value="SHORT">Short</option>
                </select>

                <select
                  value={listMarket}
                  onChange={(e) => setListMarket(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-emerald-500 focus:outline-none"
                >
                  <option value="all">Semua Market</option>
                  <option value="Crypto">Crypto</option>
                  <option value="IDX">IDX</option>
                  <option value="Lainnya">Lainnya</option>
                  <option value="none">Tanpa Market</option>
                </select>

                <span className="ml-auto font-mono text-[11px] text-slate-400 tabular-nums">
                  {filteredList.length} baris
                </span>
              </div>

              {/* Dense Table */}
              <div className="overflow-x-auto rounded-xl border border-slate-800 bg-[#101725]">
                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-800 bg-[#0b101b] text-[11px] text-slate-400">
                      <th className="whitespace-nowrap px-3 py-2.5 font-medium">Date</th>
                      <th className="whitespace-nowrap px-3 py-2.5 font-medium">Pair</th>
                      <th className="whitespace-nowrap px-3 py-2.5 font-medium">Market</th>
                      <th className="whitespace-nowrap px-3 py-2.5 font-medium">Dir</th>
                      <th className="whitespace-nowrap px-3 py-2.5 font-medium">Status</th>
                      <th className="whitespace-nowrap px-3 py-2.5 text-right font-medium">Entry</th>
                      <th className="whitespace-nowrap px-3 py-2.5 text-right font-medium">2nd Entry</th>
                      <th className="whitespace-nowrap px-3 py-2.5 text-right font-medium">SL</th>
                      <th className="whitespace-nowrap px-3 py-2.5 text-right font-medium">TP 1</th>
                      <th className="whitespace-nowrap px-3 py-2.5 text-right font-medium">TP 2</th>
                      <th className="whitespace-nowrap px-3 py-2.5 text-right font-medium">TP 3</th>
                      <th className="whitespace-nowrap px-3 py-2.5 text-right font-medium">Result R</th>
                      <th className="whitespace-nowrap px-3 py-2.5 text-right font-medium">Aksi</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {filteredList.length === 0 ? (
                      <tr>
                        <td colSpan={13} className="px-4 py-8 text-center text-slate-400">
                          Tidak ada data yang cocok.
                        </td>
                      </tr>
                    ) : (
                      filteredList.map((row) => {
                        const m = computeJournalMetrics(row);
                        const refPx = [
                          row.entry_price,
                          row.second_entry,
                          row.sl_price,
                          row.full_tp,
                        ];
                        const meta = JOURNAL_STATUS_META[row.status];

                        return (
                          <tr
                            key={row.id}
                            onClick={() => setSelectedEntry(row)}
                            className="cursor-pointer transition-colors hover:bg-slate-800/40"
                          >
                            <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-slate-400 tabular-nums">
                              {row.trade_date}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 font-mono font-semibold text-slate-100">
                              {row.pair}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 text-[11px] text-slate-400">
                              {row.market ?? "—"}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2">
                              <span
                                className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                  row.direction === "LONG"
                                    ? "bg-emerald-500/15 text-emerald-300"
                                    : "bg-rose-500/15 text-rose-300"
                                }`}
                              >
                                {row.direction}
                              </span>
                            </td>
                            <td className="whitespace-nowrap px-3 py-2">
                              <span
                                className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${meta.badgeCls}`}
                              >
                                {meta.label}
                              </span>
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-slate-200 tabular-nums">
                              {formatJournalPrice(row.entry_price, refPx)}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-slate-400 tabular-nums">
                              {row.second_entry != null
                                ? `${formatJournalPrice(row.second_entry, refPx)}${
                                    row.second_entry_filled ? " ✓" : ""
                                  }`
                                : "—"}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-rose-300 tabular-nums">
                              {formatJournalPrice(row.sl_price, refPx)}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-emerald-300 tabular-nums">
                              {formatJournalPrice(m.tp1, refPx)}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-emerald-300 tabular-nums">
                              {formatJournalPrice(m.tp2, refPx)}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-emerald-200 tabular-nums">
                              {formatJournalPrice(m.tp3, refPx)}
                            </td>
                            <td
                              className={`whitespace-nowrap px-3 py-2 text-right font-mono font-semibold tabular-nums ${resultRColorCls(
                                row.result_r
                              )}`}
                            >
                              {formatResultR(row.result_r)}
                            </td>
                            <td
                              className="whitespace-nowrap px-3 py-2 text-right"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <div className="inline-flex items-center gap-1">
                                <CopyCallButton
                                  pair={row.pair}
                                  direction={row.direction}
                                  entry_price={row.entry_price}
                                  second_entry={row.second_entry}
                                  second_entry_filled={row.second_entry_filled}
                                  sl_price={row.sl_price}
                                  full_tp={row.full_tp}
                                  label="Copy"
                                />
                                <button
                                  type="button"
                                  onClick={() => setSelectedEntry(row)}
                                  className="rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-800"
                                >
                                  Edit
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* ================================================================= */}
          {/* TAB 5: MONTHLY (Strict Closed Trades Aggregator)                  */}
          {/* ================================================================= */}
          {activeTab === "monthly" && (
            <div className="space-y-4">
              {/* All-Time Summary Cards */}
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
                <div className="rounded-xl border border-slate-800 bg-[#101725] p-3.5">
                  <p className="text-[11px] text-slate-400">Total Closed</p>
                  <p className="mt-1 font-mono text-xl font-bold text-slate-100 tabular-nums">
                    {monthlyReport.allTime.totalClosed}
                  </p>
                  <p className="mt-0.5 text-[10px] text-slate-500">Cancelled dikecualikan</p>
                </div>

                <div className="rounded-xl border border-slate-800 bg-[#101725] p-3.5">
                  <p className="text-[11px] text-slate-400">Win / Loss / BE</p>
                  <p className="mt-1 font-mono text-lg font-bold tabular-nums">
                    <span className="text-emerald-400">{monthlyReport.allTime.wins}</span>
                    <span className="text-slate-600"> / </span>
                    <span className="text-rose-400">{monthlyReport.allTime.losses}</span>
                    <span className="text-slate-600"> / </span>
                    <span className="text-slate-300">{monthlyReport.allTime.breakevens}</span>
                  </p>
                  <p className="mt-0.5 text-[10px] text-slate-500">Breakeven terpisah</p>
                </div>

                <div className="rounded-xl border border-slate-800 bg-[#101725] p-3.5">
                  <p className="text-[11px] text-slate-400">Winrate (All-Time)</p>
                  <p className="mt-1 font-mono text-xl font-bold text-sky-300 tabular-nums">
                    {monthlyReport.allTime.winratePct != null
                      ? `${monthlyReport.allTime.winratePct.toFixed(1)}%`
                      : "—"}
                  </p>
                  <p className="mt-0.5 text-[10px] text-slate-500">Win / (Win + Loss)</p>
                </div>

                <div className="rounded-xl border border-slate-800 bg-[#101725] p-3.5">
                  <p className="text-[11px] text-slate-400">Total Net R</p>
                  <p
                    className={`mt-1 font-mono text-xl font-bold tabular-nums ${resultRColorCls(
                      monthlyReport.allTime.totalR
                    )}`}
                  >
                    {monthlyReport.allTime.totalClosed > 0
                      ? formatResultR(monthlyReport.allTime.totalR)
                      : "—"}
                  </p>
                  <p className="mt-0.5 text-[10px] text-slate-500">Akumulasi closed trade</p>
                </div>

                <div className="rounded-xl border border-slate-800 bg-[#101725] p-3.5">
                  <p className="text-[11px] text-slate-400">Avg R / Trade</p>
                  <p
                    className={`mt-1 font-mono text-xl font-bold tabular-nums ${resultRColorCls(
                      monthlyReport.allTime.avgR
                    )}`}
                  >
                    {monthlyReport.allTime.totalClosed > 0
                      ? formatResultR(monthlyReport.allTime.avgR)
                      : "—"}
                  </p>
                  <p className="mt-0.5 text-[10px] text-slate-500">Expectancy rata-rata</p>
                </div>
              </div>

              {/* Monthly Table */}
              <div className="overflow-x-auto rounded-xl border border-slate-800 bg-[#101725]">
                <div className="flex items-center justify-between border-b border-slate-800 bg-[#0b101b] px-4 py-3">
                  <div className="flex items-center gap-2">
                    <Calendar className="h-4 w-4 text-emerald-400" />
                    <h2 className="text-xs font-semibold text-slate-100">
                      Rekap Performa Bulanan (Closed Only)
                    </h2>
                  </div>
                  <span className="font-mono text-[11px] text-slate-400">
                    {monthlyReport.months.length} bulan
                  </span>
                </div>

                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-800 text-[11px] text-slate-400">
                      <th className="px-4 py-2.5 font-medium">Bulan</th>
                      <th className="px-4 py-2.5 text-right font-medium">Total Closed</th>
                      <th className="px-4 py-2.5 text-right font-medium">Win</th>
                      <th className="px-4 py-2.5 text-right font-medium">Loss</th>
                      <th className="px-4 py-2.5 text-right font-medium">Breakeven</th>
                      <th className="px-4 py-2.5 text-right font-medium">Winrate</th>
                      <th className="px-4 py-2.5 text-right font-medium">Total R</th>
                      <th className="px-4 py-2.5 text-right font-medium">Avg R</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {monthlyReport.months.length === 0 ? (
                      <tr>
                        <td colSpan={8} className="px-4 py-8 text-center text-slate-400">
                          Belum ada trade berstatus <strong>Closed</strong>. Tutup trade dari Running Trade atau Detail Modal untuk mulai mengisi rekap bulanan.
                        </td>
                      </tr>
                    ) : (
                      monthlyReport.months.map((m) => (
                        <tr key={m.month} className="hover:bg-slate-800/35">
                          <td className="px-4 py-2.5 font-mono font-semibold text-slate-100">
                            {m.month}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-slate-200 tabular-nums">
                            {m.totalClosed}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-emerald-400 tabular-nums">
                            {m.wins}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-rose-400 tabular-nums">
                            {m.losses}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-slate-300 tabular-nums">
                            {m.breakevens}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-sky-300 tabular-nums">
                            {m.winratePct != null ? `${m.winratePct.toFixed(1)}%` : "—"}
                          </td>
                          <td
                            className={`px-4 py-2.5 text-right font-mono font-semibold tabular-nums ${resultRColorCls(
                              m.totalR
                            )}`}
                          >
                            {formatResultR(m.totalR)}
                          </td>
                          <td
                            className={`px-4 py-2.5 text-right font-mono tabular-nums ${resultRColorCls(
                              m.avgR
                            )}`}
                          >
                            {formatResultR(m.avgR)}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}

      {/* Detail / Edit / Close Modal */}
      <JournalDetailModal
        entry={selectedEntry}
        signedUrls={signedUrls}
        referenceSuggestions={referenceSuggestions}
        onClose={() => setSelectedEntry(null)}
        onSave={handleSaveDetail}
        onDelete={handleDeleteEntry}
      />
    </div>
  );
}
