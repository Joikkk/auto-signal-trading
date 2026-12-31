"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Building2,
  Clock,
  Database,
  GitCompareArrows,
  LineChart,
  Newspaper,
  Plus,
  RefreshCw,
  ShieldAlert,
  TrendingDown,
  TrendingUp,
  X,
} from "lucide-react";
import { buildIdxChartHref, saveIdxReturnHref } from "@/lib/idx-nav-state";
import { getSupabaseBrowserClient } from "@/lib/supabase";

interface CompareItem {
  ticker: string;
  as_of: string;
  source_provider: string;
  warnings?: string[];
  quote?: {
    name?: string | null;
    price?: number | null;
    change?: number | null;
    change_pct?: number | null;
    day_high?: number | null;
    day_low?: number | null;
    volume?: number | null;
    market_cap?: number | null;
    week52_high?: number | null;
    week52_low?: number | null;
  } | null;
  technical?: {
    trend?: "UPTREND" | "DOWNTREND" | "SIDEWAYS" | string | null;
    score?: number | null;
    rsi_14?: number | null;
    macd_hist?: number | null;
    ema_20?: number | null;
    ema_50?: number | null;
    ema_200?: number | null;
    atr_pct?: number | null;
    volume_ratio_20d?: number | null;
    support_20d?: number | null;
    resistance_20d?: number | null;
    week52_pos_pct?: number | null;
    drawdown_52w_pct?: number | null;
    drawdown_risk?: "RENDAH" | "SEDANG" | "TINGGI" | string | null;
    return_1m_pct?: number | null;
    return_3m_pct?: number | null;
    return_1y_pct?: number | null;
    summary_id?: string | null;
  } | null;
  broksum?: {
    from?: string | null;
    to?: string | null;
    total_value?: number | null;
    foreign_net_value?: number | null;
    concentration?: {
      top1_buy_pct?: number | null;
      top3_buy_pct?: number | null;
      top5_buy_pct?: number | null;
    } | null;
    buyers?: Array<{ code: string; value: number }>;
    sellers?: Array<{ code: string; value: number }>;
  } | null;
  accumulation_score?: {
    score?: number | null;
    signal?: string | null;
    phase?: string | null;
    net_pct?: number | null;
    bandar_average?: number | null;
    bandar_gain_pct?: number | null;
  } | null;
  fundamentals?: {
    sector?: string | null;
    industry?: string | null;
    financial_currency?: string | null;
    market_cap?: number | null;
    pe_trailing?: number | null;
    price_to_book?: number | null;
    ev_to_ebitda?: number | null;
    roe_pct?: number | null;
    net_margin_pct?: number | null;
    revenue_growth_pct?: number | null;
    earnings_growth_pct?: number | null;
    debt_to_equity?: number | null;
    dividend_yield_pct?: number | null;
    analyst_target_mean?: number | null;
  } | null;
  corporate_actions?: Array<{
    label?: string | null;
    amount?: number | null;
    cum_date?: string | null;
    ex_date?: string | null;
    status?: string | null;
  }> | null;
  ownership?: {
    top_holders?: Array<{ name?: string; pct?: number }>;
    foreign_pct?: number | null;
  } | null;
  news?: Array<{
    title?: string;
    url?: string | null;
    source?: string | null;
    published_at?: string | null;
  }> | null;
}

interface CompareResponse {
  as_of: string;
  source_provider: string;
  cached?: boolean;
  stale?: boolean;
  error_kind?: string;
  fallback_reason?: string;
  warnings?: string[];
  items?: CompareItem[];
}

const PRESET_BASKETS = [
  { label: "Big Banks", tickers: ["BBCA", "BBRI", "BMRI", "BBNI"] },
  { label: "Momentum & Watch", tickers: ["BBCA", "DSSA", "KETR", "AMMN"] },
  { label: "Energi & Tambang", tickers: ["ADRO", "PTBA", "ANTM", "MEDC"] },
  { label: "Telko & Konsumer", tickers: ["TLKM", "ASII", "ICBP", "INDF"] },
];

function fmtIdr(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return "—";
  return `Rp ${Math.round(val).toLocaleString("id-ID")}`;
}

function fmtCompactIdr(val: number | null | undefined, signed = false): string {
  if (val == null || !Number.isFinite(val)) return "—";
  const sign = val < 0 ? "-" : signed && val > 0 ? "+" : "";
  const abs = Math.abs(val);
  if (abs >= 1e12) return `${sign}Rp ${(abs / 1e12).toFixed(2)} T`;
  if (abs >= 1e9) return `${sign}Rp ${(abs / 1e9).toFixed(1)} M`;
  if (abs >= 1e6) return `${sign}Rp ${(abs / 1e6).toFixed(1)} Jt`;
  return `${sign}Rp ${Math.round(abs).toLocaleString("id-ID")}`;
}

function fmtCompactVol(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return "—";
  const abs = Math.abs(val);
  if (abs >= 1e9) return `${(val / 1e9).toFixed(2)} M`;
  if (abs >= 1e6) return `${(val / 1e6).toFixed(1)} Jt`;
  if (abs >= 1e3) return `${(val / 1e3).toFixed(1)} Rb`;
  return Math.round(val).toLocaleString("id-ID");
}

function fmtNum(val: number | null | undefined, digits = 2, suffix = ""): string {
  if (val == null || !Number.isFinite(val)) return "—";
  return `${val.toFixed(digits)}${suffix}`;
}

function fmtSignedPct(val: number | null | undefined, digits = 2): string {
  if (val == null || !Number.isFinite(val)) return "—";
  return `${val > 0 ? "+" : ""}${val.toFixed(digits)}%`;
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

function trendBadge(trend: string | null | undefined): { label: string; cls: string } {
  const t = (trend ?? "").toUpperCase();
  if (t === "UPTREND") return { label: "Uptrend", cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300" };
  if (t === "DOWNTREND") return { label: "Downtrend", cls: "border-rose-500/40 bg-rose-500/15 text-rose-300" };
  return { label: "Sideways", cls: "border-amber-500/40 bg-amber-500/15 text-amber-300" };
}

function bandarBadge(sig: string | null | undefined): { label: string; cls: string } {
  const s = (sig ?? "").toLowerCase();
  if (s === "big_accumulation") return { label: "Big Akumulasi", cls: "border-emerald-400/50 bg-emerald-500/20 text-emerald-200" };
  if (s === "accumulation") return { label: "Akumulasi", cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300" };
  if (s === "big_distribution") return { label: "Big Distribusi", cls: "border-rose-400/50 bg-rose-500/20 text-rose-200" };
  if (s === "distribution") return { label: "Distribusi", cls: "border-rose-500/40 bg-rose-500/15 text-rose-300" };
  return { label: "Netral", cls: "border-slate-700 bg-slate-800 text-slate-300" };
}

export function IdxCompareView() {
  const searchParams = useSearchParams();
  const router = useRouter();

  const initialTickers = useMemo(() => {
    const raw = searchParams.get("tickers") ?? "BBCA,BBRI,BMRI,DSSA";
    const parsed = raw
      .split(/[\s,;]+/)
      .map((t) => t.trim().toUpperCase().replace(/\.JK$/i, ""))
      .filter((t) => /^[A-Z]{4}$/.test(t));
    const unique = Array.from(new Set(parsed)).slice(0, 8);
    return unique.length >= 2 ? unique : ["BBCA", "BBRI", "BMRI", "DSSA"];
  }, [searchParams]);

  const [tickers, setTickers] = useState<string[]>(initialTickers);
  const [tickerInput, setTickerInput] = useState("");
  const [data, setData] = useState<CompareResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [errorInfo, setErrorInfo] = useState<{ kind: string; message: string } | null>(null);
  const [cacheHeader, setCacheHeader] = useState<string | null>(null);

  const currentHref = useMemo(
    () => `/idx/compare?tickers=${encodeURIComponent(tickers.join(","))}`,
    [tickers]
  );

  const syncUrl = useCallback(
    (list: string[]) => {
      const next = `/idx/compare?tickers=${encodeURIComponent(list.join(","))}`;
      router.replace(next, { scroll: false });
      saveIdxReturnHref(next);
    },
    [router]
  );

  const fetchCompare = useCallback(
    async (opts?: { forceRefresh?: boolean }) => {
      if (tickers.length < 2) {
        setErrorInfo({ kind: "validation_error", message: "Minimal 2 emiten IDX untuk dibandingkan." });
        return;
      }
      setLoading(true);
      setErrorInfo(null);
      try {
        const qs = new URLSearchParams({ tickers: tickers.join(",") });
        if (opts?.forceRefresh) qs.set("refresh", "1");

        const supabase = getSupabaseBrowserClient();
        const token = supabase
          ? (await supabase.auth.getSession()).data.session?.access_token
          : null;

        const resp = await fetch(`/api/idx/compare?${qs.toString()}`, {
          headers: token ? { Authorization: `Bearer ${token}` } : undefined,
        });
        setCacheHeader(resp.headers.get("X-IDX-Cache"));
        const body = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
        if (!resp.ok) {
          setErrorInfo({
            kind: String(body.error_kind ?? (resp.status === 429 ? "rate_limited" : resp.status === 401 || resp.status === 403 ? "auth_error" : "sidecar_down")),
            message: String(body.message ?? `HTTP ${resp.status} saat memuat perbandingan IDX.`),
          });
          return;
        }
        setData(body as unknown as CompareResponse);
      } catch (err) {
        setErrorInfo({
          kind: "sidecar_down",
          message: err instanceof Error ? err.message : "Gagal menghubungi gateway /api/idx/compare.",
        });
      } finally {
        setLoading(false);
      }
    },
    [tickers]
  );

  useEffect(() => {
    saveIdxReturnHref(currentHref);
    void fetchCompare();
  }, [fetchCompare, currentHref]);

  const addTicker = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = tickerInput.trim().toUpperCase().replace(/\.JK$/i, "");
    if (!/^[A-Z]{4}$/.test(cleaned)) {
      setErrorInfo({
        kind: "validation_error",
        message: "Kode saham IDX harus 4 huruf kapital (contoh: BBCA, DSSA, KETR).",
      });
      return;
    }
    if (tickers.includes(cleaned)) {
      setTickerInput("");
      return;
    }
    if (tickers.length >= 8) {
      setErrorInfo({
        kind: "validation_error",
        message: "Maksimal 8 saham sekaligus agar tabel tetap mudah dibaca.",
      });
      return;
    }
    const next = [...tickers, cleaned];
    setTickers(next);
    setTickerInput("");
    setErrorInfo(null);
    syncUrl(next);
  };

  const removeTicker = (sym: string) => {
    if (tickers.length <= 2) {
      setErrorInfo({
        kind: "validation_error",
        message: "Pertahankan minimal 2 saham untuk dibandingkan.",
      });
      return;
    }
    const next = tickers.filter((t) => t !== sym);
    setTickers(next);
    syncUrl(next);
  };

  const applyBasket = (list: string[]) => {
    setTickers(list);
    setErrorInfo(null);
    syncUrl(list);
  };

  const items = data?.items ?? [];

  return (
    <main className="mx-auto max-w-7xl space-y-4 px-3 py-4 text-xs md:px-4 md:py-6">
      {/* Header Hero */}
      <section className="flex flex-col gap-3 rounded-2xl border border-sky-500/30 bg-[#101726]/90 p-4 backdrop-blur-md md:flex-row md:items-center md:justify-between md:p-5">
        <div className="min-w-0 space-y-1">
          <div className="inline-flex items-center gap-2 text-sky-300">
            <GitCompareArrows className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="font-semibold uppercase tracking-wide">IDX Multi-Stock Compare</span>
          </div>
          <h1 className="text-base font-bold tracking-tight text-slate-100 md:text-lg">
            Perbandingan Multi-Saham BEI (Valuasi, Teknikal &amp; Aliran Broker)
          </h1>
          <p className="max-w-3xl text-xs leading-relaxed text-slate-400">
            Bandingkan hingga 8 saham IDX berdampingan: harga, perubahan, volume, rentang 52 minggu, kapitalisasi pasar, valuasi, aliran broker/asing, risiko drawdown, aksi korporasi, dan berita.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/idx/broksum"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200"
          >
            <Building2 className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
            Broksum IDX
          </Link>
          <button
            type="button"
            onClick={() => void fetchCompare({ forceRefresh: true })}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-3.5 py-2 text-xs font-semibold text-slate-950 transition hover:bg-sky-400 disabled:opacity-60"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
            Refresh Data
          </button>
        </div>
      </section>

      {/* Ticker Chips + Add Input + Presets */}
      <section className="space-y-3 rounded-2xl border border-slate-800 bg-[#101726]/80 p-3.5 md:p-4">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
            Saham Aktif ({tickers.length}/8):
          </span>
          {tickers.map((sym) => (
            <span
              key={sym}
              className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-2.5 py-1 font-mono text-xs font-semibold text-sky-200"
            >
              {sym}
              <button
                type="button"
                onClick={() => removeTicker(sym)}
                aria-label={`Hapus ${sym}`}
                className="rounded p-0.5 text-sky-300/70 transition hover:bg-sky-500/20 hover:text-white"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}

          <form onSubmit={addTicker} className="inline-flex items-center gap-1.5">
            <input
              type="text"
              maxLength={7}
              value={tickerInput}
              onChange={(e) => setTickerInput(e.target.value.toUpperCase())}
              placeholder="Tambah emiten (mis. TLKM)"
              className="h-8 w-44 rounded-lg border border-slate-700 bg-slate-900 px-2.5 font-mono text-xs uppercase text-slate-100 placeholder:normal-case placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
            />
            <button
              type="submit"
              className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 text-xs font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              Tambah
            </button>
          </form>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 border-t border-slate-800/80 pt-2.5">
          <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
            Preset Sektor:
          </span>
          {PRESET_BASKETS.map((b) => (
            <button
              key={b.label}
              type="button"
              onClick={() => applyBasket(b.tickers)}
              className="rounded-md border border-slate-800 bg-slate-900/70 px-2.5 py-1 text-[11px] text-slate-300 transition hover:border-sky-500/40 hover:text-sky-200"
            >
              {b.label} ({b.tickers.join(", ")})
            </button>
          ))}
        </div>
      </section>

      {/* Provenance Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800/80 bg-slate-950/60 px-3.5 py-2 text-[11px] text-slate-400">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 text-slate-300">
            <Clock className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
            As of: <strong className="font-mono text-slate-100">{fmtAsOf(data?.as_of)}</strong>
          </span>
          <span className="inline-flex items-center gap-1 rounded border border-slate-800 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-300">
            <Database className="h-3 w-3 text-slate-400" aria-hidden="true" />
            Sumber: {data?.source_provider ?? "—"}
          </span>
          {cacheHeader && (
            <span className="rounded border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-[10px] text-sky-300">
              {cacheHeader}
            </span>
          )}
        </div>
        <span className="font-mono text-[10px] text-slate-500">
          Gateway: /api/idx/compare ({tickers.length} saham)
        </span>
      </div>

      {/* Categorized Error / Stale Banner */}
      {errorInfo && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3.5 text-xs text-rose-200"
        >
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
            <div>
              <div className="font-semibold">
                {errorInfo.kind === "rate_limited"
                  ? "Rate Limit Provider (429)"
                  : errorInfo.kind === "auth_error"
                  ? "Akses Ditolak (401/403)"
                  : errorInfo.kind === "validation_error"
                  ? "Validasi Input"
                  : "Provider IDX Tidak Merespons"}
              </div>
              <div className="mt-0.5 text-[11px] text-rose-200/90">{errorInfo.message}</div>
            </div>
          </div>
          <button
            type="button"
            onClick={() => void fetchCompare({ forceRefresh: true })}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-400/40 bg-rose-500/20 px-3 py-1.5 text-xs font-semibold text-rose-100 transition hover:bg-rose-500/30"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            Coba Lagi
          </button>
        </div>
      )}

      {/* Side-by-Side Comparison Matrix */}
      <section className="overflow-x-auto rounded-2xl border border-slate-800 bg-[#101726]/90">
        {loading && items.length === 0 ? (
          <div className="p-10 text-center text-slate-400">
            Mengambil data harga, teknikal, fundamental, dan aliran broker untuk {tickers.join(", ")}...
          </div>
        ) : items.length === 0 ? (
          <div className="p-10 text-center text-slate-400">
            Belum ada data perbandingan. Klik <strong className="text-slate-200">Refresh Data</strong> untuk memuat.
          </div>
        ) : (
          <table className="w-full min-w-[760px] border-collapse text-left text-xs tabular-nums">
            <thead className="border-b border-slate-800 bg-slate-950/90">
              <tr>
                <th className="sticky left-0 z-10 w-44 bg-slate-950 px-4 py-3 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                  Metrik Analisa
                </th>
                {items.map((item) => (
                  <th key={item.ticker} className="min-w-[175px] px-3.5 py-3 align-top">
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <div className="font-mono text-sm font-bold text-slate-100">{item.ticker}</div>
                        <div className="max-w-[150px] truncate text-[10px] font-normal text-slate-400">
                          {item.quote?.name ?? item.fundamentals?.sector ?? "Emiten BEI"}
                        </div>
                      </div>
                      <div className="flex items-center gap-1">
                        <Link
                          href={buildIdxChartHref(item.ticker, currentHref)}
                          onClick={() => saveIdxReturnHref(currentHref)}
                          className="rounded border border-slate-700 bg-slate-900 p-1.5 text-sky-300 transition hover:border-sky-500/50 hover:bg-slate-800"
                          title={`Buka Chart ${item.ticker}`}
                        >
                          <LineChart className="h-3.5 w-3.5" aria-hidden="true" />
                        </Link>
                        <Link
                          href={`/idx/broksum?mode=ticker&ticker=${encodeURIComponent(item.ticker)}`}
                          className="rounded border border-slate-700 bg-slate-900 p-1.5 text-emerald-300 transition hover:border-emerald-500/50 hover:bg-slate-800"
                          title={`Buka Broksum ${item.ticker}`}
                        >
                          <Building2 className="h-3.5 w-3.5" aria-hidden="true" />
                        </Link>
                      </div>
                    </div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {/* Price & Daily Change */}
              <tr className="hover:bg-slate-900/40">
                <td className="sticky left-0 bg-[#101726] px-4 py-2.5 font-medium text-slate-400">
                  Harga &amp; Perubahan
                </td>
                {items.map((it) => {
                  const chg = it.quote?.change_pct ?? null;
                  return (
                    <td key={it.ticker} className="px-3.5 py-2.5 font-mono">
                      <div className="text-sm font-bold text-slate-100">{fmtIdr(it.quote?.price)}</div>
                      <div
                        className={`inline-flex items-center gap-1 text-[11px] font-semibold ${
                          chg == null
                            ? "text-slate-500"
                            : chg >= 0
                            ? "text-emerald-400"
                            : "text-rose-400"
                        }`}
                      >
                        {chg != null && chg >= 0 ? (
                          <TrendingUp className="h-3 w-3" aria-hidden="true" />
                        ) : chg != null ? (
                          <TrendingDown className="h-3 w-3" aria-hidden="true" />
                        ) : null}
                        {fmtSignedPct(chg)}
                      </div>
                    </td>
                  );
                })}
              </tr>

              {/* Volume & 52W Range */}
              <tr className="hover:bg-slate-900/40">
                <td className="sticky left-0 bg-[#101726] px-4 py-2.5 font-medium text-slate-400">
                  Volume &amp; 52W Range
                </td>
                {items.map((it) => (
                  <td key={it.ticker} className="px-3.5 py-2.5 font-mono text-[11px]">
                    <div className="text-slate-200">
                      Vol: {fmtCompactVol(it.quote?.volume)}
                      {it.technical?.volume_ratio_20d != null && (
                        <span className="ml-1 text-slate-400">({it.technical.volume_ratio_20d.toFixed(1)}x)</span>
                      )}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      52W: {fmtIdr(it.quote?.week52_low)} – {fmtIdr(it.quote?.week52_high)}
                    </div>
                  </td>
                ))}
              </tr>

              {/* Market Cap & Sector */}
              <tr className="hover:bg-slate-900/40">
                <td className="sticky left-0 bg-[#101726] px-4 py-2.5 font-medium text-slate-400">
                  Kapitalisasi &amp; Sektor
                </td>
                {items.map((it) => (
                  <td key={it.ticker} className="px-3.5 py-2.5">
                    <div className="font-mono font-semibold text-slate-200">
                      {fmtCompactIdr(it.fundamentals?.market_cap ?? it.quote?.market_cap)}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      {it.fundamentals?.sector ?? "—"}
                    </div>
                  </td>
                ))}
              </tr>

              {/* Valuation: P/E, P/BV, ROE, Div Yield */}
              <tr className="hover:bg-slate-900/40">
                <td className="sticky left-0 bg-[#101726] px-4 py-2.5 font-medium text-slate-400">
                  Valuasi &amp; Profitabilitas
                </td>
                {items.map((it) => {
                  const f = it.fundamentals;
                  return (
                    <td key={it.ticker} className="px-3.5 py-2.5 font-mono text-[11px] leading-relaxed">
                      <div>
                        <span className="text-slate-500">PER:</span>{" "}
                        <span className="text-slate-200">{fmtNum(f?.pe_trailing, 1, "x")}</span>
                        {" · "}
                        <span className="text-slate-500">PBV:</span>{" "}
                        <span className="text-slate-200">{fmtNum(f?.price_to_book, 2, "x")}</span>
                      </div>
                      <div>
                        <span className="text-slate-500">ROE:</span>{" "}
                        <span className="text-emerald-300">{fmtNum(f?.roe_pct, 1, "%")}</span>
                        {" · "}
                        <span className="text-slate-500">Div:</span>{" "}
                        <span className="text-sky-300">{fmtNum(f?.dividend_yield_pct, 2, "%")}</span>
                      </div>
                    </td>
                  );
                })}
              </tr>

              {/* Broker / Foreign Flow & Bandar Score */}
              <tr className="hover:bg-slate-900/40">
                <td className="sticky left-0 bg-[#101726] px-4 py-2.5 font-medium text-slate-400">
                  Aliran Broker &amp; Asing (1W)
                </td>
                {items.map((it) => {
                  const acc = it.accumulation_score;
                  const bBadge = bandarBadge(acc?.signal);
                  const fNet = it.broksum?.foreign_net_value ?? null;
                  return (
                    <td key={it.ticker} className="px-3.5 py-2.5 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${bBadge.cls}`}>
                          {bBadge.label}
                        </span>
                        {acc?.score != null && (
                          <span className="font-mono text-[11px] font-bold text-slate-200">
                            {acc.score}/100
                          </span>
                        )}
                      </div>
                      <div
                        className={`font-mono text-[11px] ${
                          fNet == null
                            ? "text-slate-500"
                            : fNet >= 0
                            ? "text-emerald-300"
                            : "text-rose-300"
                        }`}
                      >
                        Asing: {fmtCompactIdr(fNet, true)}
                      </div>
                      {it.broksum?.concentration?.top3_buy_pct != null && (
                        <div className="font-mono text-[10px] text-slate-400">
                          Top 3 Beli: {it.broksum.concentration.top3_buy_pct.toFixed(1)}%
                        </div>
                      )}
                    </td>
                  );
                })}
              </tr>

              {/* Technical Indicators + Drawdown Risk (stock-analysis skill) */}
              <tr className="hover:bg-slate-900/40">
                <td className="sticky left-0 bg-[#101726] px-4 py-2.5 font-medium text-slate-400">
                  Teknikal &amp; Risiko Drawdown
                </td>
                {items.map((it) => {
                  const t = it.technical;
                  const tb = trendBadge(t?.trend);
                  return (
                    <td key={it.ticker} className="px-3.5 py-2.5 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${tb.cls}`}>
                          {tb.label}
                        </span>
                        {t?.score != null && (
                          <span className="font-mono text-[11px] text-slate-200">Skor {t.score}</span>
                        )}
                      </div>
                      <div className="font-mono text-[11px] text-slate-300">
                        RSI: {fmtNum(t?.rsi_14, 1)} · MACD: {fmtNum(t?.macd_hist, 1)}
                      </div>
                      <div className="inline-flex items-center gap-1 font-mono text-[10px] text-amber-300">
                        <ShieldAlert className="h-3 w-3 shrink-0" aria-hidden="true" />
                        DD 52W: {fmtSignedPct(t?.drawdown_52w_pct, 1)} ({t?.drawdown_risk ?? "—"})
                      </div>
                      <div className="font-mono text-[10px] text-slate-400">
                        S/R 20H: {fmtIdr(t?.support_20d)} / {fmtIdr(t?.resistance_20d)}
                      </div>
                    </td>
                  );
                })}
              </tr>

              {/* Plain-Language Indonesian Summary (stock-analysis skill) */}
              <tr className="hover:bg-slate-900/40">
                <td className="sticky left-0 bg-[#101726] px-4 py-2.5 font-medium text-slate-400">
                  Ringkasan Analisa
                </td>
                {items.map((it) => (
                  <td key={it.ticker} className="px-3.5 py-2.5 text-[11px] leading-relaxed text-slate-300">
                    {it.technical?.summary_id ?? "Data historis belum cukup untuk ringkasan teknikal."}
                  </td>
                ))}
              </tr>

              {/* Corporate Actions & News */}
              <tr className="hover:bg-slate-900/40">
                <td className="sticky left-0 bg-[#101726] px-4 py-2.5 font-medium text-slate-400">
                  Aksi Korporasi &amp; Berita
                </td>
                {items.map((it) => {
                  const ca = Array.isArray(it.corporate_actions) ? it.corporate_actions[0] : null;
                  const newsItem = Array.isArray(it.news) ? it.news[0] : null;
                  return (
                    <td key={it.ticker} className="px-3.5 py-2.5 space-y-1.5 text-[11px]">
                      {ca ? (
                        <div className="rounded border border-slate-800 bg-slate-900/70 px-2 py-1 text-[10px] text-slate-300">
                          <span className="font-semibold text-sky-300">{ca.label}</span>
                          {ca.cum_date && <span className="ml-1 text-slate-400">({ca.cum_date})</span>}
                        </div>
                      ) : (
                        <div className="text-[10px] text-slate-500">Belum ada aksi korporasi terbaru</div>
                      )}
                      {newsItem?.title && (
                        <div className="flex items-start gap-1 text-[10px] text-slate-400">
                          <Newspaper className="mt-0.5 h-3 w-3 shrink-0 text-slate-500" aria-hidden="true" />
                          {newsItem.url ? (
                            <a
                              href={newsItem.url}
                              target="_blank"
                              rel="noreferrer"
                              className="line-clamp-2 hover:text-sky-300"
                            >
                              {newsItem.title}
                            </a>
                          ) : (
                            <span className="line-clamp-2">{newsItem.title}</span>
                          )}
                        </div>
                      )}
                    </td>
                  );
                })}
              </tr>
            </tbody>
          </table>
        )}
      </section>

      <footer className="border-t border-slate-800/80 pt-3 text-center text-[11px] text-slate-500">
        Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan &amp; risiko sepenuhnya milik pengguna.
      </footer>
    </main>
  );
}
