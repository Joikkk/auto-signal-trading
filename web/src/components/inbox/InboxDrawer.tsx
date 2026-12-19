"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { CheckCheck, X } from "lucide-react";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { InboxRow } from "@/lib/types";
import { formatRelativeAge } from "@/lib/validity";

export function InboxDrawer({
  open,
  onClose,
  onUnreadCountChange,
}: {
  open: boolean;
  onClose: () => void;
  onUnreadCountChange?: (count: number) => void;
}) {
  const [items, setItems] = useState<InboxRow[]>([]);
  const [tab, setTab] = useState<"ALL" | "crypto" | "idx" | "ACTIVE_TRADE">("ALL");

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;

    const load = async () => {
      const { data } = await supabase
        .from("inbox_notifications")
        .select("*")
        .order("created_at", { ascending: false })
        .limit(50);
      const rows = (data as InboxRow[]) ?? [];
      setItems(rows);
      onUnreadCountChange?.(rows.filter((r) => !r.is_read).length);
    };

    void load();
    const ch = supabase
      .channel("inbox-realtime")
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "inbox_notifications" },
        () => void load()
      )
      .subscribe();

    return () => {
      void supabase.removeChannel(ch);
    };
  }, [onUnreadCountChange]);

  const markAllRead = async () => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    await supabase.from("inbox_notifications").update({ is_read: true }).eq("is_read", false);
    setItems((prev) => prev.map((x) => ({ ...x, is_read: true })));
    onUnreadCountChange?.(0);
  };

  const markOneRead = async (id: string) => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    await supabase.from("inbox_notifications").update({ is_read: true }).eq("id", id);
    setItems((prev) => {
      const next = prev.map((x) => (x.id === id ? { ...x, is_read: true } : x));
      onUnreadCountChange?.(next.filter((r) => !r.is_read).length);
      return next;
    });
  };

  if (!open) return null;

  const filtered = items.filter((item) => {
    if (tab === "ALL") return true;
    if (tab === "ACTIVE_TRADE") return item.category === "ACTIVE_TRADE";
    return item.market === tab;
  });

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/65 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-label="Inbox Notifikasi"
    >
      <div className="safe-top safe-bottom flex h-dvh w-full max-w-md flex-col border-l border-slate-800 bg-[#0f1522]">
        <div className="flex items-center justify-between gap-2 border-b border-slate-800 px-3 py-2.5 md:px-4 md:py-3">
          <h2 className="text-sm font-semibold text-slate-100">Inbox Notifikasi</h2>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={markAllRead}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-xs text-slate-300 hover:bg-slate-800 active:bg-slate-800 md:min-h-0 md:rounded-md md:px-2 md:py-1 md:text-[11px]"
            >
              <CheckCheck className="h-4 w-4 md:h-3.5 md:w-3.5" aria-hidden="true" /> Tandai dibaca
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Tutup Inbox"
              className="inline-flex h-11 w-11 items-center justify-center rounded-lg text-slate-400 hover:bg-slate-800 hover:text-slate-100 active:bg-slate-800 md:h-8 md:w-8 md:rounded-md"
            >
              <X className="h-5 w-5 md:h-4 md:w-4" aria-hidden="true" />
            </button>
          </div>
        </div>

        <div
          className="no-scrollbar flex flex-nowrap gap-1 overflow-x-auto border-b border-slate-800 px-3 py-2 text-xs"
          role="tablist"
          aria-label="Kategori Notifikasi"
        >
          {(["ALL", "crypto", "idx", "ACTIVE_TRADE"] as const).map((t) => (
            <button
              key={t}
              type="button"
              role="tab"
              aria-selected={tab === t}
              onClick={() => setTab(t)}
              className={`min-h-[40px] shrink-0 whitespace-nowrap rounded-lg px-3 py-1.5 font-medium transition md:min-h-0 md:rounded-md md:px-2.5 md:py-1 ${
                tab === t
                  ? "bg-emerald-500/20 text-emerald-300"
                  : "text-slate-400 hover:text-slate-200 active:bg-slate-800"
              }`}
            >
              {t === "ALL" ? "Semua" : t === "ACTIVE_TRADE" ? "Active Trade" : t.toUpperCase()}
            </button>
          ))}
        </div>

        <div className="flex-1 divide-y divide-slate-800/70 overflow-y-auto overscroll-contain">
          {filtered.length === 0 ? (
            <div className="p-8 text-center text-xs text-slate-500">
              Belum ada notifikasi di kategori ini.
            </div>
          ) : (
            filtered.map((item) => {
              const href = item.signal_id
                ? `/signal/${item.signal_id}`
                : item.active_trade_id
                ? "/trades"
                : "#";
              return (
                <Link
                  key={item.id}
                  href={href}
                  onClick={() => {
                    if (!item.is_read) void markOneRead(item.id);
                    onClose();
                  }}
                  className={`block min-h-[44px] px-4 py-3.5 transition hover:bg-slate-800/50 active:bg-slate-800/60 ${
                    item.is_read ? "opacity-75" : "bg-emerald-500/5"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-100">{item.title}</span>
                    <span className="shrink-0 text-[10px] text-slate-500">
                      {formatRelativeAge(item.created_at)}
                    </span>
                  </div>
                  <p className="mt-1 text-xs leading-relaxed text-slate-400">{item.body}</p>
                </Link>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
