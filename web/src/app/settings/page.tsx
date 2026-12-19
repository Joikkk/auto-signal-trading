"use client";

import { useEffect, useState } from "react";
import { Save, Shield, Upload } from "lucide-react";
import { TopBar } from "@/components/TopBar";
import { getSupabaseBrowserClient } from "@/lib/supabase";

export default function SettingsPage() {
  const [userId, setUserId] = useState<string | null>(null);
  const [isAdmin, setIsAdmin] = useState(false);
  const [telegramChatId, setTelegramChatId] = useState("");
  const [telegramEnabled, setTelegramEnabled] = useState(false);
  const [telegramMinScore, setTelegramMinScore] = useState(75);
  const [telegramMaxPerHour, setTelegramMaxPerHour] = useState(10);
  const [quietStart, setQuietStart] = useState("23:00");
  const [quietEnd, setQuietEnd] = useState("06:00");
  const [bypassQuiet, setBypassQuiet] = useState(true);
  const [emailAddress, setEmailAddress] = useState("");
  const [emailDigestEnabled, setEmailDigestEnabled] = useState(true);
  const [syariahDefault, setSyariahDefault] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  // Admin CSV import state
  const [listType, setListType] = useState<"ISSI" | "FCA">("ISSI");
  const [csvCodes, setCsvCodes] = useState("");
  const [holidayDate, setHolidayDate] = useState("");
  const [holidayNote, setHolidayNote] = useState("");

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    const load = async () => {
      const { data: u } = await supabase.auth.getUser();
      if (!u.user) return;
      setUserId(u.user.id);

      const [prefResp, adminResp] = await Promise.all([
        supabase.from("user_preferences").select("*").eq("user_id", u.user.id).maybeSingle(),
        supabase.from("app_admins").select("user_id").eq("user_id", u.user.id).maybeSingle(),
      ]);

      setIsAdmin(Boolean(adminResp.data));
      const p = prefResp.data;
      if (p) {
        setTelegramChatId(p.telegram_chat_id ?? "");
        setTelegramEnabled(Boolean(p.telegram_enabled));
        setTelegramMinScore(Number(p.telegram_min_score ?? 75));
        setTelegramMaxPerHour(Number(p.telegram_max_per_hour ?? 10));
        setQuietStart(String(p.quiet_hours_start ?? "23:00").slice(0, 5));
        setQuietEnd(String(p.quiet_hours_end ?? "06:00").slice(0, 5));
        setBypassQuiet(Boolean(p.bypass_quiet_for_active_trades));
        setEmailAddress(p.email_address ?? u.user.email ?? "");
        setEmailDigestEnabled(Boolean(p.email_idx_digest_enabled));
        setSyariahDefault(Boolean(p.idx_syariah_only_default));
      }
    };
    void load();
  }, []);

  const savePreferences = async (e: React.FormEvent) => {
    e.preventDefault();
    const supabase = getSupabaseBrowserClient();
    if (!supabase || !userId) return;
    const { error } = await supabase.from("user_preferences").upsert({
      user_id: userId,
      telegram_chat_id: telegramChatId.trim() || null,
      telegram_enabled: telegramEnabled,
      telegram_min_score: telegramMinScore,
      telegram_max_per_hour: telegramMaxPerHour,
      quiet_hours_start: quietStart,
      quiet_hours_end: quietEnd,
      bypass_quiet_for_active_trades: bypassQuiet,
      email_address: emailAddress.trim() || null,
      email_idx_digest_enabled: emailDigestEnabled,
      idx_syariah_only_default: syariahDefault,
      updated_at: new Date().toISOString(),
    });
    setMsg(error ? `Gagal: ${error.message}` : "Preferensi berhasil disimpan.");
  };

  const uploadReferenceList = async () => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase || !userId || !csvCodes.trim()) return;
    const today = new Date().toISOString().slice(0, 10);
    const codes = csvCodes
      .split(/[\s,;]+/)
      .map((s) => s.trim().toUpperCase())
      .filter((s) => s.length >= 4 && s.length <= 5);
    if (codes.length === 0) return;

    const rows = codes.map((base_code) => ({
      list_type: listType,
      base_code,
      effective_date: today,
      uploaded_by: userId,
    }));
    const { error } = await supabase
      .from("idx_reference_lists")
      .upsert(rows, { onConflict: "list_type,base_code,effective_date" });
    setMsg(
      error
        ? `Gagal upload ${listType}: ${error.message}`
        : `Berhasil menyimpan ${rows.length} emiten ke daftar ${listType}.`
    );
    if (!error) setCsvCodes("");
  };

  const addHoliday = async () => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase || !holidayDate) return;
    const { error } = await supabase.from("market_calendar").upsert({
      market: "idx",
      date: holidayDate,
      is_trading_day: false,
      note: holidayNote.trim() || "Libur Bursa",
    });
    setMsg(error ? `Gagal: ${error.message}` : `Hari libur ${holidayDate} tersimpan.`);
    if (!error) {
      setHolidayDate("");
      setHolidayNote("");
    }
  };

  return (
    <div className="min-h-screen">
      <TopBar />
      <main className="mx-auto max-w-4xl space-y-6 px-4 py-6 text-xs">
        <h1 className="text-lg font-semibold text-slate-100">Settings &amp; Notifikasi</h1>

        {msg && (
          <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-emerald-300">
            {msg}
          </div>
        )}

        <form onSubmit={savePreferences} className="space-y-4 rounded-xl border border-slate-800 bg-[#121826] p-5">
          <h2 className="text-sm font-semibold text-slate-100">Telegram Bot &amp; Email IDX Next-Day Plan</h2>

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-slate-400">Telegram Chat ID</label>
              <input
                type="text"
                value={telegramChatId}
                onChange={(e) => setTelegramChatId(e.target.value)}
                placeholder="Contoh: 123456789"
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-slate-400">Email Tujuan Digest IDX (18:00 WIB)</label>
              <input
                type="email"
                value={emailAddress}
                onChange={(e) => setEmailAddress(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-slate-400">Min Skor Telegram (default 75)</label>
              <input
                type="number"
                min={65}
                max={95}
                value={telegramMinScore}
                onChange={(e) => setTelegramMinScore(Number(e.target.value))}
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-slate-400">Maks Notif Sinyal / Jam</label>
              <input
                type="number"
                min={1}
                max={50}
                value={telegramMaxPerHour}
                onChange={(e) => setTelegramMaxPerHour(Number(e.target.value))}
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-slate-400">Quiet Hours Mulai (WIB)</label>
              <input
                type="time"
                value={quietStart}
                onChange={(e) => setQuietStart(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-slate-400">Quiet Hours Selesai (WIB)</label>
              <input
                type="time"
                value={quietEnd}
                onChange={(e) => setQuietEnd(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-slate-100"
              />
            </div>
          </div>

          <div className="flex flex-wrap gap-4 pt-1 text-slate-300">
            <label className="inline-flex items-center gap-2">
              <input type="checkbox" checked={telegramEnabled} onChange={(e) => setTelegramEnabled(e.target.checked)} className="accent-emerald-500" />
              Aktifkan Push Telegram
            </label>
            <label className="inline-flex items-center gap-2">
              <input type="checkbox" checked={bypassQuiet} onChange={(e) => setBypassQuiet(e.target.checked)} className="accent-emerald-500" />
              Active Trade Alert Bypass Quiet Hours
            </label>
            <label className="inline-flex items-center gap-2">
              <input type="checkbox" checked={emailDigestEnabled} onChange={(e) => setEmailDigestEnabled(e.target.checked)} className="accent-emerald-500" />
              Email IDX Next-Day Buy Plan
            </label>
            <label className="inline-flex items-center gap-2">
              <input type="checkbox" checked={syariahDefault} onChange={(e) => setSyariahDefault(e.target.checked)} className="accent-sky-400" />
              Default Filter Syariah (ISSI)
            </label>
          </div>

          <button
            type="submit"
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 font-semibold text-slate-950 hover:bg-emerald-400"
          >
            <Save className="h-3.5 w-3.5" /> Simpan Preferensi
          </button>
        </form>

        {isAdmin && (
          <section className="space-y-4 rounded-xl border border-sky-500/30 bg-[#121826] p-5">
            <div className="flex items-center gap-2 text-sm font-semibold text-sky-300">
              <Shield className="h-4 w-4" /> Admin Data Manager (Global)
            </div>

            <div className="space-y-2">
              <div className="flex items-center gap-2">
                <select
                  value={listType}
                  onChange={(e) => setListType(e.target.value as "ISSI" | "FCA")}
                  className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-200"
                >
                  <option value="ISSI">Daftar Syariah (ISSI)</option>
                  <option value="FCA">Daftar Papan Pemantauan Khusus (FCA)</option>
                </select>
                <span className="text-slate-400">Tempel kode emiten dipisah koma/spasi/baris baru</span>
              </div>
              <textarea
                rows={3}
                value={csvCodes}
                onChange={(e) => setCsvCodes(e.target.value)}
                placeholder="Contoh: BBCA, TLKM, ASII, ICBP, KLBF"
                className="w-full rounded-lg border border-slate-700 bg-slate-900 p-2.5 font-mono text-slate-100"
              />
              <button
                type="button"
                onClick={() => void uploadReferenceList()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-3 py-1.5 font-semibold text-slate-950 hover:bg-sky-400"
              >
                <Upload className="h-3.5 w-3.5" /> Simpan Daftar {listType}
              </button>
            </div>

            <div className="border-t border-slate-800 pt-4">
              <div className="mb-2 font-medium text-slate-200">Tambah Hari Libur Bursa (BEI)</div>
              <div className="flex flex-wrap gap-2">
                <input
                  type="date"
                  value={holidayDate}
                  onChange={(e) => setHolidayDate(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-100"
                />
                <input
                  type="text"
                  value={holidayNote}
                  onChange={(e) => setHolidayNote(e.target.value)}
                  placeholder="Keterangan (mis. Libur Natal)"
                  className="flex-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-100"
                />
                <button
                  type="button"
                  onClick={() => void addHoliday()}
                  className="rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 py-1.5 text-sky-300 hover:bg-sky-500/25"
                >
                  Simpan Libur
                </button>
              </div>
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
