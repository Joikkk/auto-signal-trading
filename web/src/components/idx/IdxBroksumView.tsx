"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  Building2,
  Clock,
  Database,
  GitCompareArrows,
  LineChart,
  RefreshCw,
  Search,
  TrendingDown,
  TrendingUp,
  Users,
  X,
} from "lucide-react";
import { buildIdxChartHref, saveIdxReturnHref } from "@/lib/idx-nav-state";
import { getSupabaseBrowserClient } from "@/lib/supabase";

type BroksumTab = "ticker" | "broker";
type FlowFilter = "ALL" | "AKUMULASI" | "DISTRIBUSI";
type InvestorFilter = "all" | "foreign" | "domestic";
type PeriodOption = "1d" | "1w" | "1m" | "3m";

interface BrokerNetRow {
  code: string;
  name?: string | null;
  kind?: string | null;
  buy_lots: number;
  buy_value: number;
  buy_avg?: number | null;
  sell_lots: number;
  sell_value: number;
  sell_avg?: number | null;
  net_lots: number;
  net_value: number;
  avg_price?: number | null;
  status: "AKUMULASI" | "DISTRIBUSI" | "NETRAL";
}

interface TickerBroksumResponse {
  mode?: "ticker";
  ticker: string;
  as_of: string;
  source_provider: string;
  cached?: boolean;
  stale?: boolean;
  fallback_reason?: string;
  warnings?: string[];
  quote?: {
    name?: string | null;
    price?: number | null;
    change_pct?: number | null;
  } | null;
  accumulation_score?: {
    score?: number | null;
    signal?: string | null;
    phase?: string | null;
    net_pct?: number | null;
    net_value?: number | null;
    net_lots?: number | null;
    bandar_average?: number | null;
    bandar_gain_pct?: number | null;
    foreign_net_value?: number | null;
    foreign_net_pct?: number | null;
    reasons?: string[];
  } | null;
  broksum?: {
    name?: string | null;
    from?: string | null;
    to?: string | null;
    investor?: string | null;
    board?: string | null;
    total_value?: number | null;
    total_lots?: number | null;
    average_price?: number | null;
    buy_value?: number | null;
    sell_value?: number | null;
    foreign_net_value?: number | null;
    buyer_count?: number | null;
    seller_count?: number | null;
    rounded?: boolean | null;
    concentration?: {
      top1_buy_pct?: number | null;
      top3_buy_pct?: number | null;
      top5_buy_pct?: number | null;
      top1_sell_pct?: number | null;
      top3_sell_pct?: number | null;
      top5_sell_pct?: number | null;
    } | null;
    brokers_net?: BrokerNetRow[];
    buyers?: Array<{
      rank: number;
      code: string;
      name?: string | null;
      kind?: string | null;
      lots: number;
      value: number;
      average_price?: number | null;
    }>;
    sellers?: Array<{
      rank: number;
      code: string;
      name?: string | null;
      kind?: string | null;
      lots: number;
      value: number;
      average_price?: number | null;
    }>;
  } | null;
}

interface BrokerLeaderboardRow {
  rank: number;
  code: string;
  name?: string | null;
  kind?: string | null;
  buy_value: number;
  sell_value: number;
  total_value: number;
  net_value: number;
  buy_lots?: number;
  sell_lots?: number;
  total_lots?: number;
  net_lots?: number;
  frequency?: number | null;
  active_stocks?: number | null;
  top_buy_tickers?: string[];
  top_sell_tickers?: string[];
  status: "AKUMULASI" | "DISTRIBUSI" | "NETRAL";
}

interface BrokersLeaderboardResponse {
  mode: "brokers";
  as_of: string;
  source_provider: string;
  cached?: boolean;
  stale?: boolean;
  fallback_reason?: string;
  warnings?: string[];
  meta?: {
    period?: string | null;
    from?: string | null;
    to?: string | null;
    scanned_stocks?: number | null;
    total_brokers?: number | null;
  };
  brokers?: BrokerLeaderboardRow[];
}

interface BrokerStockRow {
  ticker: string;
  name?: string | null;
  buy_lots: number;
  buy_value: number;
  buy_avg?: number | null;
  buy_rank?: number | null;
  sell_lots: number;
  sell_value: number;
  sell_avg?: number | null;
  sell_rank?: number | null;
  net_lots: number;
  net_value: number;
  average_price?: number | null;
  share_pct?: number | null;
  status: "AKUMULASI" | "DISTRIBUSI" | "NETRAL";
}

interface BrokerStocksResponse {
  mode: "broker";
  as_of: string;
  source_provider: string;
  cached?: boolean;
  stale?: boolean;
  fallback_reason?: string;
  warnings?: string[];
  broker?: {
    code: string;
    name?: string | null;
    period?: string | null;
    from?: string | null;
    to?: string | null;
    scanned?: number | null;
    checked?: number | null;
    bought_value?: number | null;
    sold_value?: number | null;
    net_value?: number | null;
  };
  stocks?: BrokerStockRow[];
}

const POPULAR_TICKERS = ["BBCA", "BBRI", "BMRI", "TLKM", "ASII", "DSSA", "KETR", "ADRO", "AMMN"];
const POPULAR_BROKERS = [
  { code: "YP", label: "YP • Mirae" },
  { code: "AK", label: "AK • UBS" },
  { code: "BK", label: "BK • JPMorgan" },
  { code: "RX", label: "RX • Macquarie" },
  { code: "CC", label: "CC • Mandiri" },
  { code: "PD", label: "PD • IndoPremier" },
  { code: "ZP", label: "ZP • Maybank" },
  { code: "KZ", label: "KZ • CLSA" },
  { code: "MG", label: "MG • Semesta" },
  { code: "NI", label: "NI • BNI" },
];

function fmtIdrCompact(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return "—";
  const sign = val < 0 ? "-" : "";
  const abs = Math.abs(val);
  if (abs >= 1e12) return `${sign}Rp ${(abs / 1e12).toFixed(2)} T`;
  if (abs >= 1e9) return `${sign}Rp ${(abs / 1e9).toFixed(2)} M`;
  if (abs >= 1e6) return `${sign}Rp ${(abs / 1e6).toFixed(1)} Jt`;
  return `${sign}Rp ${Math.round(abs).toLocaleString("id-ID")}`;
}

function fmtSignedIdr(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return "—";
  const prefix = val > 0 ? "+" : "";
  return `${prefix}${fmtIdrCompact(val)}`;
}

function fmtLot(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return "—";
  const abs = Math.abs(val);
  const sign = val < 0 ? "-" : "";
  if (abs >= 1e6) return `${sign}${(abs / 1e6).toFixed(2)} Jt`;
  if (abs >= 1e3) return `${sign}${(abs / 1e3).toFixed(1)} Rb`;
  return `${sign}${Math.round(abs).toLocaleString("id-ID")}`;
}

function fmtPriceIdr(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val) || val <= 0) return "—";
  return `Rp ${Math.round(val).toLocaleString("id-ID")}`;
}

function fmtPct(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return "—";
  return `${val.toFixed(1)}%`;
}

function fmtKindBadge(kind: string | null | undefined): { label: string; cls: string } {
  const k = (kind ?? "").toLowerCase();
  if (k === "foreign") return { label: "Asing", cls: "border-sky-500/35 bg-sky-500/15 text-sky-300" };
  if (k === "state_owned") return { label: "BUMN", cls: "border-violet-500/35 bg-violet-500/15 text-violet-300" };
  if (k === "local") return { label: "Lokal", cls: "border-slate-700 bg-slate-800/80 text-slate-300" };
  return { label: "—", cls: "border-slate-800 bg-slate-900 text-slate-500" };
}

function fmtSignalLabel(signal: string | null | undefined): { label: string; cls: string } {
  const s = (signal ?? "").toLowerCase();
  if (s === "big_accumulation") return { label: "Big Accumulation", cls: "border-emerald-400/50 bg-emerald-500/20 text-emerald-200" };
  if (s === "accumulation") return { label: "Accumulation", cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300" };
  if (s === "big_distribution") return { label: "Big Distribution", cls: "border-rose-400/50 bg-rose-500/20 text-rose-200" };
  if (s === "distribution") return { label: "Distribution", cls: "border-rose-500/40 bg-rose-500/15 text-rose-300" };
  return { label: "Netral", cls: "border-slate-700 bg-slate-800 text-slate-300" };
}

function fmtAsOf(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return (
    d.toLocaleString("id-ID", {
      timeZone: "Asia/Jakarta",
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }) + " WIB"
  );
}

export function IdxBroksumView() {
  const searchParams = useSearchParams();
  const router = useRouter();

  const rawUrlMode = (searchParams.get("mode") ?? "").toLowerCase();
  const rawUrlBroker = (searchParams.get("broker") ?? "").trim().toUpperCase();
  const validUrlBroker = /^[A-Z]{2}$/.test(rawUrlBroker) ? rawUrlBroker : null;

  const initialTab: BroksumTab =
    rawUrlMode === "broker" || rawUrlMode === "brokers" ? "broker" : "ticker";
  const initialTicker = (searchParams.get("ticker") ?? "BBCA").toUpperCase().replace(/\.JK$/i, "");
  const initialSelectedBroker: string | null =
    rawUrlMode === "broker" && validUrlBroker ? validUrlBroker : null;

  const [mode, setMode] = useState<BroksumTab>(initialTab);
  const [tickerInput, setTickerInput] = useState(initialTicker);
  const [activeTicker, setActiveTicker] = useState(initialTicker);
  // In Tab "Broker": selectedBroker === null shows Leaderboard Aktivitas Broker (`mode=brokers`),
  // while selectedBroker === "YP" shows drill-down Detail Broker (`mode=broker&broker=YP`).
  const [selectedBroker, setSelectedBroker] = useState<string | null>(initialSelectedBroker);
  const [brokerSearchInput, setBrokerSearchInput] = useState(initialSelectedBroker ?? "");

  const [period, setPeriod] = useState<PeriodOption>("1w");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [investor, setInvestor] = useState<InvestorFilter>("all");
  const [flowFilter, setFlowFilter] = useState<FlowFilter>("ALL");

  const [tickerData, setTickerData] = useState<TickerBroksumResponse | null>(null);
  const [leaderboardData, setLeaderboardData] = useState<BrokersLeaderboardResponse | null>(null);
  const [brokerData, setBrokerData] = useState<BrokerStocksResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [errorKind, setErrorKind] = useState<string | null>(null);
  const [cacheHeader, setCacheHeader] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const reqSeqRef = useRef(0);

  const currentBroksumHref = useMemo(() => {
    const qs = new URLSearchParams();
    if (mode === "ticker") {
      qs.set("mode", "ticker");
      qs.set("ticker", activeTicker);
    } else if (selectedBroker) {
      qs.set("mode", "broker");
      qs.set("broker", selectedBroker);
    } else {
      qs.set("mode", "brokers");
    }
    if (period !== "1w") qs.set("period", period);
    return `/idx/broksum?${qs.toString()}`;
  }, [mode, activeTicker, selectedBroker, period]);

  const syncUrl = useCallback(
    (nextTab: BroksumTab, t: string, b: string | null) => {
      const qs = new URLSearchParams();
      if (nextTab === "ticker") {
        qs.set("mode", "ticker");
        qs.set("ticker", t);
      } else if (b) {
        qs.set("mode", "broker");
        qs.set("broker", b);
      } else {
        qs.set("mode", "brokers");
      }
      const next = `/idx/broksum?${qs.toString()}`;
      router.replace(next, { scroll: false });
      saveIdxReturnHref(next);
    },
    [router]
  );

  const fetchBroksum = useCallback(
    async (opts?: { forceRefresh?: boolean }) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      const mySeq = ++reqSeqRef.current;

      setLoading(true);
      setErrorMsg(null);
      setErrorKind(null);
      try {
        const qs = new URLSearchParams();
        const flowParam =
          flowFilter === "AKUMULASI"
            ? "accumulation"
            : flowFilter === "DISTRIBUSI"
            ? "distribution"
            : "all";
        if (mode === "ticker") {
          qs.set("mode", "ticker");
          qs.set("ticker", activeTicker);
          qs.set("investor", investor);
          qs.set("flow", flowParam);
          qs.set("bandar", "1");
        } else if (selectedBroker) {
          qs.set("mode", "broker");
          qs.set("broker", selectedBroker);
          qs.set("investor", investor);
          qs.set("flow", flowParam);
          qs.set("limit", "50");
        } else {
          qs.set("mode", "brokers");
          qs.set("investor", investor);
          qs.set("flow", flowParam);
          qs.set("limit", "60");
        }
        if (fromDate || toDate) {
          if (fromDate) qs.set("from", fromDate);
          if (toDate) qs.set("to", toDate);
        } else {
          qs.set("period", period);
        }
        if (opts?.forceRefresh) {
          qs.set("refresh", "1");
        }

        const supabase = getSupabaseBrowserClient();
        const token = supabase
          ? (await supabase.auth.getSession()).data.session?.access_token
          : null;

        const resp = await fetch(`/api/idx/broksum?${qs.toString()}`, {
          headers: token ? { Authorization: `Bearer ${token}` } : undefined,
          signal: controller.signal,
        });
        if (mySeq !== reqSeqRef.current) return;

        setCacheHeader(resp.headers.get("X-IDX-Cache"));
        const body = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
        if (mySeq !== reqSeqRef.current) return;

        if (!resp.ok) {
          const msg =
            typeof body.message === "string"
              ? body.message
              : `Provider IDX mengembalikan status HTTP ${resp.status}.`;
          const kind =
            typeof body.error_kind === "string"
              ? body.error_kind
              : resp.status === 429
              ? "rate_limited"
              : resp.status === 401 || resp.status === 403
              ? "auth_error"
              : resp.status === 502 || resp.status === 503 || resp.status === 504
              ? "upstream_error"
              : "sidecar_down";
          // Non-destructive error: keep any previously loaded snapshot intact on screen
          setErrorKind(kind);
          setErrorMsg(msg);
          return;
        }

        if (mode === "ticker") {
          setTickerData(body as unknown as TickerBroksumResponse);
        } else if (selectedBroker) {
          setBrokerData(body as unknown as BrokerStocksResponse);
        } else {
          setLeaderboardData(body as unknown as BrokersLeaderboardResponse);
        }
      } catch (err) {
        if (controller.signal.aborted || mySeq !== reqSeqRef.current) return;
        setErrorKind("sidecar_down");
        setErrorMsg(
          err instanceof Error
            ? err.message
            : "Gagal menghubungi gateway /api/idx/broksum."
        );
      } finally {
        if (mySeq === reqSeqRef.current) {
          setLoading(false);
        }
      }
    },
    [mode, activeTicker, selectedBroker, investor, flowFilter, period, fromDate, toDate]
  );

  useEffect(() => {
    saveIdxReturnHref(currentBroksumHref);
    void fetchBroksum();
    return () => {
      abortRef.current?.abort();
    };
  }, [fetchBroksum, currentBroksumHref]);

  const handleSubmitSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (mode === "ticker") {
      const cleaned = tickerInput.trim().toUpperCase().replace(/\.JK$/i, "");
      if (!/^[A-Z]{4}$/.test(cleaned)) {
        setErrorKind("validation_error");
        setErrorMsg("Kode emiten IDX harus tepat 4 huruf A-Z (contoh: BBCA, DSSA, KETR).");
        return;
      }
      setTickerInput(cleaned);
      setActiveTicker(cleaned);
      syncUrl("ticker", cleaned, selectedBroker);
      return;
    }

    const cleaned = brokerSearchInput.trim().toUpperCase();
    if (!cleaned) {
      // Clear search & return to All Brokers Leaderboard
      setSelectedBroker(null);
      setErrorMsg(null);
      syncUrl("broker", activeTicker, null);
      return;
    }
    if (/^[A-Z]{2}$/.test(cleaned)) {
      // Exact 2-letter BEI broker code -> drill down directly to that broker's stock breakdown
      setBrokerSearchInput(cleaned);
      setSelectedBroker(cleaned);
      setFlowFilter("ALL");
      setErrorMsg(null);
      syncUrl("broker", activeTicker, cleaned);
      return;
    }
    // Otherwise keep filtering the leaderboard live by name/keyword
    if (selectedBroker) {
      setSelectedBroker(null);
      syncUrl("broker", activeTicker, null);
    }
  };

  const switchMode = (nextMode: BroksumTab) => {
    setMode(nextMode);
    setFlowFilter("ALL");
    setErrorMsg(null);
    setErrorKind(null);
    if (nextMode === "broker") {
      // Opening "Broker" tab defaults to All Brokers Leaderboard unless already viewing one
      syncUrl("broker", activeTicker, selectedBroker);
    } else {
      syncUrl("ticker", activeTicker, selectedBroker);
    }
  };

  const openBrokerLeaderboard = () => {
    setSelectedBroker(null);
    setBrokerSearchInput("");
    setFlowFilter("ALL");
    setErrorMsg(null);
    setErrorKind(null);
    setMode("broker");
    syncUrl("broker", activeTicker, null);
  };

  const jumpToBroker = (code: string) => {
    const clean = code.trim().toUpperCase();
    if (!/^[A-Z]{2}$/.test(clean)) return;
    setBrokerSearchInput(clean);
    setSelectedBroker(clean);
    setMode("broker");
    setFlowFilter("ALL");
    setErrorMsg(null);
    setErrorKind(null);
    syncUrl("broker", activeTicker, clean);
  };

  const jumpToTicker = (sym: string) => {
    const clean = sym.trim().toUpperCase().replace(/\.JK$/i, "");
    if (!/^[A-Z]{4}$/.test(clean)) return;
    setTickerInput(clean);
    setActiveTicker(clean);
    setMode("ticker");
    setFlowFilter("ALL");
    setErrorMsg(null);
    setErrorKind(null);
    syncUrl("ticker", clean, selectedBroker);
  };

  // Filtered rows for Mode 1 (Per Saham)
  const tickerRows = useMemo<BrokerNetRow[]>(() => {
    const broksum = tickerData?.broksum;
    if (!broksum) return [];
    let rows = broksum.brokers_net ?? [];
    if (rows.length === 0 && ((broksum.buyers?.length ?? 0) > 0 || (broksum.sellers?.length ?? 0) > 0)) {
      const byCode = new Map<string, BrokerNetRow>();
      for (const b of broksum.buyers ?? []) {
        byCode.set(b.code, {
          code: b.code,
          name: b.name,
          kind: b.kind,
          buy_lots: b.lots,
          buy_value: b.value,
          buy_avg: b.average_price,
          sell_lots: 0,
          sell_value: 0,
          sell_avg: null,
          net_lots: b.lots,
          net_value: b.value,
          avg_price: b.average_price,
          status: "AKUMULASI",
        });
      }
      for (const s of broksum.sellers ?? []) {
        const prev = byCode.get(s.code);
        if (prev) {
          prev.sell_lots += s.lots;
          prev.sell_value += s.value;
          prev.sell_avg = s.average_price;
          prev.net_lots = prev.buy_lots - prev.sell_lots;
          prev.net_value = prev.buy_value - prev.sell_value;
          prev.status = prev.net_value > 0 ? "AKUMULASI" : prev.net_value < 0 ? "DISTRIBUSI" : "NETRAL";
        } else {
          byCode.set(s.code, {
            code: s.code,
            name: s.name,
            kind: s.kind,
            buy_lots: 0,
            buy_value: 0,
            buy_avg: null,
            sell_lots: s.lots,
            sell_value: s.value,
            sell_avg: s.average_price,
            net_lots: -s.lots,
            net_value: -s.value,
            avg_price: s.average_price,
            status: "DISTRIBUSI",
          });
        }
      }
      rows = Array.from(byCode.values()).sort((a, b) => Math.abs(b.net_value) - Math.abs(a.net_value));
    }
    if (flowFilter === "ALL") return rows;
    return rows.filter((r) => r.status === flowFilter);
  }, [tickerData, flowFilter]);

  // Filtered rows for Mode 2a (Broker Leaderboard)
  const leaderboardRows = useMemo<BrokerLeaderboardRow[]>(() => {
    const rows = leaderboardData?.brokers ?? [];
    const q = brokerSearchInput.trim().toLowerCase();
    return rows.filter((row) => {
      if (flowFilter !== "ALL" && row.status !== flowFilter) return false;
      if (q) {
        const codeMatch = row.code.toLowerCase().includes(q);
        const nameMatch = (row.name ?? "").toLowerCase().includes(q);
        const tickerMatch =
          (row.top_buy_tickers ?? []).some((t) => t.toLowerCase().includes(q)) ||
          (row.top_sell_tickers ?? []).some((t) => t.toLowerCase().includes(q));
        if (!codeMatch && !nameMatch && !tickerMatch) return false;
      }
      return true;
    });
  }, [leaderboardData, flowFilter, brokerSearchInput]);

  // Summary metrics for Mode 2a (Broker Leaderboard)
  const leaderboardStats = useMemo(() => {
    const all = leaderboardData?.brokers ?? [];
    let topNetBuyer: BrokerLeaderboardRow | null = null;
    let topNetSeller: BrokerLeaderboardRow | null = null;
    let accumCount = 0;
    let distCount = 0;
    for (const row of all) {
      if (row.status === "AKUMULASI") accumCount += 1;
      else if (row.status === "DISTRIBUSI") distCount += 1;
      if (row.net_value > 0 && (!topNetBuyer || row.net_value > topNetBuyer.net_value)) {
        topNetBuyer = row;
      }
      if (row.net_value < 0 && (!topNetSeller || row.net_value < topNetSeller.net_value)) {
        topNetSeller = row;
      }
    }
    return { total: all.length, topNetBuyer, topNetSeller, accumCount, distCount };
  }, [leaderboardData]);

  // Filtered rows for Mode 2b (Single Broker Drill-down)
  const brokerStocks = useMemo<BrokerStockRow[]>(() => {
    const rows = brokerData?.stocks ?? [];
    if (flowFilter === "ALL") return rows;
    return rows.filter((r) => r.status === flowFilter);
  }, [brokerData, flowFilter]);

  const activeMeta =
    mode === "ticker" ? tickerData : selectedBroker ? brokerData : leaderboardData;
  const warnings = activeMeta?.warnings ?? [];
  const topBuyer = tickerData?.broksum?.buyers?.[0];
  const topSeller = tickerData?.broksum?.sellers?.[0];
  const conc = tickerData?.broksum?.concentration;
  const acc = tickerData?.accumulation_score;
  const sigBadge = fmtSignalLabel(acc?.signal);
  const isExactBrokerCodeInput = /^[A-Z]{2}$/.test(brokerSearchInput.trim().toUpperCase());

  return (
    <main className="mx-auto max-w-7xl space-y-4 px-3 py-4 text-xs md:px-4 md:py-6">
      {/* Header Hero */}
      <section className="flex flex-col gap-3 rounded-2xl border border-sky-500/30 bg-[#101726]/90 p-4 backdrop-blur-md md:flex-row md:items-center md:justify-between md:p-5">
        <div className="min-w-0 space-y-1">
          <div className="inline-flex items-center gap-2 text-sky-300">
            <Building2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="font-semibold uppercase tracking-wide">IDX Broker Summary &amp; Bandarmologi</span>
          </div>
          <h1 className="text-base font-bold tracking-tight text-slate-100 md:text-lg">
            Analisa Aliran Broker Saham BEI
          </h1>
          <p className="max-w-3xl text-xs leading-relaxed text-slate-400">
            Pantau akumulasi/distribusi broker per emiten maupun leaderboard aktivitas seluruh broker aktif BEI beserta drill-down portofolio sahamnya.
          </p>
        </div>

        {/* Mode Switcher */}
        <div
          className="grid grid-cols-2 gap-1 rounded-xl border border-slate-800 bg-slate-950/80 p-1 md:inline-flex"
          role="tablist"
          aria-label="Mode Analisa Broksum"
        >
          <button
            type="button"
            role="tab"
            aria-selected={mode === "ticker"}
            onClick={() => switchMode("ticker")}
            className={`whitespace-nowrap rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
              mode === "ticker"
                ? "bg-sky-500/20 text-sky-200 ring-1 ring-sky-500/40"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Per Saham (Ticker → Broker)
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "broker"}
            onClick={() => switchMode("broker")}
            className={`inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-lg px-4 py-2 text-xs font-semibold transition ${
              mode === "broker"
                ? "bg-sky-500/20 text-sky-200 ring-1 ring-sky-500/40"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Users className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Broker</span>
          </button>
        </div>
      </section>

      {/* Controls & Filters Panel */}
      <section className="space-y-3 rounded-2xl border border-slate-800 bg-[#101726]/80 p-3.5 md:p-4">
        <form onSubmit={handleSubmitSearch} className="space-y-3">
          {/* Row 1: Search Input + Primary Action Buttons */}
          <div className="flex flex-wrap items-end gap-2.5">
            {mode === "broker" && selectedBroker && (
              <button
                type="button"
                onClick={openBrokerLeaderboard}
                className="inline-flex h-[36px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 text-xs font-semibold text-sky-200 transition hover:bg-sky-500/25"
              >
                <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                Semua Broker
              </button>
            )}

            <div className="min-w-[220px] flex-1 space-y-1 sm:max-w-sm">
              <label htmlFor="idx-broksum-input" className="block text-[10px] font-medium uppercase tracking-wide text-slate-500">
                {mode === "ticker"
                  ? "Kode Emiten IDX (4 Huruf)"
                  : selectedBroker
                  ? "Ganti Kode Broker BEI (2 Huruf)"
                  : "Filter / Cari Kode atau Nama Broker"}
              </label>
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                <input
                  id="idx-broksum-input"
                  type="text"
                  maxLength={mode === "ticker" ? 7 : 32}
                  value={mode === "ticker" ? tickerInput : brokerSearchInput}
                  onChange={(e) =>
                    mode === "ticker"
                      ? setTickerInput(e.target.value.toUpperCase())
                      : setBrokerSearchInput(e.target.value)
                  }
                  placeholder={
                    mode === "ticker"
                      ? "Mis. BBCA, DSSA, KETR"
                      : "Filter YP, AK, ZP, Maybank, atau ketik 2 huruf + Enter"
                  }
                  className={`h-[36px] w-full rounded-lg border border-slate-700 bg-slate-900 pl-8 pr-8 text-xs text-slate-100 placeholder:normal-case placeholder:text-slate-500 focus:border-sky-500 focus:outline-none ${
                    mode === "ticker" ? "font-mono uppercase" : ""
                  }`}
                />
                {mode === "broker" && brokerSearchInput && (
                  <button
                    type="button"
                    onClick={() => {
                      setBrokerSearchInput("");
                      if (selectedBroker) openBrokerLeaderboard();
                    }}
                    aria-label="Hapus pencarian broker"
                    className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                )}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="submit"
                disabled={loading}
                className="inline-flex h-[36px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg bg-sky-500 px-3.5 text-xs font-semibold text-slate-950 transition hover:bg-sky-400 disabled:opacity-60"
              >
                {mode === "broker" && isExactBrokerCodeInput
                  ? `Detail ${brokerSearchInput.trim().toUpperCase()}`
                  : "Cari"}
              </button>
              {mode === "ticker" && (
                <>
                  <Link
                    href={buildIdxChartHref(activeTicker, currentBroksumHref)}
                    onClick={() => saveIdxReturnHref(currentBroksumHref)}
                    className="inline-flex h-[36px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border border-slate-700 bg-slate-900 px-3 text-xs font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200"
                  >
                    <LineChart className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
                    <span>Chart {activeTicker}</span>
                  </Link>
                  <Link
                    href={`/idx/compare?tickers=${encodeURIComponent(
                      activeTicker === "BBCA" ? "BBCA,BBRI,BMRI,DSSA" : `${activeTicker},BBCA,BBRI,BMRI`
                    )}`}
                    className="inline-flex h-[36px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border border-slate-700 bg-slate-900 px-3 text-xs font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200"
                    title={`Bandingkan ${activeTicker} dengan emiten IDX lain`}
                  >
                    <GitCompareArrows className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
                    <span>Compare</span>
                  </Link>
                </>
              )}
            </div>
          </div>

          {/* Row 2: Period, Date Range, Investor, Flow & Refresh */}
          <div className="flex flex-wrap items-end gap-3">
            {/* Period Presets */}
            <div className="space-y-1">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">Periode</div>
              <div className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5 font-mono">
                {(["1d", "1w", "1m", "3m"] as const).map((p) => (
                  <button
                    key={p}
                    type="button"
                    onClick={() => {
                      setPeriod(p);
                      setFromDate("");
                      setToDate("");
                    }}
                    className={`rounded-md px-2.5 py-1 text-[11px] font-medium uppercase transition ${
                      period === p && !fromDate && !toDate
                        ? "bg-sky-500/20 text-sky-200"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>

            {/* Custom Date Range */}
            <div className="flex flex-wrap items-end gap-2">
              <div className="space-y-1">
                <label htmlFor="broksum-from" className="block text-[10px] font-medium uppercase tracking-wide text-slate-500">
                  Dari Tanggal
                </label>
                <input
                  id="broksum-from"
                  type="date"
                  value={fromDate}
                  onChange={(e) => setFromDate(e.target.value)}
                  className="h-[34px] rounded-lg border border-slate-800 bg-slate-900 px-2.5 font-mono text-[11px] text-slate-200 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div className="space-y-1">
                <label htmlFor="broksum-to" className="block text-[10px] font-medium uppercase tracking-wide text-slate-500">
                  Sampai
                </label>
                <input
                  id="broksum-to"
                  type="date"
                  value={toDate}
                  onChange={(e) => setToDate(e.target.value)}
                  className="h-[34px] rounded-lg border border-slate-800 bg-slate-900 px-2.5 font-mono text-[11px] text-slate-200 focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>

            {/* Investor Filter (Semua / Asing / Domestik — aktif di Per Saham & Broker) */}
            <div className="space-y-1">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">Investor</div>
              <div className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5">
                {(
                  [
                    { id: "all", label: "Semua" },
                    { id: "foreign", label: "Asing" },
                    { id: "domestic", label: "Domestik" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setInvestor(opt.id)}
                    className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition ${
                      investor === opt.id
                        ? "bg-sky-500/20 text-sky-200"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Flow Filter */}
            <div className="space-y-1">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">Tipe Aliran</div>
              <div className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5">
                {(
                  [
                    { id: "ALL", label: "Semua" },
                    { id: "AKUMULASI", label: "Akumulasi" },
                    { id: "DISTRIBUSI", label: "Distribusi" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setFlowFilter(opt.id)}
                    className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition ${
                      flowFilter === opt.id
                        ? opt.id === "AKUMULASI"
                          ? "bg-emerald-500/20 text-emerald-200"
                          : opt.id === "DISTRIBUSI"
                          ? "bg-rose-500/20 text-rose-200"
                          : "bg-slate-700 text-slate-100"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            <button
              type="button"
              onClick={() => void fetchBroksum({ forceRefresh: true })}
              disabled={loading}
              className="inline-flex h-[34px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border border-slate-700 bg-slate-900 px-3 text-[11px] font-medium text-slate-200 transition hover:bg-slate-800 disabled:opacity-50"
              title="Paksa refresh dari gateway IDX"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin text-sky-400" : ""}`} aria-hidden="true" />
              Refresh
            </button>
          </div>
        </form>

        {/* Quick Picks */}
        <div className="flex flex-wrap items-center gap-1.5 border-t border-slate-800/80 pt-2.5">
          <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
            {mode === "ticker" ? "Emiten Populer:" : "Akses Cepat Broker:"}
          </span>
          {mode === "ticker" ? (
            POPULAR_TICKERS.map((sym) => (
              <button
                key={sym}
                type="button"
                onClick={() => jumpToTicker(sym)}
                className={`rounded-md border px-2 py-0.5 font-mono text-[11px] transition ${
                  activeTicker === sym
                    ? "border-sky-500/50 bg-sky-500/20 font-semibold text-sky-200"
                    : "border-slate-800 bg-slate-900/70 text-slate-400 hover:border-slate-700 hover:text-slate-200"
                }`}
              >
                {sym}
              </button>
            ))
          ) : (
            <>
              <button
                type="button"
                onClick={openBrokerLeaderboard}
                className={`rounded-md border px-2 py-0.5 text-[11px] font-medium transition ${
                  selectedBroker === null
                    ? "border-sky-500/50 bg-sky-500/20 font-semibold text-sky-200"
                    : "border-slate-800 bg-slate-900/70 text-slate-400 hover:border-slate-700 hover:text-slate-200"
                }`}
              >
                Semua Broker
              </button>
              {POPULAR_BROKERS.map((b) => (
                <button
                  key={b.code}
                  type="button"
                  onClick={() => jumpToBroker(b.code)}
                  className={`rounded-md border px-2 py-0.5 font-mono text-[11px] transition ${
                    selectedBroker === b.code
                      ? "border-sky-500/50 bg-sky-500/20 font-semibold text-sky-200"
                      : "border-slate-800 bg-slate-900/70 text-slate-400 hover:border-slate-700 hover:text-slate-200"
                  }`}
                >
                  {b.label}
                </button>
              ))}
            </>
          )}
        </div>
      </section>

      {/* Source Provenance & Fallback Banner */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800/80 bg-slate-950/60 px-3.5 py-2 text-[11px] text-slate-400">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 text-slate-300">
            <Clock className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
            As of: <strong className="font-mono text-slate-100">{fmtAsOf(activeMeta?.as_of)}</strong>
          </span>
          <span className="inline-flex items-center gap-1 rounded border border-slate-800 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-300">
            <Database className="h-3 w-3 text-slate-400" aria-hidden="true" />
            Sumber: {activeMeta?.source_provider ?? "—"}
          </span>
          {(activeMeta?.cached || cacheHeader === "HIT" || cacheHeader === "SUPABASE-FRESH" || cacheHeader === "STALE-SUPABASE") && (
            <span className="rounded border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-[10px] text-sky-300">
              {activeMeta?.stale || cacheHeader === "STALE-SUPABASE" || cacheHeader === "STALE-MEMORY"
                ? "Stale Cache Fallback"
                : cacheHeader === "SUPABASE-FRESH"
                ? "Snapshot Ter-cache"
                : "Cached"}
            </span>
          )}
        </div>
        <span className="font-mono text-[10px] text-slate-500">
          Gateway: /api/idx/broksum (
          {mode === "ticker"
            ? activeTicker
            : selectedBroker
            ? `Broker ${selectedBroker}`
            : "Semua Broker"}
          )
        </span>
      </div>

      {/* Resilient Categorized Error / Stale Banner (Non-destructive: preserves last snapshot!) */}
      {(errorMsg || activeMeta?.stale || warnings.length > 0) && (() => {
        const badgeInfo =
          errorKind === "auth_error"
            ? { label: "Sesi / Auth (401/403)", tone: "border-rose-500/40 bg-rose-500/10 text-rose-200" }
            : errorKind === "rate_limited"
            ? { label: "Rate Limit (429)", tone: "border-amber-500/40 bg-amber-500/10 text-amber-200" }
            : errorKind === "upstream_error"
            ? { label: "Upstream Provider Gangguan (502/503)", tone: "border-amber-500/45 bg-amber-500/10 text-amber-200" }
            : errorKind === "validation_error"
            ? { label: "Input Tidak Valid", tone: "border-amber-500/40 bg-amber-500/10 text-amber-200" }
            : errorKind === "sidecar_down"
            ? { label: "Sidecar / Upstream Offline", tone: "border-rose-500/40 bg-rose-500/10 text-rose-200" }
            : activeMeta?.stale
            ? { label: "Stale Cache Fallback", tone: "border-amber-500/40 bg-amber-500/10 text-amber-200" }
            : { label: "Catatan Sumber Data", tone: "border-sky-500/35 bg-sky-500/10 text-sky-200" };
        const isIpot502 = Boolean(
          errorMsg && (errorMsg.includes("502") || errorMsg.includes("503") || errorMsg.includes("IPOT"))
        );
        return (
          <div
            role="status"
            className={`flex flex-wrap items-start justify-between gap-3 rounded-xl border p-3 text-xs ${badgeInfo.tone}`}
          >
            <div className="flex min-w-0 items-start gap-2.5">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded border border-current/30 bg-black/20 px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase">
                    {badgeInfo.label}
                  </span>
                  {activeMeta?.as_of && (
                    <span className="font-mono text-[10px] opacity-85">
                      Snapshot terakhir: {fmtAsOf(activeMeta.as_of)}
                    </span>
                  )}
                </div>
                {errorMsg && <div className="font-semibold">{errorMsg}</div>}
                {isIpot502 && (
                  <div className="text-[11px] opacity-90">
                    Provider publik IndoPremier sedang gangguan 502/503. Data terakhir yang masih tersimpan tetap dipertahankan di bawah. Pastikan container <code className="rounded bg-black/30 px-1">idx-sidecar</code> (sesi Stockbit) berjalan agar snapshot ter-update otomatis tanpa bergantung pada IPOT.
                  </div>
                )}
                {activeMeta?.fallback_reason && (
                  <div className="text-[11px] opacity-90">
                    Fallback aktif: {activeMeta.fallback_reason}
                  </div>
                )}
                {warnings.slice(0, 3).map((w, i) => (
                  <div key={i} className="text-[11px] opacity-85">
                    • {w}
                  </div>
                ))}
              </div>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              {mode === "broker" && selectedBroker && errorMsg && (
                <button
                  type="button"
                  onClick={openBrokerLeaderboard}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-current/35 bg-black/20 px-3 py-1.5 text-[11px] font-semibold transition hover:bg-black/35"
                >
                  <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                  Kembali ke Semua Broker
                </button>
              )}
              {(errorMsg || activeMeta?.stale) && (
                <button
                  type="button"
                  onClick={() => void fetchBroksum({ forceRefresh: true })}
                  disabled={loading}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-current/35 bg-black/25 px-3 py-1.5 text-[11px] font-semibold transition hover:bg-black/40 disabled:opacity-50"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
                  Coba Lagi
                </button>
              )}
            </div>
          </div>
        );
      })()}

      {/* MODE 1: PER SAHAM (Ticker -> Broker) */}
      {mode === "ticker" && (
        <section className="space-y-4">
          {/* Summary Metric Cards */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {/* Card 1: Total Value / Lot / Foreign Net */}
            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 tabular-nums">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
                Total Transaksi &amp; Foreign Net ({activeTicker})
              </div>
              <div className="mt-1 font-mono text-base font-bold text-slate-100">
                {fmtIdrCompact(tickerData?.broksum?.total_value)}
              </div>
              <div className="mt-1 flex items-center justify-between text-[11px] text-slate-400">
                <span>Lot: {fmtLot(tickerData?.broksum?.total_lots)}</span>
                <span
                  className={
                    (tickerData?.broksum?.foreign_net_value ?? 0) >= 0
                      ? "font-mono font-semibold text-emerald-300"
                      : "font-mono font-semibold text-rose-300"
                  }
                >
                  Asing: {fmtSignedIdr(tickerData?.broksum?.foreign_net_value)}
                </span>
              </div>
            </div>

            {/* Card 2: Top Buyer vs Top Seller */}
            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 tabular-nums">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
                Top Buyer vs Top Seller
              </div>
              <div className="mt-1.5 space-y-1 text-[11px]">
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1 font-mono font-semibold text-emerald-300">
                    <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                    {topBuyer ? (
                      <button type="button" onClick={() => jumpToBroker(topBuyer.code)} className="hover:underline">
                        {topBuyer.code}
                      </button>
                    ) : (
                      "—"
                    )}
                  </span>
                  <span className="font-mono text-slate-200">{fmtIdrCompact(topBuyer?.value)}</span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1 font-mono font-semibold text-rose-300">
                    <ArrowDownRight className="h-3.5 w-3.5" aria-hidden="true" />
                    {topSeller ? (
                      <button type="button" onClick={() => jumpToBroker(topSeller.code)} className="hover:underline">
                        {topSeller.code}
                      </button>
                    ) : (
                      "—"
                    )}
                  </span>
                  <span className="font-mono text-slate-200">{fmtIdrCompact(topSeller?.value)}</span>
                </div>
              </div>
            </div>

            {/* Card 3: Broker Concentration Top 1/3/5 */}
            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 tabular-nums">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
                Konsentrasi Broker (Buy / Sell)
              </div>
              <div className="mt-1.5 grid grid-cols-3 gap-1.5 text-center font-mono text-[11px]">
                <div className="rounded-lg bg-slate-900/80 p-1.5">
                  <div className="text-[9px] text-slate-500">Top 1</div>
                  <div className="font-semibold text-emerald-300">{fmtPct(conc?.top1_buy_pct)}</div>
                  <div className="text-[10px] text-rose-300">{fmtPct(conc?.top1_sell_pct)}</div>
                </div>
                <div className="rounded-lg bg-slate-900/80 p-1.5">
                  <div className="text-[9px] text-slate-500">Top 3</div>
                  <div className="font-semibold text-emerald-300">{fmtPct(conc?.top3_buy_pct)}</div>
                  <div className="text-[10px] text-rose-300">{fmtPct(conc?.top3_sell_pct)}</div>
                </div>
                <div className="rounded-lg bg-slate-900/80 p-1.5">
                  <div className="text-[9px] text-slate-500">Top 5</div>
                  <div className="font-semibold text-emerald-300">{fmtPct(conc?.top5_buy_pct)}</div>
                  <div className="text-[10px] text-rose-300">{fmtPct(conc?.top5_sell_pct)}</div>
                </div>
              </div>
            </div>

            {/* Card 4: Bandar / Accumulation Indication */}
            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 tabular-nums">
              <div className="flex items-center justify-between text-[10px] font-medium uppercase tracking-wide text-slate-500">
                <span>Indikasi Bandar (Top 5)</span>
                {acc?.score != null && (
                  <span className="font-mono font-bold text-sky-300">Skor {acc.score}/100</span>
                )}
              </div>
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                <span className={`rounded-md border px-2 py-0.5 font-mono text-[11px] font-semibold ${sigBadge.cls}`}>
                  {sigBadge.label}
                </span>
                {acc?.phase && (
                  <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                    {acc.phase.replace(/_/g, " ")}
                  </span>
                )}
              </div>
              <div className="mt-1.5 flex items-center justify-between font-mono text-[11px] text-slate-400">
                <span>Net: {fmtSignedIdr(acc?.net_value)}</span>
                <span>Avg: {fmtPriceIdr(acc?.bandar_average)}</span>
              </div>
            </div>
          </div>

          {/* Breakdown Table */}
          <div className="overflow-x-auto rounded-2xl border border-slate-800 bg-[#121826]">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-4 py-3">
              <div className="font-semibold text-slate-100">
                Breakdown Broker — <span className="font-mono text-sky-300">{activeTicker}</span>{" "}
                {tickerData?.broksum?.name ? <span className="font-normal text-slate-400">({tickerData.broksum.name})</span> : null}
              </div>
              <span className="font-mono text-[11px] text-slate-400">
                {tickerData?.broksum?.from && tickerData?.broksum?.to
                  ? `Sesi: ${tickerData.broksum.from} s/d ${tickerData.broksum.to}`
                  : `${tickerRows.length} broker tampil`}
              </span>
            </div>

            {loading && tickerRows.length === 0 ? (
              <div className="p-8 text-center text-slate-400">Memuat data broksum {activeTicker}...</div>
            ) : tickerRows.length === 0 ? (
              <div className="p-8 text-center text-slate-400">
                Belum ada data breakdown broker untuk {activeTicker} dengan filter aktif.
              </div>
            ) : (
              <table className="w-full text-left tabular-nums">
                <thead className="border-b border-slate-800 bg-slate-950/50 text-[11px] text-slate-400">
                  <tr>
                    <th className="px-3.5 py-2.5">Broker</th>
                    <th className="px-3.5 py-2.5">Tipe</th>
                    <th className="px-3.5 py-2.5 text-right">Buy Lot</th>
                    <th className="px-3.5 py-2.5 text-right">Buy Nilai</th>
                    <th className="px-3.5 py-2.5 text-right">Sell Lot</th>
                    <th className="px-3.5 py-2.5 text-right">Sell Nilai</th>
                    <th className="px-3.5 py-2.5 text-right">Avg Price</th>
                    <th className="px-3.5 py-2.5 text-right">Net Flow</th>
                    <th className="px-3.5 py-2.5 text-right">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {tickerRows.map((row) => {
                    const kind = fmtKindBadge(row.kind);
                    const isPos = row.net_value > 0;
                    const isNeg = row.net_value < 0;
                    return (
                      <tr key={row.code} className="hover:bg-slate-800/35">
                        <td className="px-3.5 py-2.5">
                          <button
                            type="button"
                            onClick={() => jumpToBroker(row.code)}
                            className="text-left group"
                            title={`Lihat daftar saham broker ${row.code}`}
                          >
                            <div className="font-mono font-bold text-sky-300 group-hover:underline">{row.code}</div>
                            {row.name && <div className="max-w-[200px] truncate text-[10px] text-slate-400">{row.name}</div>}
                          </button>
                        </td>
                        <td className="px-3.5 py-2.5">
                          <span className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${kind.cls}`}>
                            {kind.label}
                          </span>
                        </td>
                        <td className="px-3.5 py-2.5 text-right font-mono text-emerald-300/90">
                          {row.buy_lots > 0 ? fmtLot(row.buy_lots) : "—"}
                        </td>
                        <td className="px-3.5 py-2.5 text-right font-mono text-slate-200">
                          {row.buy_value > 0 ? fmtIdrCompact(row.buy_value) : "—"}
                        </td>
                        <td className="px-3.5 py-2.5 text-right font-mono text-rose-300/90">
                          {row.sell_lots > 0 ? fmtLot(row.sell_lots) : "—"}
                        </td>
                        <td className="px-3.5 py-2.5 text-right font-mono text-slate-200">
                          {row.sell_value > 0 ? fmtIdrCompact(row.sell_value) : "—"}
                        </td>
                        <td className="px-3.5 py-2.5 text-right font-mono text-slate-300">
                          {fmtPriceIdr(row.avg_price ?? row.buy_avg ?? row.sell_avg)}
                        </td>
                        <td
                          className={`px-3.5 py-2.5 text-right font-mono font-semibold ${
                            isPos ? "text-emerald-300" : isNeg ? "text-rose-300" : "text-slate-400"
                          }`}
                        >
                          <div>{fmtSignedIdr(row.net_value)}</div>
                          <div className="text-[10px] opacity-80">{fmtLot(row.net_lots)} lot</div>
                        </td>
                        <td className="px-3.5 py-2.5 text-right">
                          <span
                            className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[10px] font-semibold ${
                              row.status === "AKUMULASI"
                                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                                : row.status === "DISTRIBUSI"
                                ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
                                : "border-slate-700 bg-slate-800 text-slate-300"
                            }`}
                          >
                            {row.status === "AKUMULASI" ? (
                              <TrendingUp className="h-3 w-3" aria-hidden="true" />
                            ) : row.status === "DISTRIBUSI" ? (
                              <TrendingDown className="h-3 w-3" aria-hidden="true" />
                            ) : null}
                            {row.status}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        </section>
      )}

      {/* MODE 2A: BROKER LEADERBOARD (Default saat klik tab "Broker") */}
      {mode === "broker" && !selectedBroker && (
        <section className="space-y-4">
          {/* KPI Summary Strip */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 tabular-nums">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
                Broker Aktif Terpantau
              </div>
              <div className="mt-1 font-mono text-base font-bold text-slate-100">
                {leaderboardData?.meta?.total_brokers ?? leaderboardStats.total} Broker
              </div>
              <div className="mt-1 text-[11px] text-slate-400">
                {leaderboardData?.meta?.scanned_stocks
                  ? `Agregasi dari ${leaderboardData.meta.scanned_stocks} emiten likuid`
                  : "Peringkat bursa BEI (sesi terakhir)"}
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 tabular-nums">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
                Top Net Buyer (Akumulasi)
              </div>
              <div className="mt-1 flex items-center justify-between gap-2">
                {leaderboardStats.topNetBuyer ? (
                  <button
                    type="button"
                    onClick={() => jumpToBroker(leaderboardStats.topNetBuyer!.code)}
                    className="inline-flex items-center gap-1 font-mono text-base font-bold text-emerald-300 hover:underline"
                  >
                    <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
                    {leaderboardStats.topNetBuyer.code}
                  </button>
                ) : (
                  <span className="font-mono text-base font-bold text-slate-500">—</span>
                )}
                <span className="font-mono text-xs font-semibold text-emerald-300">
                  {fmtSignedIdr(leaderboardStats.topNetBuyer?.net_value)}
                </span>
              </div>
              <div className="mt-1 truncate text-[11px] text-slate-400">
                {leaderboardStats.topNetBuyer?.name ?? "Klik baris broker untuk detail saham"}
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 tabular-nums">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
                Top Net Seller (Distribusi)
              </div>
              <div className="mt-1 flex items-center justify-between gap-2">
                {leaderboardStats.topNetSeller ? (
                  <button
                    type="button"
                    onClick={() => jumpToBroker(leaderboardStats.topNetSeller!.code)}
                    className="inline-flex items-center gap-1 font-mono text-base font-bold text-rose-300 hover:underline"
                  >
                    <ArrowDownRight className="h-4 w-4" aria-hidden="true" />
                    {leaderboardStats.topNetSeller.code}
                  </button>
                ) : (
                  <span className="font-mono text-base font-bold text-slate-500">—</span>
                )}
                <span className="font-mono text-xs font-semibold text-rose-300">
                  {fmtSignedIdr(leaderboardStats.topNetSeller?.net_value)}
                </span>
              </div>
              <div className="mt-1 truncate text-[11px] text-slate-400">
                {leaderboardStats.topNetSeller?.name ?? "Klik baris broker untuk detail saham"}
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 tabular-nums">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
                Sebaran Aliran &amp; Periode
              </div>
              <div className="mt-1.5 flex items-center gap-2 font-mono text-xs font-semibold">
                <span className="rounded border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-emerald-300">
                  Akum: {leaderboardStats.accumCount}
                </span>
                <span className="rounded border border-rose-500/35 bg-rose-500/15 px-2 py-0.5 text-rose-300">
                  Dist: {leaderboardStats.distCount}
                </span>
              </div>
              <div className="mt-1.5 text-[11px] text-slate-400">
                {leaderboardData?.meta?.from && leaderboardData?.meta?.to
                  ? `${leaderboardData.meta.from} s/d ${leaderboardData.meta.to}`
                  : `Periode ${period.toUpperCase()}`}
              </div>
            </div>
          </div>

          {/* Leaderboard Aktivitas Broker Table */}
          <div className="overflow-x-auto rounded-2xl border border-slate-800 bg-[#121826]">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-4 py-3">
              <div>
                <div className="font-semibold text-slate-100">
                  Leaderboard Aktivitas Broker BEI
                </div>
                <div className="text-[11px] text-slate-400">
                  Diurutkan dari total nilai transaksi terbesar. Klik baris broker untuk melihat daftar saham yang diakumulasi/didistribusi.
                </div>
              </div>
              <div className="flex items-center gap-2 font-mono text-[11px] text-slate-400">
                {loading && leaderboardRows.length > 0 && (
                  <span className="text-sky-300">Memperbarui...</span>
                )}
                <span>{leaderboardRows.length} broker tampil</span>
              </div>
            </div>

            {loading && leaderboardRows.length === 0 ? (
              <div className="p-8 text-center text-slate-400">
                Memuat leaderboard aktivitas broker BEI...
              </div>
            ) : leaderboardRows.length === 0 ? (
              <div className="space-y-2 p-8 text-center text-slate-400">
                <div>
                  Belum ada broker yang cocok dengan filter aktif
                  {brokerSearchInput.trim() ? ` ("${brokerSearchInput.trim()}")` : ""}.
                </div>
                {(brokerSearchInput.trim() || flowFilter !== "ALL") && (
                  <button
                    type="button"
                    onClick={() => {
                      setBrokerSearchInput("");
                      setFlowFilter("ALL");
                    }}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-[11px] font-medium text-slate-200 hover:border-sky-500/50 hover:text-sky-200"
                  >
                    Reset Filter Broker
                  </button>
                )}
              </div>
            ) : (
              <table className="w-full text-left tabular-nums">
                <thead className="border-b border-slate-800 bg-slate-950/50 text-[11px] text-slate-400">
                  <tr>
                    <th className="w-10 px-3 py-2.5 text-center">#</th>
                    <th className="px-3.5 py-2.5">Broker</th>
                    <th className="px-3.5 py-2.5">Tipe</th>
                    <th className="px-3.5 py-2.5 text-right">Total Nilai &amp; Lot</th>
                    <th className="px-3.5 py-2.5 text-right">Beli / Jual</th>
                    <th className="px-3.5 py-2.5 text-right">Net Flow</th>
                    <th className="px-3.5 py-2.5">Emiten Aktif</th>
                    <th className="px-3.5 py-2.5 text-right">Status</th>
                    <th className="px-3.5 py-2.5 text-right">Aksi</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {leaderboardRows.map((row) => {
                    const kind = fmtKindBadge(row.kind);
                    const isPos = row.net_value > 0;
                    const isNeg = row.net_value < 0;
                    return (
                      <tr
                        key={row.code}
                        onClick={() => jumpToBroker(row.code)}
                        className="cursor-pointer transition hover:bg-slate-800/45"
                      >
                        <td className="px-3 py-2.5 text-center font-mono text-[11px] text-slate-500">
                          {row.rank}
                        </td>
                        <td className="px-3.5 py-2.5">
                          <div className="font-mono font-bold text-sky-300">{row.code}</div>
                          {row.name && (
                            <div className="max-w-[220px] truncate text-[10px] text-slate-400">
                              {row.name}
                            </div>
                          )}
                        </td>
                        <td className="px-3.5 py-2.5">
                          <span className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${kind.cls}`}>
                            {kind.label}
                          </span>
                        </td>
                        <td className="px-3.5 py-2.5 text-right font-mono">
                          <div className="font-semibold text-slate-100">{fmtIdrCompact(row.total_value)}</div>
                          <div className="text-[10px] text-slate-400">
                            {row.total_lots && row.total_lots > 0
                              ? `${fmtLot(row.total_lots)} lot`
                              : row.frequency
                              ? `${Math.round(row.frequency).toLocaleString("id-ID")} frek`
                              : "—"}
                          </div>
                        </td>
                        <td className="px-3.5 py-2.5 text-right font-mono text-[10px]">
                          <div className="text-emerald-300/90">B: {fmtIdrCompact(row.buy_value)}</div>
                          <div className="text-rose-300/90">S: {fmtIdrCompact(row.sell_value)}</div>
                        </td>
                        <td
                          className={`px-3.5 py-2.5 text-right font-mono font-semibold ${
                            isPos ? "text-emerald-300" : isNeg ? "text-rose-300" : "text-slate-400"
                          }`}
                        >
                          <div>{fmtSignedIdr(row.net_value)}</div>
                          {row.net_lots != null && row.net_lots !== 0 && (
                            <div className="text-[10px] opacity-80">{fmtLot(row.net_lots)} lot</div>
                          )}
                        </td>
                        <td className="px-3.5 py-2.5">
                          <div className="flex flex-wrap items-center gap-1">
                            {row.active_stocks != null && (
                              <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-200">
                                {row.active_stocks} saham
                              </span>
                            )}
                            {(row.top_buy_tickers ?? []).slice(0, 2).map((sym) => (
                              <button
                                key={`b-${row.code}-${sym}`}
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  jumpToTicker(sym);
                                }}
                                className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300 hover:bg-emerald-500/20"
                                title={`Buka broksum ${sym}`}
                              >
                                +{sym}
                              </button>
                            ))}
                            {(row.top_sell_tickers ?? []).slice(0, 2).map((sym) => (
                              <button
                                key={`s-${row.code}-${sym}`}
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  jumpToTicker(sym);
                                }}
                                className="rounded border border-rose-500/30 bg-rose-500/10 px-1.5 py-0.5 font-mono text-[10px] text-rose-300 hover:bg-rose-500/20"
                                title={`Buka broksum ${sym}`}
                              >
                                -{sym}
                              </button>
                            ))}
                          </div>
                        </td>
                        <td className="px-3.5 py-2.5 text-right">
                          <span
                            className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[10px] font-semibold ${
                              row.status === "AKUMULASI"
                                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                                : row.status === "DISTRIBUSI"
                                ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
                                : "border-slate-700 bg-slate-800 text-slate-300"
                            }`}
                          >
                            {row.status === "AKUMULASI" ? (
                              <TrendingUp className="h-3 w-3" aria-hidden="true" />
                            ) : row.status === "DISTRIBUSI" ? (
                              <TrendingDown className="h-3 w-3" aria-hidden="true" />
                            ) : null}
                            {row.status}
                          </span>
                        </td>
                        <td className="px-3.5 py-2.5 text-right">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              jumpToBroker(row.code);
                            }}
                            className="inline-flex items-center gap-1 whitespace-nowrap rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200"
                          >
                            Detail
                            <ArrowRight className="h-3 w-3 text-sky-400" aria-hidden="true" />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        </section>
      )}

      {/* MODE 2B: DETAIL BROKER DRILL-DOWN (Broker -> Daftar Saham) */}
      {mode === "broker" && selectedBroker && (
        <section className="space-y-4">
          {/* Drill-down Context Breadcrumb */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-sky-500/30 bg-sky-500/10 px-3.5 py-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={openBrokerLeaderboard}
                className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-slate-950/70 px-2.5 py-1 text-[11px] font-semibold text-sky-200 transition hover:bg-slate-900"
              >
                <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                Kembali ke Semua Broker
              </button>
              <span className="text-slate-400">/</span>
              <span className="font-mono text-xs font-bold text-sky-200">{selectedBroker}</span>
              {brokerData?.broker?.name && (
                <span className="text-xs text-slate-300">• {brokerData.broker.name}</span>
              )}
            </div>
            <span className="font-mono text-[11px] text-sky-300/80">
              Detail Saham Diakumulasi / Didistribusi
            </span>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">Broker Aktif</div>
              <div className="mt-1 font-mono text-base font-bold text-sky-300">
                {brokerData?.broker?.code ?? selectedBroker}
              </div>
              <div className="truncate text-[11px] text-slate-400">
                {brokerData?.broker?.name ?? "Anggota Bursa BEI"}
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 tabular-nums">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">Total Beli</div>
              <div className="mt-1 font-mono text-base font-bold text-emerald-300">
                {fmtIdrCompact(brokerData?.broker?.bought_value)}
              </div>
              <div className="text-[11px] text-slate-400">
                Dari {brokerData?.broker?.checked ?? "—"} emiten terpantau
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 tabular-nums">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">Total Jual</div>
              <div className="mt-1 font-mono text-base font-bold text-rose-300">
                {fmtIdrCompact(brokerData?.broker?.sold_value)}
              </div>
              <div className="text-[11px] text-slate-400">
                Cakupan {brokerData?.broker?.scanned ?? "—"} saham likuid
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-[#121826] p-3.5 tabular-nums">
              <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">Net Flow Broker</div>
              <div
                className={`mt-1 font-mono text-base font-bold ${
                  (brokerData?.broker?.net_value ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"
                }`}
              >
                {fmtSignedIdr(brokerData?.broker?.net_value)}
              </div>
              <div className="text-[11px] text-slate-400">
                {brokerData?.broker?.from && brokerData?.broker?.to
                  ? `${brokerData.broker.from} s/d ${brokerData.broker.to}`
                  : `Periode ${period.toUpperCase()}`}
              </div>
            </div>
          </div>

          <div className="overflow-x-auto rounded-2xl border border-slate-800 bg-[#121826]">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-4 py-3">
              <div className="font-semibold text-slate-100">
                Daftar Saham Diakumulasi / Didistribusi Broker{" "}
                <span className="font-mono text-sky-300">{selectedBroker}</span>
              </div>
              <div className="flex items-center gap-2 font-mono text-[11px] text-slate-400">
                {loading && brokerStocks.length > 0 && (
                  <span className="text-sky-300">Memperbarui...</span>
                )}
                <span>{brokerStocks.length} saham cocok</span>
              </div>
            </div>

            {loading && brokerStocks.length === 0 ? (
              <div className="p-8 text-center text-slate-400">
                Memuat portofolio saham broker {selectedBroker}...
              </div>
            ) : brokerStocks.length === 0 ? (
              <div className="space-y-2 p-8 text-center text-slate-400">
                <div>
                  Belum ada daftar saham untuk broker {selectedBroker} dengan filter aktif.
                </div>
                <button
                  type="button"
                  onClick={openBrokerLeaderboard}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-[11px] font-medium text-slate-200 hover:border-sky-500/50 hover:text-sky-200"
                >
                  <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                  Kembali ke Leaderboard Broker
                </button>
              </div>
            ) : (
              <table className="w-full text-left tabular-nums">
                <thead className="border-b border-slate-800 bg-slate-950/50 text-[11px] text-slate-400">
                  <tr>
                    <th className="px-3.5 py-2.5">Emiten</th>
                    <th className="px-3.5 py-2.5 text-right">Net Lot</th>
                    <th className="px-3.5 py-2.5 text-right">Net Nilai</th>
                    <th className="px-3.5 py-2.5 text-right">Avg Price</th>
                    <th className="px-3.5 py-2.5 text-right">% Porsi Emiten</th>
                    <th className="px-3.5 py-2.5 text-right">Buy / Sell</th>
                    <th className="px-3.5 py-2.5 text-right">Status</th>
                    <th className="px-3.5 py-2.5 text-right">Aksi</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {brokerStocks.map((row) => {
                    const isPos = row.net_value > 0;
                    const isNeg = row.net_value < 0;
                    return (
                      <tr key={row.ticker} className="hover:bg-slate-800/35">
                        <td className="px-3.5 py-2.5">
                          <button
                            type="button"
                            onClick={() => jumpToTicker(row.ticker)}
                            className="text-left group"
                            title={`Lihat broksum detail ${row.ticker}`}
                          >
                            <div className="font-mono font-bold text-slate-100 group-hover:text-sky-300 group-hover:underline">
                              {row.ticker}
                            </div>
                            {row.name && <div className="max-w-[200px] truncate text-[10px] text-slate-400">{row.name}</div>}
                          </button>
                        </td>
                        <td
                          className={`px-3.5 py-2.5 text-right font-mono font-semibold ${
                            isPos ? "text-emerald-300" : isNeg ? "text-rose-300" : "text-slate-300"
                          }`}
                        >
                          {fmtLot(row.net_lots)}
                        </td>
                        <td
                          className={`px-3.5 py-2.5 text-right font-mono font-semibold ${
                            isPos ? "text-emerald-300" : isNeg ? "text-rose-300" : "text-slate-300"
                          }`}
                        >
                          {fmtSignedIdr(row.net_value)}
                        </td>
                        <td className="px-3.5 py-2.5 text-right font-mono text-slate-200">
                          {fmtPriceIdr(row.average_price)}
                        </td>
                        <td className="px-3.5 py-2.5 text-right font-mono text-sky-300">
                          {fmtPct(row.share_pct)}
                        </td>
                        <td className="px-3.5 py-2.5 text-right font-mono text-[10px]">
                          <div className="text-emerald-300/90">B: {fmtIdrCompact(row.buy_value)}</div>
                          <div className="text-rose-300/90">S: {fmtIdrCompact(row.sell_value)}</div>
                        </td>
                        <td className="px-3.5 py-2.5 text-right">
                          <span
                            className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[10px] font-semibold ${
                              row.status === "AKUMULASI"
                                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                                : row.status === "DISTRIBUSI"
                                ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
                                : "border-slate-700 bg-slate-800 text-slate-300"
                            }`}
                          >
                            {row.status}
                          </span>
                        </td>
                        <td className="px-3.5 py-2.5 text-right">
                          <Link
                            href={buildIdxChartHref(row.ticker, currentBroksumHref)}
                            onClick={() => saveIdxReturnHref(currentBroksumHref)}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200"
                          >
                            <LineChart className="h-3 w-3 text-sky-400" aria-hidden="true" />
                            Chart
                          </Link>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        </section>
      )}

      {/* Mandatory Disclaimer Footer */}
      <footer className="border-t border-slate-800/80 pt-4 text-center text-[11px] text-slate-500">
        Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan &amp; risiko sepenuhnya milik pengguna.
      </footer>
    </main>
  );
}
