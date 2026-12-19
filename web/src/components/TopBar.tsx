"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { Activity, Bell, Briefcase, CalendarClock, LineChart, Settings, Wifi, WifiOff } from "lucide-react";
import { getIdxSessionStatus, type IdxSessionStatus } from "@/lib/idx-session";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import { InboxDrawer } from "@/components/inbox/InboxDrawer";

interface HealthRow {
  service_name: string;
  status: string;
  last_heartbeat_at: string;
}

export function TopBar({
  activeMarket,
  onMarketChange,
}: {
  activeMarket?: "crypto" | "idx";
  onMarketChange?: (market: "crypto" | "idx") => void;
}) {
  const pathname = usePathname();
  const [idxStatus, setIdxStatus] = useState<IdxSessionStatus>("Closed");
  const [engineOnline, setEngineOnline] = useState<boolean | null>(null);
  const [lastSeenSec, setLastSeenSec] = useState<number | null>(null);
  const [inboxOpen, setInboxOpen] = useState(false);
  const [unreadCount, setUnreadCount] = useState(0);

  useEffect(() => {
    setIdxStatus(getIdxSessionStatus());
    const timer = setInterval(() => setIdxStatus(getIdxSessionStatus()), 60_000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;

    const refreshHealth = async () => {
      const { data } = await supabase
        .from("system_health")
        .select("service_name, status, last_heartbeat_at");
      if (!data || data.length === 0) {
        setEngineOnline(false);
        return;
      }
      const newest = (data as HealthRow[]).reduce((acc, row) => {
        const ts = new Date(row.last_heartbeat_at).getTime();
        return ts > acc ? ts : acc;
      }, 0);
      const ageSec = Math.max(0, Math.floor((Date.now() - newest) / 1000));
      setLastSeenSec(ageSec);
      setEngineOnline(ageSec <= 180);
    };

    void refreshHealth();
    const channel = supabase
      .channel("health-heartbeat")
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "system_health" },
        () => void refreshHealth()
      )
      .subscribe();

    const poll = setInterval(() => void refreshHealth(), 60_000);
    return () => {
      clearInterval(poll);
      void supabase.removeChannel(channel);
    };
  }, []);

  const navClass = (href: string) =>
    `inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 transition ${
      pathname === href
        ? "bg-slate-800 text-slate-100"
        : "text-slate-400 hover:bg-slate-800/70 hover:text-slate-100"
    }`;

  return (
    <>
      <header className="sticky top-0 z-30 border-b border-slate-800/80 bg-[#0b0f17]/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-4">
            <Link href="/" className="flex items-center gap-2 font-semibold tracking-tight text-slate-100">
              <Activity className="h-5 w-5 text-emerald-400" />
              <span>Auto-Signal</span>
            </Link>

            {activeMarket && onMarketChange && (
              <div className="inline-flex rounded-lg border border-slate-800 bg-slate-900/80 p-0.5 text-xs font-medium">
                <button
                  type="button"
                  onClick={() => onMarketChange("crypto")}
                  className={`rounded-md px-3 py-1.5 transition ${
                    activeMarket === "crypto"
                      ? "bg-emerald-500/20 text-emerald-300"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  KRIPTO (24/7)
                </button>
                <button
                  type="button"
                  onClick={() => onMarketChange("idx")}
                  className={`rounded-md px-3 py-1.5 transition ${
                    activeMarket === "idx"
                      ? "bg-sky-500/20 text-sky-300"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  SAHAM IDX (BEI)
                </button>
              </div>
            )}
          </div>

          <div className="flex items-center gap-2.5 text-xs">
            <span className="hidden items-center gap-1.5 rounded-full border border-slate-800 bg-slate-900 px-2.5 py-1 text-slate-300 lg:inline-flex">
              IDX:
              <strong
                className={
                  idxStatus === "Open"
                    ? "text-emerald-400"
                    : idxStatus === "Break" || idxStatus === "Pre-Open"
                    ? "text-amber-400"
                    : "text-slate-400"
                }
              >
                {idxStatus}
              </strong>
            </span>

            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 ${
                engineOnline === true
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                  : engineOnline === false
                  ? "border-amber-500/30 bg-amber-500/10 text-amber-300"
                  : "border-slate-800 bg-slate-900 text-slate-400"
              }`}
            >
              {engineOnline ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
              <span className="hidden sm:inline">
                {engineOnline === true
                  ? `Engine Live (${lastSeenSec ?? 0}s)`
                  : engineOnline === false
                  ? "Engine Offline"
                  : "Menunggu Engine"}
              </span>
            </span>

            <nav className="flex items-center gap-1">
              <Link href="/idx-plan" className={navClass("/idx-plan")} title="IDX Next-Day Buy Plan">
                <CalendarClock className="h-4 w-4 text-sky-400" />
                <span className="hidden md:inline">Next-Day Plan</span>
              </Link>
              <Link href="/trades" className={navClass("/trades")} title="Active Trades">
                <Briefcase className="h-4 w-4" />
                <span className="hidden md:inline">Trades</span>
              </Link>
              <Link href="/performance" className={navClass("/performance")} title="Performance Analytics">
                <LineChart className="h-4 w-4" />
                <span className="hidden md:inline">Performance</span>
              </Link>
              <button
                type="button"
                onClick={() => setInboxOpen(true)}
                className="relative inline-flex items-center rounded-md p-1.5 text-slate-400 transition hover:bg-slate-800/70 hover:text-slate-100"
                title="Inbox Notifikasi"
              >
                <Bell className="h-4 w-4" />
                {unreadCount > 0 && (
                  <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-emerald-500 px-1 text-[10px] font-bold text-slate-950">
                    {unreadCount > 9 ? "9+" : unreadCount}
                  </span>
                )}
              </button>
              <Link href="/settings" className={navClass("/settings")} title="Settings & Admin">
                <Settings className="h-4 w-4" />
              </Link>
            </nav>
          </div>
        </div>
      </header>
      <InboxDrawer
        open={inboxOpen}
        onClose={() => setInboxOpen(false)}
        onUnreadCountChange={setUnreadCount}
      />
    </>
  );
}
