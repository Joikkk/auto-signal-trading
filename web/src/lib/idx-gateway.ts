/**
 * Server-side API Gateway helper for `/api/idx/*` (Next.js App Router).
 *
 * Strictly isolated to IDX stocks (BEI). Zero coupling with Crypto modules.
 * Responsibilities:
 *   1. Strict whitelist validation (4-letter IDX ticker, ISO dates, limit, presets, filter DSL)
 *   2. Auth guard + per-client sliding-window rate limiter
 *   3. IDX-session-aware TTL cache + in-flight request coalescing
 *   4. Proxying to internal `idx-sidecar` (`IDX_SIDECAR_URL`, server-only env var)
 *   5. Automatic fallback to stale memory cache or Supabase `idx_sidecar_snapshots` (anon/user token only)
 *   6. Canonical response shape enforcement
 */

export type IdxGatewayEndpoint =
  | "screener"
  | "bandar"
  | "fundamentals"
  | "broksum"
  | "ownership"
  | "compare";

export type IdxErrorKind =
  | "sidecar_down"
  | "auth_error"
  | "rate_limited"
  | "stale_cache"
  | "validation_error"
  | "upstream_error";

export interface IdxNormalizedRecord {
  ticker: string;
  as_of: string;
  quote: Record<string, unknown> | null;
  technical: Record<string, unknown> | null;
  broksum: Record<string, unknown> | null;
  accumulation_score: Record<string, unknown> | null;
  fundamentals: Record<string, unknown> | null;
  corporate_actions: Record<string, unknown> | unknown[] | null;
  ownership: Record<string, unknown> | null;
  news: unknown[] | null;
  source_provider: string;
  cached?: boolean;
  stale?: boolean;
  warnings?: string[];
  [key: string]: unknown;
}

export class IdxGatewayValidationError extends Error {
  readonly status = 400;
  constructor(message: string) {
    super(message);
    this.name = "IdxGatewayValidationError";
  }
}

const IDX_TICKER_RE = /^[A-Z]{4}$/;
const IDX_BROKER_RE = /^[A-Z]{2}$/;
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const FILTER_DSL_RE = /^[A-Za-z0-9_.,<>=!:\-\s]+$/;

export const ALLOWED_PERIODS = new Set(["1d", "1w", "1m", "3m"]);
export const ALLOWED_TOPS = new Set(["1", "3", "5", "10"]);
export const ALLOWED_INVESTORS = new Set(["all", "foreign", "domestic"]);
export const ALLOWED_FLOWS = new Set(["all", "accumulation", "distribution"]);
export const ALLOWED_BOARDS = new Set(["all", "regular", "cash", "negotiated"]);
export const ALLOWED_SOURCES = new Set(["auto", "ipot", "stockbit"]);
export const ALLOWED_PROVIDERS = new Set(["auto", "yahoo", "msn", "stockbit"]);
export const ALLOWED_SCREEN_PRESETS = new Set([
  "top-performers",
  "worst-performers",
  "high-dividend",
  "low-pe",
  "52w-high",
  "52w-low",
  "high-volume",
  "large-cap",
]);
export const ALLOWED_BANDAR_PRESETS = new Set([
  "big-accumulation",
  "accumulation",
  "distribution",
  "big-distribution",
  "quiet-accumulation",
  "quiet-distribution",
  "foreign-accumulation",
  "below-bandar",
]);

const ENDPOINT_TTLS_MS: Record<IdxGatewayEndpoint, { active: number; off: number }> = {
  broksum: { active: 90_000, off: 1_800_000 },
  bandar: { active: 120_000, off: 1_800_000 },
  screener: { active: 900_000, off: 3_600_000 },
  fundamentals: { active: 21_600_000, off: 43_200_000 },
  ownership: { active: 43_200_000, off: 86_400_000 },
  compare: { active: 180_000, off: 1_800_000 },
};

export const IDX_DISCLAIMER =
  "Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan & risiko sepenuhnya milik pengguna.";

export function validateIdxTicker(raw: string | null): string {
  if (!raw || !raw.trim()) {
    throw new IdxGatewayValidationError(
      "Parameter ticker wajib diisi (4 huruf kapital, contoh: BBCA)."
    );
  }
  let s = raw.trim().toUpperCase();
  if (s.endsWith(".JK")) s = s.slice(0, -3);
  if (!IDX_TICKER_RE.test(s)) {
    throw new IdxGatewayValidationError(
      `Kode emiten IDX tidak valid: '${raw}'. Harus tepat 4 huruf A-Z (contoh: BBCA, BBRI).`
    );
  }
  return s;
}

export function validateTickerList(raw: string | null, min = 2, max = 10): string[] {
  if (!raw || !raw.trim()) {
    throw new IdxGatewayValidationError(
      `Parameter tickers wajib diisi minimal ${min} emiten IDX dipisahkan koma (contoh: BBCA,BBRI,BMRI).`
    );
  }
  const parts = raw
    .split(/[\s,;]+/)
    .map((p) => p.trim())
    .filter(Boolean);
  const unique: string[] = [];
  for (const part of parts) {
    const clean = validateIdxTicker(part);
    if (!unique.includes(clean)) unique.push(clean);
  }
  if (unique.length < min) {
    throw new IdxGatewayValidationError(
      `Minimal ${min} emiten unik diperlukan untuk perbandingan (diterima: ${unique.length}).`
    );
  }
  if (unique.length > max) {
    throw new IdxGatewayValidationError(
      `Maksimal ${max} emiten per perbandingan (diterima: ${unique.length}).`
    );
  }
  return unique;
}

export function validateBrokerCode(raw: string | null): string {
  if (!raw || !raw.trim()) {
    throw new IdxGatewayValidationError(
      "Parameter broker wajib diisi (2 huruf kapital, contoh: YP, AK, BK, RX)."
    );
  }
  const s = raw.trim().toUpperCase();
  if (!IDX_BROKER_RE.test(s)) {
    throw new IdxGatewayValidationError(
      `Kode broker IDX tidak valid: '${raw}'. Harus tepat 2 huruf A-Z (contoh: YP, AK, BK, RX).`
    );
  }
  return s;
}

export function validateIsoDate(raw: string | null, field = "date"): string | null {
  if (!raw || !raw.trim()) return null;
  const s = raw.trim();
  if (!ISO_DATE_RE.test(s)) {
    throw new IdxGatewayValidationError(`Format ${field} tidak valid: '${s}'. Gunakan YYYY-MM-DD.`);
  }
  const d = new Date(`${s}T00:00:00Z`);
  if (Number.isNaN(d.getTime()) || d.toISOString().slice(0, 10) !== s) {
    throw new IdxGatewayValidationError(`Tanggal ${field} tidak valid: '${s}'.`);
  }
  return s;
}

export function validateDateRange(
  fromRaw: string | null,
  toRaw: string | null,
  maxDays = 366
): { from: string | null; to: string | null } {
  const from = validateIsoDate(fromRaw, "from");
  const to = validateIsoDate(toRaw, "to");
  if (from && to) {
    const diffDays =
      (Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000;
    if (diffDays < 0) {
      throw new IdxGatewayValidationError("Rentang tanggal tidak valid: 'from' harus <= 'to'.");
    }
    if (diffDays > maxDays) {
      throw new IdxGatewayValidationError(`Rentang tanggal melebihi batas maksimal ${maxDays} hari.`);
    }
  }
  return { from, to };
}

export function validateLimit(raw: string | null, def = 25, min = 1, max = 100): number {
  if (!raw || !raw.trim()) return def;
  const n = Number(raw);
  if (!Number.isInteger(n) || n < min || n > max) {
    throw new IdxGatewayValidationError(`Parameter limit harus bilangan bulat ${min}..${max}.`);
  }
  return n;
}

export function validateChoice(
  raw: string | null,
  allowed: Set<string>,
  field: string,
  def: string | null
): string | null {
  if (!raw || !raw.trim()) return def;
  const s = raw.trim().toLowerCase();
  if (!allowed.has(s)) {
    throw new IdxGatewayValidationError(
      `Nilai ${field} tidak valid: '${raw}'. Pilihan: ${Array.from(allowed).join(", ")}.`
    );
  }
  return s;
}

export function validateFilterDsl(raw: string | null, maxLen = 160): string | null {
  if (!raw || !raw.trim()) return null;
  const s = raw.trim();
  if (s.length > maxLen) {
    throw new IdxGatewayValidationError(`Filter terlalu panjang (maks ${maxLen} karakter).`);
  }
  if (!FILTER_DSL_RE.test(s) || /(--|;|\||`|\$)/.test(s)) {
    throw new IdxGatewayValidationError("Filter mengandung karakter yang tidak diizinkan.");
  }
  return s;
}

function isIdxSessionActiveWib(now: Date): boolean {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Jakarta",
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(now);
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
  const weekday = get("weekday");
  if (weekday === "Sat" || weekday === "Sun") return false;
  const mins = Number(get("hour")) * 60 + Number(get("minute"));
  const isFri = weekday === "Fri";
  if (mins >= 8 * 60 + 45 && mins < 9 * 60) return true; // Pre-Open
  if (isFri) {
    if (mins >= 9 * 60 && mins < 11 * 60 + 30) return true;
    if (mins >= 14 * 60 && mins < 15 * 60 + 50) return true;
  } else {
    if (mins >= 9 * 60 && mins < 12 * 60) return true;
    if (mins >= 13 * 60 + 30 && mins < 15 * 60 + 50) return true;
  }
  return mins >= 15 * 60 + 50 && mins <= 16 * 60; // Pre-Close
}

export function getGatewayTtlMs(endpoint: IdxGatewayEndpoint, now: Date = new Date()): number {
  const cfg = ENDPOINT_TTLS_MS[endpoint];
  return isIdxSessionActiveWib(now) ? cfg.active : cfg.off;
}

// ---------------------------------------------------------------------------
// Sliding-window Rate Limiter + Cache + Request Coalescing (per Next.js worker)
// ---------------------------------------------------------------------------
interface CacheSlot {
  payload: Record<string, unknown>;
  storedAt: number;
  ttlMs: number;
}

export class IdxGatewayRuntime {
  private readonly cache = new Map<string, CacheSlot>();
  private readonly inflight = new Map<string, Promise<Record<string, unknown>>>();
  private readonly rateHits = new Map<string, number[]>();
  private readonly maxPerMinute: number;
  private readonly windowMs: number;

  constructor(options?: { maxPerMinute?: number; windowMs?: number }) {
    this.maxPerMinute = options?.maxPerMinute ?? 60;
    this.windowMs = options?.windowMs ?? 60_000;
  }

  checkRateLimit(clientKey: string, nowMs = Date.now()): { allowed: boolean; remaining: number; retryAfterSec: number } {
    const cutoff = nowMs - this.windowMs;
    const prev = (this.rateHits.get(clientKey) ?? []).filter((t) => t > cutoff);
    if (prev.length >= this.maxPerMinute) {
      const oldest = prev[0] ?? nowMs;
      const retryAfterSec = Math.max(1, Math.ceil((oldest + this.windowMs - nowMs) / 1000));
      this.rateHits.set(clientKey, prev);
      return { allowed: false, remaining: 0, retryAfterSec };
    }
    prev.push(nowMs);
    this.rateHits.set(clientKey, prev);
    return { allowed: true, remaining: Math.max(0, this.maxPerMinute - prev.length), retryAfterSec: 0 };
  }

  getCached(key: string, nowMs = Date.now()): { slot: CacheSlot; fresh: boolean } | null {
    const slot = this.cache.get(key);
    if (!slot) return null;
    return { slot, fresh: nowMs - slot.storedAt < slot.ttlMs };
  }

  setCached(key: string, payload: Record<string, unknown>, ttlMs: number, nowMs = Date.now()): void {
    // Simple size guard to keep memory bounded
    if (this.cache.size >= 500 && !this.cache.has(key)) {
      const oldestKey = this.cache.keys().next().value;
      if (oldestKey) this.cache.delete(oldestKey);
    }
    this.cache.set(key, { payload, storedAt: nowMs, ttlMs });
  }

  async coalesce(key: string, fn: () => Promise<Record<string, unknown>>): Promise<Record<string, unknown>> {
    const existing = this.inflight.get(key);
    if (existing) {
      return structuredClone(await existing);
    }
    const promise = fn();
    this.inflight.set(key, promise);
    try {
      const res = await promise;
      return structuredClone(res);
    } finally {
      this.inflight.delete(key);
    }
  }
}

export const defaultIdxGatewayRuntime = new IdxGatewayRuntime();

/** Ensures every normalized payload exposes the exact canonical keys (no invented values). */
export function ensureCanonicalContract(
  raw: Record<string, unknown>,
  fallbackTicker?: string
): Record<string, unknown> {
  if (raw.mode === "brokers" && Array.isArray(raw.brokers)) {
    return {
      ...raw,
      mode: "brokers",
      as_of: typeof raw.as_of === "string" ? raw.as_of : new Date().toISOString(),
      source_provider: typeof raw.source_provider === "string" ? raw.source_provider : "unknown",
      cached: Boolean(raw.cached),
      stale: Boolean(raw.stale),
      warnings: Array.isArray(raw.warnings) ? raw.warnings : [],
      disclaimer: IDX_DISCLAIMER,
    };
  }
  if (raw.mode === "broker" && Array.isArray(raw.stocks)) {
    return {
      ...raw,
      mode: "broker",
      as_of: typeof raw.as_of === "string" ? raw.as_of : new Date().toISOString(),
      source_provider: typeof raw.source_provider === "string" ? raw.source_provider : "unknown",
      cached: Boolean(raw.cached),
      stale: Boolean(raw.stale),
      warnings: Array.isArray(raw.warnings) ? raw.warnings : [],
      disclaimer: IDX_DISCLAIMER,
    };
  }
  if (Array.isArray(raw.items)) {
    return {
      ...raw,
      as_of: typeof raw.as_of === "string" ? raw.as_of : new Date().toISOString(),
      source_provider: typeof raw.source_provider === "string" ? raw.source_provider : "unknown",
      items: raw.items.map((item) =>
        item && typeof item === "object"
          ? ensureCanonicalContract(item as Record<string, unknown>)
          : item
      ),
      disclaimer: IDX_DISCLAIMER,
    };
  }
  return {
    ticker: String(raw.ticker ?? fallbackTicker ?? "").toUpperCase(),
    as_of: typeof raw.as_of === "string" ? raw.as_of : new Date().toISOString(),
    quote: (raw.quote as Record<string, unknown> | null) ?? null,
    technical: (raw.technical as Record<string, unknown> | null) ?? null,
    broksum: (raw.broksum as Record<string, unknown> | null) ?? null,
    accumulation_score: (raw.accumulation_score as Record<string, unknown> | null) ?? null,
    fundamentals: (raw.fundamentals as Record<string, unknown> | null) ?? null,
    corporate_actions: (raw.corporate_actions as Record<string, unknown> | unknown[] | null) ?? null,
    ownership: (raw.ownership as Record<string, unknown> | null) ?? null,
    news: Array.isArray(raw.news) ? raw.news : null,
    source_provider: typeof raw.source_provider === "string" ? raw.source_provider : "unknown",
    cached: Boolean(raw.cached),
    stale: Boolean(raw.stale),
    warnings: Array.isArray(raw.warnings) ? raw.warnings : [],
    ...(raw.fallback_reason ? { fallback_reason: raw.fallback_reason } : {}),
    ...(raw.cache_age_secs !== undefined ? { cache_age_secs: raw.cache_age_secs } : {}),
    disclaimer: IDX_DISCLAIMER,
  };
}

export function checkGatewayAuth(headers: Headers): { ok: boolean; reason?: string } {
  const requiredApiKey = process.env.IDX_GATEWAY_API_KEY?.trim();
  if (!requiredApiKey) {
    // Open to same-origin authenticated app requests when explicit API key is unset
    return { ok: true };
  }
  const providedKey = headers.get("x-idx-gateway-key")?.trim();
  if (providedKey && providedKey === requiredApiKey) {
    return { ok: true };
  }
  const authHeader = headers.get("authorization")?.trim();
  if (authHeader && authHeader.toLowerCase().startsWith("bearer ") && authHeader.length > 16) {
    return { ok: true };
  }
  const cookieHeader = headers.get("cookie") ?? "";
  if (cookieHeader.includes("sb-") && cookieHeader.includes("-auth-token")) {
    return { ok: true };
  }
  return { ok: false, reason: "Unauthorized: sertakan sesi Supabase atau header X-IDX-Gateway-Key." };
}

export function classifyIdxErrorKind(
  httpStatus: number | undefined,
  message: string
): IdxErrorKind {
  const lower = (message || "").toLowerCase();
  if (httpStatus === 401 || httpStatus === 403 || lower.includes("401") || lower.includes("403") || lower.includes("unauthorized") || lower.includes("forbidden") || lower.includes("cloudflare")) {
    return "auth_error";
  }
  if (httpStatus === 429 || lower.includes("429") || lower.includes("rate limit") || lower.includes("too many requests")) {
    return "rate_limited";
  }
  if (
    httpStatus === 502 ||
    httpStatus === 503 ||
    httpStatus === 504 ||
    lower.includes("http 502") ||
    lower.includes("http 503") ||
    lower.includes("http 504") ||
    lower.includes("bad gateway")
  ) {
    return "upstream_error";
  }
  if (
    lower.includes("fetch failed") ||
    lower.includes("econnrefused") ||
    lower.includes("enotfound") ||
    lower.includes("timed out") ||
    lower.includes("timeout") ||
    lower.includes("sidecar")
  ) {
    return "sidecar_down";
  }
  return "upstream_error";
}

interface SnapshotBrokerRow {
  code: string;
  name: string | null;
  kind: string | null;
  buy_lots: number;
  buy_value: number;
  buy_avg: number | null;
  sell_lots: number;
  sell_value: number;
  sell_avg: number | null;
  avg_price: number | null;
}

function extractBrokersNetFromBroksum(brok: Record<string, unknown>): SnapshotBrokerRow[] {
  const rawNet = Array.isArray(brok.brokers_net) ? brok.brokers_net : [];
  if (rawNet.length > 0) {
    return rawNet
      .filter((r): r is Record<string, unknown> => Boolean(r && typeof r === "object"))
      .map((r) => ({
        code: String(r.code ?? "").trim().toUpperCase(),
        name: typeof r.name === "string" && r.name.trim() ? r.name : null,
        kind: typeof r.kind === "string" && r.kind.trim() ? r.kind : null,
        buy_lots: Number(r.buy_lots ?? 0) || 0,
        buy_value: Number(r.buy_value ?? 0) || 0,
        buy_avg: typeof r.buy_avg === "number" ? r.buy_avg : null,
        sell_lots: Number(r.sell_lots ?? 0) || 0,
        sell_value: Number(r.sell_value ?? 0) || 0,
        sell_avg: typeof r.sell_avg === "number" ? r.sell_avg : null,
        avg_price: typeof r.avg_price === "number" ? r.avg_price : null,
      }))
      .filter((r) => Boolean(r.code));
  }

  const buyers = Array.isArray(brok.buyers) ? brok.buyers : [];
  const sellers = Array.isArray(brok.sellers) ? brok.sellers : [];
  const byCode = new Map<string, SnapshotBrokerRow>();
  for (const item of buyers) {
    if (!item || typeof item !== "object") continue;
    const r = item as Record<string, unknown>;
    const code = String(r.code ?? "").trim().toUpperCase();
    if (!code) continue;
    const avg = typeof r.average_price === "number" ? r.average_price : null;
    const prev = byCode.get(code);
    if (prev) {
      prev.buy_lots += Number(r.lots ?? 0) || 0;
      prev.buy_value += Number(r.value ?? 0) || 0;
      if (prev.buy_avg == null) prev.buy_avg = avg;
    } else {
      byCode.set(code, {
        code,
        name: typeof r.name === "string" && r.name.trim() ? r.name : null,
        kind: typeof r.kind === "string" && r.kind.trim() ? r.kind : null,
        buy_lots: Number(r.lots ?? 0) || 0,
        buy_value: Number(r.value ?? 0) || 0,
        buy_avg: avg,
        sell_lots: 0,
        sell_value: 0,
        sell_avg: null,
        avg_price: avg,
      });
    }
  }
  for (const item of sellers) {
    if (!item || typeof item !== "object") continue;
    const r = item as Record<string, unknown>;
    const code = String(r.code ?? "").trim().toUpperCase();
    if (!code) continue;
    const avg = typeof r.average_price === "number" ? r.average_price : null;
    const prev = byCode.get(code);
    if (prev) {
      prev.sell_lots += Number(r.lots ?? 0) || 0;
      prev.sell_value += Number(r.value ?? 0) || 0;
      if (prev.sell_avg == null) prev.sell_avg = avg;
      if (!prev.name && typeof r.name === "string" && r.name.trim()) prev.name = r.name;
      if (!prev.kind && typeof r.kind === "string" && r.kind.trim()) prev.kind = r.kind;
    } else {
      byCode.set(code, {
        code,
        name: typeof r.name === "string" && r.name.trim() ? r.name : null,
        kind: typeof r.kind === "string" && r.kind.trim() ? r.kind : null,
        buy_lots: 0,
        buy_value: 0,
        buy_avg: null,
        sell_lots: Number(r.lots ?? 0) || 0,
        sell_value: Number(r.value ?? 0) || 0,
        sell_avg: avg,
        avg_price: avg,
      });
    }
  }
  return Array.from(byCode.values());
}

const CONFIRMED_FOREIGN_BROKERS = new Set([
  "AK",
  "BK",
  "KZ",
  "RX",
  "ZP",
  "YU",
  "DP",
  "FS",
  "AI",
  "YP",
  "KK",
  "AG",
  "LS",
]);

function normalizeFlowFilter(raw: string | null | undefined): "all" | "accumulation" | "distribution" {
  const f = (raw ?? "all").trim().toLowerCase();
  if (f === "accumulation" || f === "akumulasi" || f === "acc" || f === "buy") return "accumulation";
  if (f === "distribution" || f === "distribusi" || f === "dist" || f === "sell") return "distribution";
  return "all";
}

function matchesBrokerInvestor(kind: string | null | undefined, code: string, investor: string): boolean {
  const inv = (investor || "all").trim().toLowerCase();
  if (inv === "all") return true;
  const k = (kind ?? "").trim().toLowerCase();
  const isForeign = k === "foreign" || (!k && CONFIRMED_FOREIGN_BROKERS.has(code.toUpperCase()));
  if (inv === "foreign") return isForeign;
  if (inv === "domestic") return !isForeign;
  return true;
}

function matchesFlowStatus(status: string, flow: string): boolean {
  const nf = normalizeFlowFilter(flow);
  if (nf === "all") return true;
  if (nf === "accumulation") return status === "AKUMULASI";
  if (nf === "distribution") return status === "DISTRIBUSI";
  return true;
}

function payloadMatchesPeriodAndInvestor(
  p: Record<string, unknown> | undefined,
  period: string | null,
  investor: string
): boolean {
  if (!p || typeof p !== "object") return false;
  const brok = p.broksum && typeof p.broksum === "object" ? (p.broksum as Record<string, unknown>) : null;
  const acc =
    p.accumulation_score && typeof p.accumulation_score === "object"
      ? (p.accumulation_score as Record<string, unknown>)
      : null;

  const recInv = String(brok?.investor ?? "all").trim().toLowerCase();
  if (recInv !== investor) return false;

  if (period) {
    const want = period.trim().toLowerCase();
    const recPeriod = String(brok?.period ?? acc?.period ?? "").trim().toLowerCase();
    if (recPeriod) {
      return recPeriod === want;
    }
    const rFrom = typeof brok?.from === "string" ? brok.from : "";
    const rTo = typeof brok?.to === "string" ? brok.to : "";
    if (rFrom && rTo) {
      const days = Math.round((Date.parse(`${rTo}T00:00:00Z`) - Date.parse(`${rFrom}T00:00:00Z`)) / 86_400_000);
      if (want === "1d") return days <= 2;
      if (want === "1w") return days >= 3 && days <= 10;
      if (want === "1m") return days >= 20 && days <= 40;
      if (want === "3m") return days >= 75 && days <= 105;
    }
    return false;
  }
  return true;
}

/**
 * Pure deterministic aggregator turning cached per-ticker `broksum` snapshots into the
 * all-broker activity leaderboard (`mode="brokers"`) without any upstream fan-out.
 */
export function aggregateBrokersLeaderboardFromSnapshots(
  records: Array<Record<string, unknown>>,
  opts: {
    period?: string;
    investor?: string;
    flow?: string;
    limit?: number;
    stale?: boolean;
    warnings?: string[];
  } = {}
): Record<string, unknown> | null {
  const vInvestor = (opts.investor ?? "all").trim().toLowerCase();
  const vFlow = normalizeFlowFilter(opts.flow);
  const byCode = new Map<
    string,
    {
      code: string;
      name: string | null;
      kind: string | null;
      buy_value: number;
      sell_value: number;
      buy_lots: number;
      sell_lots: number;
      tickers: Set<string>;
      moves: Array<{ ticker: string; net_value: number }>;
    }
  >();
  const scannedTickers = new Set<string>();
  const providers = new Set<string>();
  const fromDates: string[] = [];
  const toDates: string[] = [];
  let latestAsOf = "";

  for (const rec of records) {
    if (!rec || typeof rec !== "object") continue;
    if (rec.mode === "broker" || rec.mode === "brokers") continue;
    const ticker = String(rec.ticker ?? "").trim().toUpperCase();
    const brok = rec.broksum;
    if (!ticker || scannedTickers.has(ticker) || !brok || typeof brok !== "object") continue;
    const brokObj = brok as Record<string, unknown>;
    const rows = extractBrokersNetFromBroksum(brokObj);
    if (rows.length === 0) continue;

    scannedTickers.add(ticker);
    if (typeof rec.source_provider === "string" && rec.source_provider.trim()) {
      providers.add(rec.source_provider.trim());
    }
    const asOf = typeof rec.as_of === "string" ? rec.as_of : "";
    if (asOf > latestAsOf) latestAsOf = asOf;
    if (typeof brokObj.from === "string" && brokObj.from) fromDates.push(brokObj.from);
    if (typeof brokObj.to === "string" && brokObj.to) toDates.push(brokObj.to);

    for (const row of rows) {
      const netVal = row.buy_value - row.sell_value;
      const entry = byCode.get(row.code) ?? {
        code: row.code,
        name: row.name,
        kind: row.kind,
        buy_value: 0,
        sell_value: 0,
        buy_lots: 0,
        sell_lots: 0,
        tickers: new Set<string>(),
        moves: [],
      };
      if (!entry.name && row.name) entry.name = row.name;
      if (!entry.kind && row.kind) entry.kind = row.kind;
      entry.buy_value += row.buy_value;
      entry.sell_value += row.sell_value;
      entry.buy_lots += row.buy_lots;
      entry.sell_lots += row.sell_lots;
      entry.tickers.add(ticker);
      entry.moves.push({ ticker, net_value: netVal });
      byCode.set(row.code, entry);
    }
  }

  if (scannedTickers.size === 0 || byCode.size === 0) return null;

  const brokers = Array.from(byCode.values())
    .filter((entry) => matchesBrokerInvestor(entry.kind, entry.code, vInvestor))
    .map((entry) => {
      const totalVal = entry.buy_value + entry.sell_value;
      const netVal = entry.buy_value - entry.sell_value;
      const totalLots = entry.buy_lots + entry.sell_lots;
      const netLots = entry.buy_lots - entry.sell_lots;
      const ratio = totalVal > 0 ? netVal / totalVal : 0;
      const status = ratio >= 0.05 ? "AKUMULASI" : ratio <= -0.05 ? "DISTRIBUSI" : "NETRAL";
      const sortedMoves = [...entry.moves].sort((a, b) => Math.abs(b.net_value) - Math.abs(a.net_value));
      const topBuy = sortedMoves.filter((m) => m.net_value > 0).slice(0, 3).map((m) => m.ticker);
      const topSell = sortedMoves.filter((m) => m.net_value < 0).slice(0, 3).map((m) => m.ticker);
      return {
        rank: 0,
        code: entry.code,
        name: entry.name,
        kind: entry.kind,
        buy_value: Math.round(entry.buy_value * 100) / 100,
        sell_value: Math.round(entry.sell_value * 100) / 100,
        total_value: Math.round(totalVal * 100) / 100,
        net_value: Math.round(netVal * 100) / 100,
        buy_lots: Math.round(entry.buy_lots * 100) / 100,
        sell_lots: Math.round(entry.sell_lots * 100) / 100,
        total_lots: Math.round(totalLots * 100) / 100,
        net_lots: Math.round(netLots * 100) / 100,
        active_stocks: entry.tickers.size,
        top_buy_tickers: topBuy,
        top_sell_tickers: topSell,
        status,
      };
    })
    .filter((b) => matchesFlowStatus(b.status, vFlow));

  brokers.sort((a, b) => b.total_value - a.total_value);
  brokers.forEach((b, idx) => {
    b.rank = idx + 1;
  });

  fromDates.sort();
  toDates.sort();
  const limit = Math.max(1, Math.min(100, opts.limit ?? 50));

  return {
    endpoint: "broksum",
    mode: "brokers",
    as_of: latestAsOf || new Date().toISOString(),
    source_provider: providers.size > 0 ? Array.from(providers).join("+") : "snapshot",
    cached: true,
    stale: Boolean(opts.stale),
    warnings: [
      ...(opts.warnings ?? []),
      `Leaderboard broker diagregasi instan dari ${scannedTickers.size} snapshot broksum emiten ter-cache (tanpa fan-out 100 saham sinkron).`,
    ],
    meta: {
      period: opts.period ?? "1w",
      investor: vInvestor,
      flow: vFlow,
      from: fromDates[0] ?? null,
      to: toDates[toDates.length - 1] ?? null,
      scanned_stocks: scannedTickers.size,
      total_brokers: brokers.length,
    },
    brokers: brokers.slice(0, limit),
  };
}

/**
 * Pure deterministic extractor building a single broker's accumulated/distributed stocks
 * (`mode="broker"`) directly from cached per-ticker `broksum` snapshots.
 */
export function extractBrokerStocksFromSnapshots(
  brokerCode: string,
  records: Array<Record<string, unknown>>,
  opts: {
    period?: string;
    investor?: string;
    flow?: string;
    limit?: number;
    stale?: boolean;
    warnings?: string[];
  } = {}
): Record<string, unknown> | null {
  const code = brokerCode.trim().toUpperCase();
  const vInvestor = (opts.investor ?? "all").trim().toLowerCase();
  const vFlow = normalizeFlowFilter(opts.flow);
  const seenTickers = new Set<string>();
  const providers = new Set<string>();
  const fromDates: string[] = [];
  const toDates: string[] = [];
  let latestAsOf = "";
  let brokerName: string | null = null;
  let totalBought = 0;
  let totalSold = 0;
  const stocks: Array<Record<string, unknown>> = [];

  for (const rec of records) {
    if (!rec || typeof rec !== "object") continue;
    if (rec.mode === "broker" || rec.mode === "brokers") continue;
    const ticker = String(rec.ticker ?? "").trim().toUpperCase();
    const brok = rec.broksum;
    if (!ticker || seenTickers.has(ticker) || !brok || typeof brok !== "object") continue;
    const brokObj = brok as Record<string, unknown>;
    const rows = extractBrokersNetFromBroksum(brokObj);
    if (rows.length === 0) continue;

    seenTickers.add(ticker);
    if (typeof rec.source_provider === "string" && rec.source_provider.trim()) {
      providers.add(rec.source_provider.trim());
    }
    const asOf = typeof rec.as_of === "string" ? rec.as_of : "";
    if (asOf > latestAsOf) latestAsOf = asOf;
    if (typeof brokObj.from === "string" && brokObj.from) fromDates.push(brokObj.from);
    if (typeof brokObj.to === "string" && brokObj.to) toDates.push(brokObj.to);

    const hit = rows.find((r) => r.code === code);
    if (!hit) continue;
    if (!brokerName && hit.name) brokerName = hit.name;

    const netVal = hit.buy_value - hit.sell_value;
    const netLots = hit.buy_lots - hit.sell_lots;
    const gross = hit.buy_value + hit.sell_value;
    const stockTotal = Number(brokObj.total_value ?? 0) || 0;
    const sharePct = stockTotal > 0 ? Math.round((gross / (2 * stockTotal)) * 10_000) / 100 : null;
    const ratio = gross > 0 ? netVal / gross : 0;
    const status = ratio >= 0.05 ? "AKUMULASI" : ratio <= -0.05 ? "DISTRIBUSI" : "NETRAL";
    if (!matchesFlowStatus(status, vFlow)) continue;

    const quoteObj =
      rec.quote && typeof rec.quote === "object" ? (rec.quote as Record<string, unknown>) : null;

    totalBought += hit.buy_value;
    totalSold += hit.sell_value;
    stocks.push({
      ticker,
      name: (typeof quoteObj?.name === "string" ? quoteObj.name : null) ?? (typeof brokObj.name === "string" ? brokObj.name : null),
      buy_lots: Math.round(hit.buy_lots * 100) / 100,
      buy_value: Math.round(hit.buy_value * 100) / 100,
      buy_avg: hit.buy_avg,
      buy_rank: null,
      sell_lots: Math.round(hit.sell_lots * 100) / 100,
      sell_value: Math.round(hit.sell_value * 100) / 100,
      sell_avg: hit.sell_avg,
      sell_rank: null,
      net_lots: Math.round(netLots * 100) / 100,
      net_value: Math.round(netVal * 100) / 100,
      average_price: hit.avg_price ?? hit.buy_avg ?? hit.sell_avg,
      share_pct: sharePct,
      status,
    });
  }

  if (seenTickers.size === 0) return null;

  stocks.sort((a, b) => Math.abs(Number(b.net_value ?? 0)) - Math.abs(Number(a.net_value ?? 0)));
  fromDates.sort();
  toDates.sort();
  const limit = Math.max(1, Math.min(100, opts.limit ?? 50));

  return {
    endpoint: "broksum",
    mode: "broker",
    as_of: latestAsOf || new Date().toISOString(),
    source_provider: providers.size > 0 ? Array.from(providers).join("+") : "snapshot",
    cached: true,
    stale: Boolean(opts.stale),
    warnings: [
      ...(opts.warnings ?? []),
      `Portofolio broker ${code} diagregasi dari ${seenTickers.size} snapshot broksum emiten ter-cache di Supabase.`,
    ],
    broker: {
      code,
      name: brokerName,
      period: opts.period ?? "1w",
      investor: vInvestor,
      flow: vFlow,
      from: fromDates[0] ?? null,
      to: toDates[toDates.length - 1] ?? null,
      scanned: seenTickers.size,
      checked: seenTickers.size,
      bought_value: Math.round(totalBought * 100) / 100,
      sold_value: Math.round(totalSold * 100) / 100,
      net_value: Math.round((totalBought - totalSold) * 100) / 100,
    },
    stocks: stocks.slice(0, limit),
  };
}

async function fetchSupabaseSnapshot(
  endpoint: IdxGatewayEndpoint,
  ticker: string | null,
  brokerMode: "ticker" | "broker" | "brokers",
  brokerCode: string | null,
  period: string | null,
  investor: string,
  flow: string,
  limit: number,
  allowStaleFallback: boolean,
  userAuthHeader: string | null,
  fetchFn: typeof fetch
): Promise<{ payload: Record<string, unknown>; fresh: boolean } | null> {
  const supaUrl = process.env.NEXT_PUBLIC_SUPABASE_URL?.trim();
  const anonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY?.trim();
  if (!supaUrl || !anonKey) return null;

  const base = supaUrl.replace(/\/$/, "");
  const headers: Record<string, string> = {
    apikey: anonKey,
    Accept: "application/json",
  };
  if (userAuthHeader) {
    headers.Authorization = userAuthHeader;
  }

  type SnapshotRow = {
    cache_key?: string;
    ticker?: string | null;
    payload_json?: Record<string, unknown>;
    ttl_seconds?: number;
    updated_at?: string;
  };

  const queryRows = async (extra: Record<string, string>): Promise<SnapshotRow[]> => {
    const params = new URLSearchParams({
      select: "cache_key,ticker,payload_json,as_of,source_provider,ttl_seconds,updated_at",
      endpoint: `eq.${endpoint}`,
      order: "updated_at.desc",
      ...extra,
    });
    const resp = await fetchFn(`${base}/rest/v1/idx_sidecar_snapshots?${params.toString()}`, {
      method: "GET",
      headers,
      signal: AbortSignal.timeout(4500),
    });
    if (!resp.ok) return [];
    const data = (await resp.json()) as SnapshotRow[];
    return Array.isArray(data) ? data : [];
  };

  const vInvestor = (investor || "all").trim().toLowerCase();
  const vFlow = normalizeFlowFilter(flow);

  try {
    // Special fast path for `broksum` `mode=brokers` (leaderboard) and `mode=broker` (single broker)
    if (endpoint === "broksum" && (brokerMode === "brokers" || (brokerMode === "broker" && brokerCode))) {
      const nullTickerRows = await queryRows({ ticker: "is.null", limit: "25" });
      if (brokerMode === "brokers") {
        const directMatch = nullTickerRows.find((r) => {
          const p = r.payload_json;
          if (!p || p.mode !== "brokers" || !Array.isArray(p.brokers)) return false;
          const meta = p.meta && typeof p.meta === "object" ? (p.meta as Record<string, unknown>) : null;
          if (period && String(meta?.period ?? "").toLowerCase() !== period.toLowerCase()) {
            return false;
          }
          if (String(meta?.investor ?? "all").toLowerCase() !== vInvestor) {
            return false;
          }
          if (String(meta?.flow ?? "all").toLowerCase() !== vFlow) {
            return false;
          }
          return true;
        });
        if (directMatch?.payload_json) {
          const updatedMs = directMatch.updated_at ? Date.parse(directMatch.updated_at) : 0;
          const ttlMs = Math.max(60, Number(directMatch.ttl_seconds ?? 900)) * 1000;
          const fresh = updatedMs > 0 && Date.now() - updatedMs < ttlMs;
          const payload = structuredClone(directMatch.payload_json);
          payload.cached = true;
          payload.stale = !fresh;
          if (!fresh) {
            payload.error_kind = "stale_cache";
            payload.fallback_reason = "supabase_snapshot_fallback";
          }
          return { payload, fresh };
        }
      } else if (brokerMode === "broker" && brokerCode) {
        const target = brokerCode.toUpperCase();
        const brokerRow = nullTickerRows.find((r) => {
          const p = r.payload_json;
          const b =
            p && typeof p.broker === "object" && p.broker !== null
              ? (p.broker as Record<string, unknown>)
              : null;
          if (String(b?.code ?? "").toUpperCase() !== target) return false;
          if (period && String(b?.period ?? "").toLowerCase() !== period.toLowerCase()) {
            return false;
          }
          if (String(b?.investor ?? "all").toLowerCase() !== vInvestor) {
            return false;
          }
          if (String(b?.flow ?? "all").toLowerCase() !== vFlow) {
            return false;
          }
          return true;
        });
        if (brokerRow?.payload_json) {
          const updatedMs = brokerRow.updated_at ? Date.parse(brokerRow.updated_at) : 0;
          const ttlMs = Math.max(60, Number(brokerRow.ttl_seconds ?? 900)) * 1000;
          const fresh = updatedMs > 0 && Date.now() - updatedMs < ttlMs;
          const payload = structuredClone(brokerRow.payload_json);
          payload.cached = true;
          payload.stale = !fresh;
          if (!fresh) {
            payload.error_kind = "stale_cache";
            payload.fallback_reason = "supabase_snapshot_fallback";
          }
          return { payload, fresh };
        }
      }

      // Aggregate directly from cached per-ticker broksum snapshots matching period & investor
      const tickerRows = await queryRows({ ticker: "not.is.null", limit: "80" });
      if (tickerRows.length === 0) return null;
      const matchedRows = tickerRows.filter((r) =>
        payloadMatchesPeriodAndInvestor(r.payload_json, period, vInvestor)
      );
      const useRows = matchedRows.length > 0 ? matchedRows : allowStaleFallback ? tickerRows : [];
      if (useRows.length === 0) return null;

      const payloads = useRows
        .map((r) => r.payload_json)
        .filter((p): p is Record<string, unknown> => Boolean(p && typeof p === "object"));
      const newestUpdatedMs = useRows.reduce((maxMs, r) => {
        const t = r.updated_at ? Date.parse(r.updated_at) : 0;
        return t > maxMs ? t : maxMs;
      }, 0);
      const refTtlMs = Math.max(900, Number(useRows[0]?.ttl_seconds ?? 1800)) * 1000;
      const fresh = matchedRows.length > 0 && newestUpdatedMs > 0 && Date.now() - newestUpdatedMs < refTtlMs;

      const aggregated =
        brokerMode === "brokers"
          ? aggregateBrokersLeaderboardFromSnapshots(payloads, {
              period: period ?? "1w",
              investor: vInvestor,
              flow: vFlow,
              limit,
              stale: !fresh,
            })
          : extractBrokerStocksFromSnapshots(brokerCode!, payloads, {
              period: period ?? "1w",
              investor: vInvestor,
              flow: vFlow,
              limit,
              stale: !fresh,
            });
      if (!aggregated) return null;
      if (!fresh) {
        aggregated.error_kind = "stale_cache";
        aggregated.fallback_reason = "supabase_aggregated_snapshot_fallback";
      }
      return { payload: aggregated, fresh };
    }

    const rows = await queryRows(
      ticker ? { ticker: `eq.${ticker}`, limit: "25" } : { limit: "15" }
    );
    if (rows.length === 0) return null;

    let match: SnapshotRow | undefined;
    if (endpoint === "broksum" && ticker) {
      match = rows.find((r) => payloadMatchesPeriodAndInvestor(r.payload_json, period, vInvestor));
      if (!match && allowStaleFallback) {
        match = rows[0];
      }
    } else {
      match = rows[0];
    }

    if (!match?.payload_json) return null;
    const updatedMs = match.updated_at ? Date.parse(match.updated_at) : 0;
    const ttlMs = Math.max(60, Number(match.ttl_seconds ?? 900)) * 1000;
    const exactScopeMatch =
      endpoint !== "broksum" || !ticker || payloadMatchesPeriodAndInvestor(match.payload_json, period, vInvestor);
    const fresh = exactScopeMatch && updatedMs > 0 && Date.now() - updatedMs < ttlMs;
    const payload = structuredClone(match.payload_json);
    if (endpoint === "broksum" && vFlow !== "all" && payload.broksum && typeof payload.broksum === "object") {
      const brokObj = payload.broksum as Record<string, unknown>;
      if (Array.isArray(brokObj.brokers_net)) {
        brokObj.brokers_net = brokObj.brokers_net.filter(
          (r) => r && typeof r === "object" && matchesFlowStatus(String((r as Record<string, unknown>).status ?? ""), vFlow)
        );
      }
      brokObj.flow = vFlow;
    }
    payload.cached = true;
    payload.stale = !fresh;
    if (!fresh) {
      payload.error_kind = "stale_cache";
      payload.fallback_reason = "supabase_snapshot_fallback";
    }
    return { payload, fresh };
  } catch {
    return null;
  }
}

/**
 * On-demand RPC relay via `public.idx_sidecar_requests` connecting Vercel to the user's
 * local Docker `idx-sidecar` (with Stockbit session) securely via Supabase without any
 * open local port. Fails fast (~4s) if local sidecar is offline or table is not yet created.
 */
export async function executeSupabaseSidecarRelay(opts: {
  endpoint: IdxGatewayEndpoint;
  queryParams: Record<string, string | null | undefined>;
  userAuthHeader: string | null;
  fetchFn: typeof fetch;
  claimTimeoutMs?: number;
  totalTimeoutMs?: number;
  pollIntervalMs?: number;
}): Promise<Record<string, unknown> | null> {
  const supaUrl = process.env.NEXT_PUBLIC_SUPABASE_URL?.trim();
  const anonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY?.trim();
  if (!supaUrl || !anonKey || !opts.userAuthHeader) return null;

  const base = supaUrl.replace(/\/$/, "");
  const headers: Record<string, string> = {
    apikey: anonKey,
    Authorization: opts.userAuthHeader,
    Accept: "application/json",
    "Content-Type": "application/json",
  };

  const cleanParams: Record<string, string> = {};
  for (const [k, v] of Object.entries(opts.queryParams)) {
    if (v !== undefined && v !== null && v !== "") cleanParams[k] = v;
  }

  let reqId: string | null = null;
  try {
    const insertResp = await opts.fetchFn(`${base}/rest/v1/idx_sidecar_requests`, {
      method: "POST",
      headers: { ...headers, Prefer: "return=representation" },
      body: JSON.stringify({
        endpoint: opts.endpoint,
        query_params: cleanParams,
        status: "pending",
      }),
      signal: AbortSignal.timeout(4000),
    });
    if (!insertResp.ok) {
      // Table not migrated yet or RLS denied -> fail fast so fallback proceeds
      return null;
    }
    const inserted = (await insertResp.json()) as Array<{ id?: string }>;
    reqId = inserted?.[0]?.id ?? null;
    if (!reqId) return null;
  } catch {
    return null;
  }

  const claimTimeoutMs = opts.claimTimeoutMs ?? 4500;
  const totalTimeoutMs =
    opts.totalTimeoutMs ??
    (opts.queryParams.mode === "broker" || opts.queryParams.mode === "brokers" ? 22_000 : 16_000);
  const pollIntervalMs = opts.pollIntervalMs ?? 450;
  const startedAt = Date.now();

  while (Date.now() - startedAt < totalTimeoutMs) {
    await new Promise((r) => setTimeout(r, pollIntervalMs));
    try {
      const pollResp = await opts.fetchFn(
        `${base}/rest/v1/idx_sidecar_requests?select=status,response_json,error_message&id=eq.${encodeURIComponent(
          reqId
        )}&limit=1`,
        {
          method: "GET",
          headers,
          signal: AbortSignal.timeout(4000),
        }
      );
      if (!pollResp.ok) return null;
      const rows = (await pollResp.json()) as Array<{
        status?: string;
        response_json?: Record<string, unknown> | null;
        error_message?: string | null;
      }>;
      const row = rows?.[0];
      if (!row) return null;
      if (row.status === "completed" && row.response_json) {
        return row.response_json;
      }
      if (row.status === "error") {
        // Sidecar responded with an error; let direct fallback / stale snapshot try next
        return null;
      }
      // If still unclaimed ('pending') after claimTimeoutMs -> local Docker sidecar is offline
      if (row.status === "pending" && Date.now() - startedAt >= claimTimeoutMs) {
        return null;
      }
    } catch {
      return null;
    }
  }
  return null;
}

export interface ProxyGatewayOptions {
  endpoint: IdxGatewayEndpoint;
  queryParams: Record<string, string | null | undefined>;
  ticker?: string | null;
  forceRefresh?: boolean;
  clientKey?: string;
  requestHeaders?: Headers;
  runtime?: IdxGatewayRuntime;
  fetchFn?: typeof fetch;
  sidecarUrl?: string;
  internalToken?: string;
  timeoutMs?: number;
  /** Tier-2 direct server-side free provider (IPOT/Yahoo) used when sidecar is unset/unreachable. */
  directFallback?: () => Promise<Record<string, unknown> | null>;
}

export interface ProxyGatewayResult {
  status: number;
  body: Record<string, unknown>;
  headers: Record<string, string>;
}

/**
 * Full resilient gateway execution pipeline:
 *   Auth -> Rate Limit -> Fresh Memory Cache -> Request Coalescing
 *   -> Tier 1a: Internal Sidecar HTTP (when `IDX_SIDECAR_URL` is configured)
 *   -> Tier 1b: Fresh Supabase Snapshot (`idx_sidecar_snapshots`, instant <150ms)
 *   -> Tier 1c: Supabase On-Demand Relay (`idx_sidecar_requests` -> local Docker sidecar w/ Stockbit)
 *   -> Tier 2:  Direct Server-Side Free Providers (IPOT / Yahoo Finance)
 *   -> Tier 3:  Stale Memory Cache / Stale Supabase Snapshot
 *   -> Categorized error (`sidecar_down` / `auth_error` / `rate_limited` / `upstream_error`).
 */
export async function executeIdxGatewayRequest(
  opts: ProxyGatewayOptions
): Promise<ProxyGatewayResult> {
  const runtime = opts.runtime ?? defaultIdxGatewayRuntime;
  const fetchFn = opts.fetchFn ?? fetch;

  if (opts.requestHeaders) {
    const auth = checkGatewayAuth(opts.requestHeaders);
    if (!auth.ok) {
      return {
        status: 401,
        body: {
          error: "unauthorized",
          error_kind: "auth_error",
          message: auth.reason ?? "Unauthorized",
        },
        headers: { "Cache-Control": "no-store" },
      };
    }
  }

  const rl = runtime.checkRateLimit(opts.clientKey ?? "anonymous");
  if (!rl.allowed) {
    return {
      status: 429,
      body: {
        error: "rate_limited",
        error_kind: "rate_limited",
        message: "Terlalu banyak permintaan ke API IDX. Coba lagi sebentar.",
        retry_after_secs: rl.retryAfterSec,
      },
      headers: {
        "Cache-Control": "no-store",
        "Retry-After": String(rl.retryAfterSec),
      },
    };
  }

  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(opts.queryParams).sort(([a], [b]) => a.localeCompare(b))) {
    if (v !== undefined && v !== null && v !== "") {
      qs.set(k, v);
    }
  }
  const cacheKey = `${opts.endpoint}?${qs.toString()}`;
  const cached = runtime.getCached(cacheKey);
  if (cached && cached.fresh && !opts.forceRefresh) {
    const body = ensureCanonicalContract(
      {
        ...structuredClone(cached.slot.payload),
        cached: true,
        stale: false,
      },
      opts.ticker ?? undefined
    );
    return {
      status: 200,
      body,
      headers: {
        "Cache-Control": "private, max-age=30",
        "X-IDX-Cache": "HIT",
        "X-RateLimit-Remaining": String(rl.remaining),
      },
    };
  }

  const configuredSidecar = (opts.sidecarUrl ?? process.env.IDX_SIDECAR_URL ?? "").trim().replace(/\/$/, "");
  const internalToken = opts.internalToken ?? process.env.IDX_SIDECAR_INTERNAL_TOKEN?.trim() ?? "";
  const timeoutMs = opts.timeoutMs ?? 20_000;
  const userAuthHeader = opts.requestHeaders?.get("authorization") ?? null;
  const rawMode = (opts.queryParams.mode ?? "ticker").toLowerCase();
  const brokerMode: "ticker" | "broker" | "brokers" =
    rawMode === "brokers" ? "brokers" : rawMode === "broker" ? "broker" : "ticker";
  const brokerCode =
    opts.endpoint === "broksum" && brokerMode === "broker"
      ? opts.queryParams.broker ?? null
      : null;
  const periodParam = opts.queryParams.period ?? null;
  const investorParam = (opts.queryParams.investor ?? opts.queryParams.investor_type ?? "all").toLowerCase();
  const flowParam = (opts.queryParams.flow ?? opts.queryParams.flow_type ?? "all").toLowerCase();
  const limitParam = Math.max(1, Math.min(100, Number(opts.queryParams.limit ?? 50) || 50));
  let cacheSourceTag = "MISS";

  try {
    const payload = await runtime.coalesce(cacheKey, async () => {
      let sidecarErr: (Error & { httpStatus?: number; body?: Record<string, unknown> }) | null = null;

      // Tier 1a: Call internal `idx-sidecar` HTTP directly when configured
      if (configuredSidecar) {
        const targetUrl = `${configuredSidecar}/internal/idx/${opts.endpoint}${
          qs.toString() ? `?${qs.toString()}` : ""
        }`;
        const reqHeaders: Record<string, string> = { Accept: "application/json" };
        if (internalToken) {
          reqHeaders["X-Internal-Token"] = internalToken;
        }

        const sidecarTimeoutMs = opts.directFallback ? Math.min(timeoutMs, 3500) : timeoutMs;
        const maxAttempts = opts.directFallback ? 1 : 2;

        for (let attempt = 0; attempt < maxAttempts; attempt++) {
          try {
            const resp = await fetchFn(targetUrl, {
              method: "GET",
              headers: reqHeaders,
              signal: AbortSignal.timeout(sidecarTimeoutMs),
            });
            const data = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
            if (resp.ok) {
              const ttlMs = getGatewayTtlMs(opts.endpoint);
              runtime.setCached(cacheKey, data, ttlMs);
              return data;
            }
            const err = new Error(String(data.message ?? `Sidecar HTTP ${resp.status}`)) as Error & {
              httpStatus?: number;
              body?: Record<string, unknown>;
            };
            err.httpStatus = resp.status;
            err.body = data;
            if (resp.status === 400 || resp.status === 404) {
              throw err;
            }
            sidecarErr = err;
          } catch (err) {
            const typed = err as Error & { httpStatus?: number; body?: Record<string, unknown> };
            if (typed.httpStatus === 400 || typed.httpStatus === 404) {
              throw err;
            }
            sidecarErr =
              err instanceof Error
                ? typed
                : (new Error(String(err)) as Error & { httpStatus?: number; body?: Record<string, unknown> });
          }
        }
      }

      // Tier 1b: Fresh Supabase snapshot mirrored by local `idx-sidecar` (Stockbit/IPOT/KSEI)
      // Strictly requires exact (period, investor) match — never serves mismatched period/investor!
      const hasCustomDateFilter = Boolean(opts.queryParams.from || opts.queryParams.to || opts.queryParams.date);
      if (!configuredSidecar && !opts.forceRefresh && !hasCustomDateFilter) {
        const supaHit = await fetchSupabaseSnapshot(
          opts.endpoint,
          opts.ticker ?? null,
          brokerMode,
          brokerCode,
          periodParam,
          investorParam,
          flowParam,
          limitParam,
          false,
          userAuthHeader,
          fetchFn
        );
        if (supaHit && supaHit.fresh) {
          cacheSourceTag = "SUPABASE-FRESH";
          const ttlMs = getGatewayTtlMs(opts.endpoint);
          runtime.setCached(cacheKey, supaHit.payload, ttlMs);
          return supaHit.payload;
        }
      }

      // Tier 1c: On-demand Supabase relay -> local Docker `idx-sidecar` (uses Stockbit session!)
      if (!configuredSidecar && userAuthHeader) {
        const relayData = await executeSupabaseSidecarRelay({
          endpoint: opts.endpoint,
          queryParams: opts.queryParams,
          userAuthHeader,
          fetchFn,
        });
        if (relayData) {
          cacheSourceTag = "SIDECAR-RELAY";
          const ttlMs = getGatewayTtlMs(opts.endpoint);
          runtime.setCached(cacheKey, relayData, ttlMs);
          return relayData;
        }
      }

      // Tier 2: Direct server-side free IDX provider (IPOT / Yahoo Finance)
      if (opts.directFallback) {
        try {
          const directPayload = await opts.directFallback();
          if (directPayload) {
            cacheSourceTag = "DIRECT-SERVER";
            const ttlMs = getGatewayTtlMs(opts.endpoint);
            runtime.setCached(cacheKey, directPayload, ttlMs);
            return directPayload;
          }
        } catch (directErr) {
          const typedDirect = directErr as Error & { httpStatus?: number };
          if (typedDirect.httpStatus === 404) {
            throw typedDirect;
          }
          if (!sidecarErr) {
            sidecarErr =
              directErr instanceof Error
                ? (directErr as Error & { httpStatus?: number; body?: Record<string, unknown> })
                : (new Error(String(directErr)) as Error & { httpStatus?: number; body?: Record<string, unknown> });
          }
        }
      }

      throw sidecarErr ?? new Error("Layanan sidecar IDX belum dikonfigurasi dan provider langsung tidak merespons.");
    });

    return {
      status: 200,
      body: ensureCanonicalContract(payload, opts.ticker ?? undefined),
      headers: {
        "Cache-Control": "private, max-age=30",
        "X-IDX-Cache": cacheSourceTag,
        "X-RateLimit-Remaining": String(rl.remaining),
      },
    };
  } catch (err) {
    const typed = err as Error & { httpStatus?: number; body?: Record<string, unknown> };
    if (typed.httpStatus === 400 || typed.httpStatus === 404) {
      return {
        status: typed.httpStatus,
        body: typed.body ?? {
          error: typed.httpStatus === 404 ? "not_found" : "validation_error",
          error_kind: "validation_error",
          message: typed.message,
        },
        headers: { "Cache-Control": "no-store" },
      };
    }

    const errorKind = classifyIdxErrorKind(typed.httpStatus, typed.message);

    // Tier 3a: Stale in-memory snapshot
    const staleSlot = runtime.getCached(cacheKey);
    if (staleSlot) {
      const stalePayload = ensureCanonicalContract(
        {
          ...structuredClone(staleSlot.slot.payload),
          cached: true,
          stale: true,
          error_kind: "stale_cache",
          fallback_reason: `${errorKind}: ${typed.message}`,
          warnings: [
            ...(Array.isArray(staleSlot.slot.payload.warnings)
              ? (staleSlot.slot.payload.warnings as string[])
              : []),
            `Menampilkan snapshot cache terakhir karena upstream IDX sedang gagal (${errorKind}): ${typed.message}`,
          ],
        },
        opts.ticker ?? undefined
      );
      return {
        status: 200,
        body: stalePayload,
        headers: {
          "Cache-Control": "no-store",
          "X-IDX-Cache": "STALE-MEMORY",
          "X-RateLimit-Remaining": String(rl.remaining),
        },
      };
    }

    // Tier 3b: Stale snapshot stored in Supabase `public.idx_sidecar_snapshots`
    const supaSnap = await fetchSupabaseSnapshot(
      opts.endpoint,
      opts.ticker ?? null,
      brokerMode,
      brokerCode,
      periodParam,
      investorParam,
      flowParam,
      limitParam,
      true,
      userAuthHeader,
      fetchFn
    );
    if (supaSnap) {
      return {
        status: 200,
        body: ensureCanonicalContract(supaSnap.payload, opts.ticker ?? undefined),
        headers: {
          "Cache-Control": "no-store",
          "X-IDX-Cache": "STALE-SUPABASE",
          "X-RateLimit-Remaining": String(rl.remaining),
        },
      };
    }

    const httpStatus =
      errorKind === "rate_limited"
        ? 429
        : errorKind === "auth_error"
        ? typed.httpStatus === 401
          ? 401
          : 403
        : 502;

    return {
      status: httpStatus,
      body: {
        error: errorKind === "sidecar_down" ? "idx_sidecar_unavailable" : errorKind,
        error_kind: errorKind,
        last_updated: null,
        message:
          errorKind === "auth_error"
            ? `Akses provider IDX ditolak (401/403): ${typed.message}`
            : errorKind === "rate_limited"
            ? `Provider IDX sedang membatasi permintaan (429): ${typed.message}`
            : `Layanan sidecar & provider langsung IDX belum merespons (${typed.message}).`,
      },
      headers: { "Cache-Control": "no-store" },
    };
  }
}

export function getClientKey(headers: Headers): string {
  const fwd = headers.get("x-forwarded-for");
  if (fwd) return fwd.split(",")[0].trim() || "unknown";
  return headers.get("x-real-ip")?.trim() || "local";
}
