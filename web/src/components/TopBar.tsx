"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import {
  Activity,
  Bell,
  Briefcase,
  Building2,
  CalendarClock,
  GitCompareArrows,
  LayoutGrid,
  LineChart,
  Settings,
  Wifi,
  WifiOff,
} from "lucide-react";
import { getIdxSessionStatus, type IdxSessionStatus } from "@/lib/idx-session";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import { InboxDrawer } from "@/components/inbox/InboxDrawer";

interface HealthRow {
  service_name: string;
  status: string;
  last_heartbeat_at: string;
}

const MOBILE_TABS = [
  { href: "/", label: "Board", Icon: LayoutGrid },
  { href: "/idx-plan", label: "IDX Plan", Icon: CalendarClock },
  { href: "/trades", label: "Trades", Icon: Briefcase },
  { href: "/performance", label: "Performa", Icon: LineChart },
  { href: "/settings", label: "Settings", Icon: Settings },
] as const;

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
    `inline-flex items-center gap-1.5 rounded-lg px-2.5 py-2 transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400 ${
      pathname === href
        ? "bg-slate-800 text-slate-100"
        : "text-slate-400 hover:bg-slate-800/70 hover:text-slate-100"
    }`;

  const isTabActive = (href: string) => {
    if (href === "/") return pathname === "/" || pathname.startsWith("/signal/") || pathname.startsWith("/chart/");
    return pathname === href;
  };

  return (
    <>
      <header className="safe-top sticky top-0 z-30 border-b border-slate-800/80 bg-[#0b0f17]/95 backdrop-blur-md">
        <div className="safe-x mx-auto flex max-w-7xl items-center justify-between gap-2 px-3 py-2 md:gap-3 md:px-4 md:py-2.5">
          {/* Left: Brand + Desktop Market Toggle */}
          <div className="flex min-w-0 items-center gap-3 md:gap-4">
            <Link
              href="/"
              className="flex min-h-[44px] shrink-0 items-center gap-2 font-semibold tracking-tight text-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
            >
              <Activity className="h-5 w-5 shrink-0 text-emerald-400" aria-hidden="true" />
              <span className="text-sm sm:text-base">Auto-Signal</span>
            </Link>

            {activeMarket && onMarketChange && (
              <div
                className="hidden rounded-lg border border-slate-800 bg-slate-900/80 p-0.5 text-xs font-medium md:inline-flex"
                role="tablist"
                aria-label="Pilih Pasar"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeMarket === "crypto"}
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
                  role="tab"
                  aria-selected={activeMarket === "idx"}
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

          {/* Right: Status + Desktop Nav + Bell */}
          <div className="flex shrink-0 items-center gap-1.5 text-xs md:gap-2.5">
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
              className={`inline-flex min-h-[36px] items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium ${
                engineOnline === true
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                  : engineOnline === false
                  ? "border-amber-500/30 bg-amber-500/10 text-amber-300"
                  : "border-slate-800 bg-slate-900 text-slate-400"
              }`}
              title={
                engineOnline === true
                  ? `Engine Live (${lastSeenSec ?? 0}s)`
                  : engineOnline === false
                  ? "Engine Offline"
                  : "Menunggu Engine"
              }
            >
              {engineOnline ? (
                <Wifi className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              ) : (
                <WifiOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              )}
              <span className="sm:hidden">
                {engineOnline === true ? "Live" : engineOnline === false ? "Off" : "..."}
              </span>
              <span className="hidden sm:inline">
                {engineOnline === true
                  ? `Engine Live (${lastSeenSec ?? 0}s)`
                  : engineOnline === false
                  ? "Engine Offline"
                  : "Menunggu Engine"}
              </span>
            </span>

            {/* Desktop Nav */}
            <nav aria-label="Navigasi Utama" className="hidden items-center gap-1 md:flex">
              <Link
                href="/idx-plan"
                className={navClass("/idx-plan")}
                aria-current={pathname === "/idx-plan" ? "page" : undefined}
                title="IDX Next-Day Buy Plan"
              >
                <CalendarClock className="h-4 w-4 text-sky-400" aria-hidden="true" />
                <span>Next-Day Plan</span>
              </Link>
              <Link
                href="/idx/broksum"
                className={navClass("/idx/broksum")}
                aria-current={pathname === "/idx/broksum" ? "page" : undefined}
                title="Analisa Broksum Saham IDX"
              >
                <Building2 className="h-4 w-4 text-sky-400" aria-hidden="true" />
                <span>Broksum IDX</span>
              </Link>
              <Link
                href="/idx/compare"
                className={navClass("/idx/compare")}
                aria-current={pathname === "/idx/compare" ? "page" : undefined}
                title="Bandingkan Multi-Saham IDX"
              >
                <GitCompareArrows className="h-4 w-4 text-sky-400" aria-hidden="true" />
                <span>Compare IDX</span>
              </Link>
              <Link
                href="/trades"
                className={navClass("/trades")}
                aria-current={pathname === "/trades" ? "page" : undefined}
                title="Active Trades"
              >
                <Briefcase className="h-4 w-4" aria-hidden="true" />
                <span>Trades</span>
              </Link>
              <Link
                href="/performance"
                className={navClass("/performance")}
                aria-current={pathname === "/performance" ? "page" : undefined}
                title="Performance Analytics"
              >
                <LineChart className="h-4 w-4" aria-hidden="true" />
                <span>Performance</span>
              </Link>
              <Link
                href="/settings"
                className={navClass("/settings")}
                aria-current={pathname === "/settings" ? "page" : undefined}
                aria-label="Settings & Admin"
                title="Settings & Admin"
              >
                <Settings className="h-4 w-4" aria-hidden="true" />
              </Link>
            </nav>

            {/* Inbox Bell — >= 44x44px touch target */}
            <button
              type="button"
              onClick={() => setInboxOpen(true)}
              aria-label={
                unreadCount > 0
                  ? `Buka Inbox Notifikasi, ${unreadCount} belum dibaca`
                  : "Buka Inbox Notifikasi"
              }
              title="Inbox Notifikasi"
              className="relative inline-flex h-11 w-11 items-center justify-center rounded-lg text-slate-300 transition hover:bg-slate-800/70 hover:text-slate-100 active:bg-slate-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
            >
              <Bell className="h-5 w-5 md:h-4 md:w-4" aria-hidden="true" />
              {unreadCount > 0 && (
                <span className="absolute right-1.5 top-1.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-emerald-500 px-1 text-[10px] font-bold text-slate-950">
                  {unreadCount > 9 ? "9+" : unreadCount}
                </span>
              )}
            </button>
          </div>
        </div>

        {/* Mobile-only compact Market Switcher bar */}
        {activeMarket && onMarketChange && (
          <div className="safe-x border-t border-slate-800/60 px-3 py-1.5 md:hidden">
            <div
              className="grid grid-cols-2 gap-1 rounded-lg border border-slate-800 bg-slate-900/90 p-0.5 text-xs font-semibold"
              role="tablist"
              aria-label="Pilih Pasar"
            >
              <button
                type="button"
                role="tab"
                aria-selected={activeMarket === "crypto"}
                onClick={() => onMarketChange("crypto")}
                className={`min-h-[44px] rounded-md px-2 py-1.5 transition ${
                  activeMarket === "crypto"
                    ? "bg-emerald-500/20 text-emerald-300"
                    : "text-slate-400 active:bg-slate-800"
                }`}
              >
                KRIPTO (24/7)
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeMarket === "idx"}
                onClick={() => onMarketChange("idx")}
                className={`min-h-[44px] rounded-md px-2 py-1.5 transition ${
                  activeMarket === "idx"
                    ? "bg-sky-500/20 text-sky-300"
                    : "text-slate-400 active:bg-slate-800"
                }`}
              >
                IDX •{" "}
                <span
                  className={
                    idxStatus === "Open"
                      ? "text-emerald-400"
                      : idxStatus === "Break" || idxStatus === "Pre-Open"
                      ? "text-amber-400"
                      : "text-slate-400"
                  }
                >
                  {idxStatus}
                </span>
              </button>
            </div>
          </div>
        )}
      </header>

      {/* Mobile Fixed Bottom Navigation Bar (5 top-level destinations, >=44px targets) */}
      <nav
        aria-label="Navigasi Mobile"
        className="safe-bottom safe-x fixed inset-x-0 bottom-0 z-40 border-t border-slate-800/90 bg-[#0b0f17]/95 backdrop-blur-md md:hidden"
      >
        <div className="grid h-16 grid-cols-5">
          {MOBILE_TABS.map(({ href, label, Icon }) => {
            const active = isTabActive(href);
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                className={`relative flex min-h-[48px] flex-col items-center justify-center gap-0.5 text-[11px] font-medium transition active:bg-slate-800/60 focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-emerald-400 ${
                  active ? "text-emerald-400" : "text-slate-400"
                }`}
              >
                {active && (
                  <span
                    className="absolute top-0 h-0.5 w-8 rounded-full bg-emerald-400"
                    aria-hidden="true"
                  />
                )}
                <Icon className="h-5 w-5" aria-hidden="true" />
                <span className="truncate">{label}</span>
              </Link>
            );
          })}
        </div>
      </nav>

      <InboxDrawer
        open={inboxOpen}
        onClose={() => setInboxOpen(false)}
        onUnreadCountChange={setUnreadCount}
      />
    </>
  );
}
