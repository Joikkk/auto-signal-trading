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
  | "ownership";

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

async function fetchSupabaseSnapshotFallback(
  endpoint: IdxGatewayEndpoint,
  ticker: string | null,
  userAuthHeader: string | null,
  fetchFn: typeof fetch
): Promise<Record<string, unknown> | null> {
  const supaUrl = process.env.NEXT_PUBLIC_SUPABASE_URL?.trim();
  const anonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY?.trim();
  if (!supaUrl || !anonKey) return null;

  const params = new URLSearchParams({
    select: "payload_json,as_of,source_provider,updated_at",
    endpoint: `eq.${endpoint}`,
    order: "updated_at.desc",
    limit: "1",
  });
  if (ticker) {
    params.set("ticker", `eq.${ticker}`);
  }
  const headers: Record<string, string> = {
    apikey: anonKey,
    Accept: "application/json",
  };
  if (userAuthHeader) {
    headers.Authorization = userAuthHeader;
  }

  try {
    const resp = await fetchFn(`${supaUrl.replace(/\/$/, "")}/rest/v1/idx_sidecar_snapshots?${params.toString()}`, {
      method: "GET",
      headers,
      signal: AbortSignal.timeout(4000),
    });
    if (!resp.ok) return null;
    const rows = (await resp.json()) as Array<{
      payload_json?: Record<string, unknown>;
      updated_at?: string;
    }>;
    if (!Array.isArray(rows) || rows.length === 0 || !rows[0]?.payload_json) return null;
    const payload = structuredClone(rows[0].payload_json);
    payload.cached = true;
    payload.stale = true;
    payload.fallback_reason = "supabase_snapshot_fallback";
    return payload;
  } catch {
    return null;
  }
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
}

export interface ProxyGatewayResult {
  status: number;
  body: Record<string, unknown>;
  headers: Record<string, string>;
}

/**
 * Full gateway execution pipeline:
 *   Auth -> Rate Limit -> Cache Lookup -> Request Coalescing -> Internal Sidecar Call
 *   -> Fallback (stale memory / Supabase snapshot) -> Canonical Normalization.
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
        body: { error: "unauthorized", message: auth.reason ?? "Unauthorized" },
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

  const baseUrl = (opts.sidecarUrl ?? process.env.IDX_SIDECAR_URL ?? "http://idx-sidecar:8787").replace(
    /\/$/,
    ""
  );
  const internalToken = opts.internalToken ?? process.env.IDX_SIDECAR_INTERNAL_TOKEN?.trim() ?? "";
  const timeoutMs = opts.timeoutMs ?? 20_000;

  try {
    const payload = await runtime.coalesce(cacheKey, async () => {
      const targetUrl = `${baseUrl}/internal/idx/${opts.endpoint}${qs.toString() ? `?${qs.toString()}` : ""}`;
      const reqHeaders: Record<string, string> = { Accept: "application/json" };
      if (internalToken) {
        reqHeaders["X-Internal-Token"] = internalToken;
      }

      let lastErr: Error | null = null;
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          const resp = await fetchFn(targetUrl, {
            method: "GET",
            headers: reqHeaders,
            signal: AbortSignal.timeout(timeoutMs),
          });
          const data = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
          if (resp.ok) {
            const ttlMs = getGatewayTtlMs(opts.endpoint);
            runtime.setCached(cacheKey, data, ttlMs);
            return data;
          }
          if (resp.status >= 400 && resp.status < 500 && resp.status !== 429) {
            // Validation / not_found errors shouldn't be retried
            const err = new Error(String(data.message ?? `Sidecar HTTP ${resp.status}`));
            (err as Error & { httpStatus?: number; body?: Record<string, unknown> }).httpStatus = resp.status;
            (err as Error & { httpStatus?: number; body?: Record<string, unknown> }).body = data;
            throw err;
          }
          lastErr = new Error(String(data.message ?? `Sidecar HTTP ${resp.status}`));
        } catch (err) {
          const typed = err as Error & { httpStatus?: number };
          if (typed.httpStatus && typed.httpStatus >= 400 && typed.httpStatus < 500 && typed.httpStatus !== 429) {
            throw err;
          }
          lastErr = err instanceof Error ? err : new Error(String(err));
        }
      }
      throw lastErr ?? new Error("IDX sidecar tidak merespons.");
    });

    return {
      status: 200,
      body: ensureCanonicalContract(payload, opts.ticker ?? undefined),
      headers: {
        "Cache-Control": "private, max-age=30",
        "X-IDX-Cache": "MISS",
        "X-RateLimit-Remaining": String(rl.remaining),
      },
    };
  } catch (err) {
    const typed = err as Error & { httpStatus?: number; body?: Record<string, unknown> };
    if (typed.httpStatus === 400 || typed.httpStatus === 404) {
      return {
        status: typed.httpStatus,
        body: typed.body ?? { error: "upstream_client_error", message: typed.message },
        headers: { "Cache-Control": "no-store" },
      };
    }

    // Fallback #1: Stale in-memory snapshot
    const staleSlot = runtime.getCached(cacheKey);
    if (staleSlot) {
      const stalePayload = ensureCanonicalContract(
        {
          ...structuredClone(staleSlot.slot.payload),
          cached: true,
          stale: true,
          fallback_reason: `sidecar_unavailable: ${typed.message}`,
          warnings: [
            ...(Array.isArray(staleSlot.slot.payload.warnings)
              ? (staleSlot.slot.payload.warnings as string[])
              : []),
            `Menampilkan snapshot cache terakhir karena sidecar IDX sedang gagal: ${typed.message}`,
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

    // Fallback #2: Periodic snapshot stored in Supabase `public.idx_sidecar_snapshots`
    const supaSnap = await fetchSupabaseSnapshotFallback(
      opts.endpoint,
      opts.ticker ?? null,
      opts.requestHeaders?.get("authorization") ?? null,
      fetchFn
    );
    if (supaSnap) {
      return {
        status: 200,
        body: ensureCanonicalContract(supaSnap, opts.ticker ?? undefined),
        headers: {
          "Cache-Control": "no-store",
          "X-IDX-Cache": "STALE-SUPABASE",
          "X-RateLimit-Remaining": String(rl.remaining),
        },
      };
    }

    return {
      status: 502,
      body: {
        error: "idx_sidecar_unavailable",
        message: `Layanan sidecar IDX belum tersedia dan belum ada snapshot fallback: ${typed.message}`,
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
