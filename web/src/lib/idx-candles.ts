/**
 * Server-side IDX OHLCV candle loader for `/api/idx/history` & `/api/candles/idx`.
 *
 * Strictly isolated to Indonesian equities (BEI / IDX). Zero impact on Crypto charts.
 * Features:
 *   - Normalizes `BBCA` / `bbca.jk` / `BBCA.JK` consistently to `{ ticker: "BBCA", yahooSymbol: "BBCA.JK" }`.
 *   - Rejects unsupported IDX timeframes (such as `4h` / `2h`) with a clear, actionable message.
 *   - 3-tier fetch with in-memory TTL cache + request coalescing:
 *       1) Internal `idx-sidecar` (`/internal/idx/history`) when reachable
 *       2) Direct server-side Yahoo Finance v8 Chart API (`query1` -> `query2`) — works on Vercel & local
 *       3) Automatic fallback to `1d` when an intraday TF (`5m`/`15m`/`1h`) has no bars yet
 *       4) Stale memory cache fallback on upstream errors (never silent blank chart!)
 */

export interface IdxCandleBar {
  timestamp: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface IdxHistoryResponse {
  ticker: string;
  symbol: string;
  timeframe: string;
  requested_timeframe: string;
  fallback_used: boolean;
  source_provider: string;
  as_of: string;
  cached: boolean;
  stale: boolean;
  warnings: string[];
  candles: IdxCandleBar[];
}

export const SUPPORTED_IDX_TIMEFRAMES = ["5m", "15m", "1h", "1d", "1w"] as const;
export type SupportedIdxTimeframe = (typeof SUPPORTED_IDX_TIMEFRAMES)[number];

interface TfMapping {
  yahooInterval: string;
  yahooRange: string;
  ttlMs: number;
}

const TF_MAP: Record<SupportedIdxTimeframe, TfMapping> = {
  "5m": { yahooInterval: "5m", yahooRange: "5d", ttlMs: 90_000 },
  "15m": { yahooInterval: "15m", yahooRange: "1mo", ttlMs: 120_000 },
  "1h": { yahooInterval: "60m", yahooRange: "3mo", ttlMs: 180_000 },
  "1d": { yahooInterval: "1d", yahooRange: "1y", ttlMs: 600_000 },
  "1w": { yahooInterval: "1wk", yahooRange: "2y", ttlMs: 1_800_000 },
};

const IDX_TICKER_RE = /^[A-Z]{4}$/;

export class IdxHistoryValidationError extends Error {
  readonly status = 400;
  readonly supportedTimeframes = [...SUPPORTED_IDX_TIMEFRAMES];
  constructor(message: string) {
    super(message);
    this.name = "IdxHistoryValidationError";
  }
}

export function normalizeIdxChartSymbol(raw: string | null | undefined): {
  ticker: string;
  yahooSymbol: string;
} {
  if (!raw || !raw.trim()) {
    throw new IdxHistoryValidationError("Parameter ticker/symbol IDX wajib diisi (mis. BBCA).");
  }
  let cleaned = raw.trim().toUpperCase();
  if (cleaned.endsWith(".JK")) {
    cleaned = cleaned.slice(0, -3);
  }
  if (!IDX_TICKER_RE.test(cleaned)) {
    throw new IdxHistoryValidationError(
      `Kode saham IDX tidak valid: '${raw}'. Gunakan 4 huruf kapital (contoh: BBCA, DSSA, KETR).`
    );
  }
  return { ticker: cleaned, yahooSymbol: `${cleaned}.JK` };
}

export function normalizeIdxTimeframe(raw: string | null | undefined): SupportedIdxTimeframe {
  const s = (raw ?? "1d").trim().toLowerCase();
  if (s === "1wk" || s === "w" || s === "w1") return "1w";
  if (s === "d" || s === "d1") return "1d";
  if (s === "60m" || s === "h1") return "1h";
  if ((SUPPORTED_IDX_TIMEFRAMES as readonly string[]).includes(s)) {
    return s as SupportedIdxTimeframe;
  }
  throw new IdxHistoryValidationError(
    `Timeframe '${raw}' tidak didukung untuk saham IDX (BEI). Gunakan: ${SUPPORTED_IDX_TIMEFRAMES.join(", ")}.`
  );
}

interface CacheSlot {
  response: IdxHistoryResponse;
  storedAt: number;
  ttlMs: number;
}

const historyCache = new Map<string, CacheSlot>();
const historyInflight = new Map<string, Promise<IdxHistoryResponse>>();

export function parseYahooChartPayload(payload: unknown): IdxCandleBar[] {
  const root = payload as {
    chart?: {
      result?: Array<{
        timestamp?: number[];
        indicators?: {
          quote?: Array<{
            open?: Array<number | null>;
            high?: Array<number | null>;
            low?: Array<number | null>;
            close?: Array<number | null>;
            volume?: Array<number | null>;
          }>;
        };
      }>;
    };
  };
  const result = root?.chart?.result?.[0];
  const timestamps = result?.timestamp;
  const quote = result?.indicators?.quote?.[0];
  if (!Array.isArray(timestamps) || !quote) return [];

  const opens = quote.open ?? [];
  const highs = quote.high ?? [];
  const lows = quote.low ?? [];
  const closes = quote.close ?? [];
  const vols = quote.volume ?? [];

  const bars: IdxCandleBar[] = [];
  for (let i = 0; i < timestamps.length; i++) {
    const ts = Number(timestamps[i]);
    const o = opens[i];
    const h = highs[i];
    const l = lows[i];
    const c = closes[i];
    if (
      !Number.isFinite(ts) ||
      o == null ||
      h == null ||
      l == null ||
      c == null ||
      !Number.isFinite(o) ||
      !Number.isFinite(h) ||
      !Number.isFinite(l) ||
      !Number.isFinite(c) ||
      c <= 0
    ) {
      continue;
    }
    const v = vols[i];
    bars.push({
      timestamp: ts * 1000,
      open: Number(o),
      high: Number(h),
      low: Number(l),
      close: Number(c),
      volume: v != null && Number.isFinite(v) && v >= 0 ? Number(v) : 0,
    });
  }
  // Ensure strictly ascending unique timestamps for klinecharts
  const byTs = new Map<number, IdxCandleBar>();
  for (const bar of bars) {
    byTs.set(bar.timestamp, bar);
  }
  return Array.from(byTs.values()).sort((a, b) => a.timestamp - b.timestamp);
}

async function fetchFromSidecar(
  ticker: string,
  tf: SupportedIdxTimeframe,
  fetchFn: typeof fetch
): Promise<{ candles: IdxCandleBar[]; provider: string; asOf: string; warnings: string[] } | null> {
  const baseUrl = process.env.IDX_SIDECAR_URL?.trim();
  if (!baseUrl) return null;

  const headers: Record<string, string> = { Accept: "application/json" };
  const token = process.env.IDX_SIDECAR_INTERNAL_TOKEN?.trim();
  if (token) headers["X-Internal-Token"] = token;

  try {
    const url = `${baseUrl.replace(/\/$/, "")}/internal/idx/history?ticker=${encodeURIComponent(
      ticker
    )}&tf=${encodeURIComponent(tf)}`;
    const resp = await fetchFn(url, {
      method: "GET",
      headers,
      signal: AbortSignal.timeout(4500),
    });
    if (!resp.ok) return null;
    const data = (await resp.json()) as {
      candles?: IdxCandleBar[];
      source_provider?: string;
      as_of?: string;
      warnings?: string[];
    };
    const candles = Array.isArray(data.candles) ? data.candles : [];
    if (candles.length === 0) return null;
    return {
      candles,
      provider: `idx-sidecar:${data.source_provider ?? "yahoo"}`,
      asOf: data.as_of ?? new Date().toISOString(),
      warnings: Array.isArray(data.warnings) ? data.warnings : [],
    };
  } catch {
    return null;
  }
}

async function fetchFromYahoo(
  yahooSymbol: string,
  tf: SupportedIdxTimeframe,
  fetchFn: typeof fetch
): Promise<{ candles: IdxCandleBar[]; provider: string } | null> {
  const { yahooInterval, yahooRange } = TF_MAP[tf];
  const hosts = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"];

  for (const host of hosts) {
    try {
      const url = `https://${host}/v8/finance/chart/${encodeURIComponent(
        yahooSymbol
      )}?interval=${encodeURIComponent(yahooInterval)}&range=${encodeURIComponent(
        yahooRange
      )}&includePrePost=false&events=div%2Csplits`;
      const resp = await fetchFn(url, {
        method: "GET",
        headers: {
          Accept: "application/json",
          "User-Agent": "Mozilla/5.0 (compatible; AutoSignalIDX/1.0)",
        },
        signal: AbortSignal.timeout(8000),
      });
      if (!resp.ok) continue;
      const payload = await resp.json();
      const candles = parseYahooChartPayload(payload);
      if (candles.length > 0) {
        return { candles, provider: "yahoo" };
      }
    } catch {
      // try next host
    }
  }
  return null;
}

export async function loadIdxHistoryCandles(opts: {
  symbol: string | null | undefined;
  tf: string | null | undefined;
  forceRefresh?: boolean;
  fetchFn?: typeof fetch;
}): Promise<IdxHistoryResponse> {
  const { ticker, yahooSymbol } = normalizeIdxChartSymbol(opts.symbol);
  const requestedTf = normalizeIdxTimeframe(opts.tf);
  const fetchFn = opts.fetchFn ?? fetch;
  const cacheKey = `${ticker}:${requestedTf}`;

  const existing = historyCache.get(cacheKey);
  if (existing && !opts.forceRefresh && Date.now() - existing.storedAt < existing.ttlMs) {
    return {
      ...structuredClone(existing.response),
      cached: true,
      stale: false,
    };
  }

  const inflight = historyInflight.get(cacheKey);
  if (inflight) {
    return structuredClone(await inflight);
  }

  const task = (async (): Promise<IdxHistoryResponse> => {
    const warnings: string[] = [];

    // 1) Try internal fzn0x/idx sidecar first (if configured & reachable)
    const sidecarHit = await fetchFromSidecar(ticker, requestedTf, fetchFn);
    if (sidecarHit && sidecarHit.candles.length > 0) {
      const res: IdxHistoryResponse = {
        ticker,
        symbol: yahooSymbol,
        timeframe: requestedTf,
        requested_timeframe: requestedTf,
        fallback_used: false,
        source_provider: sidecarHit.provider,
        as_of: sidecarHit.asOf,
        cached: false,
        stale: false,
        warnings: sidecarHit.warnings,
        candles: sidecarHit.candles,
      };
      historyCache.set(cacheKey, { response: res, storedAt: Date.now(), ttlMs: TF_MAP[requestedTf].ttlMs });
      return res;
    }

    // 2) Server-side Yahoo Finance Chart API (works reliably on Vercel & local without CORS)
    const yahooHit = await fetchFromYahoo(yahooSymbol, requestedTf, fetchFn);
    if (yahooHit && yahooHit.candles.length > 0) {
      const res: IdxHistoryResponse = {
        ticker,
        symbol: yahooSymbol,
        timeframe: requestedTf,
        requested_timeframe: requestedTf,
        fallback_used: false,
        source_provider: yahooHit.provider,
        as_of: new Date().toISOString(),
        cached: false,
        stale: false,
        warnings,
        candles: yahooHit.candles,
      };
      historyCache.set(cacheKey, { response: res, storedAt: Date.now(), ttlMs: TF_MAP[requestedTf].ttlMs });
      return res;
    }

    // 3) If intraday TF returned empty (e.g. holiday / illiquid issuer), fall back to 1d with clear notice
    if (requestedTf !== "1d") {
      const dailyFallback =
        (await fetchFromSidecar(ticker, "1d", fetchFn)) ??
        (await fetchFromYahoo(yahooSymbol, "1d", fetchFn));
      if (dailyFallback && dailyFallback.candles.length > 0) {
        warnings.push(
          `Data intraday ${requestedTf.toUpperCase()} untuk ${ticker} belum tersedia; menampilkan fallback candle 1D.`
        );
        const res: IdxHistoryResponse = {
          ticker,
          symbol: yahooSymbol,
          timeframe: "1d",
          requested_timeframe: requestedTf,
          fallback_used: true,
          source_provider: dailyFallback.provider,
          as_of: new Date().toISOString(),
          cached: false,
          stale: false,
          warnings,
          candles: dailyFallback.candles,
        };
        historyCache.set(cacheKey, { response: res, storedAt: Date.now(), ttlMs: 180_000 });
        return res;
      }
    }

    // 4) Stale memory cache fallback
    const staleSlot = historyCache.get(cacheKey);
    if (staleSlot) {
      return {
        ...structuredClone(staleSlot.response),
        cached: true,
        stale: true,
        warnings: [
          ...staleSlot.response.warnings,
          `Sumber candle IDX sedang gagal; menampilkan snapshot cache terakhir untuk ${ticker}.`,
        ],
      };
    }

    return {
      ticker,
      symbol: yahooSymbol,
      timeframe: requestedTf,
      requested_timeframe: requestedTf,
      fallback_used: false,
      source_provider: "unavailable",
      as_of: new Date().toISOString(),
      cached: false,
      stale: false,
      warnings: [
        `Data candle untuk ${ticker} (${requestedTf.toUpperCase()}) tidak ditemukan dari sidecar maupun Yahoo Finance.`,
      ],
      candles: [],
    };
  })();

  historyInflight.set(cacheKey, task);
  try {
    return structuredClone(await task);
  } finally {
    historyInflight.delete(cacheKey);
  }
}
