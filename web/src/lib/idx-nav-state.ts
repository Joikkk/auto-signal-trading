/**
 * URL query + sessionStorage persistence helpers for IDX views & Chart Back navigation.
 *
 * Strictly isolated to IDX (BEI) navigation so clicking Back from `/chart/<TICKER>?market=idx`
 * always restores the exact IDX screen (`/?market=idx&...`, `/idx-plan?...`, `/idx/broksum?...`,
 * or `/idx/compare?...`) with all active filters intact — never bouncing back to Crypto.
 */

export const IDX_RETURN_HREF_KEY = "idx_return_href_v1";
export const IDX_HOME_FILTERS_KEY = "idx_home_filters_v1";
export const IDX_PLAN_FILTERS_KEY = "idx_plan_filters_v1";

export type IdxHomeTab = "signals" | "watchlist" | "universe";

export interface IdxHomeFilterState {
  tab: IdxHomeTab;
  syariah: boolean;
  strategy: string;
  scoreMode: "combined" | "technical" | "context";
  validity: "active" | "ideal" | "all";
  minScore: number;
  q: string;
}

export const DEFAULT_IDX_HOME_FILTERS: IdxHomeFilterState = {
  tab: "signals",
  syariah: false,
  strategy: "all",
  scoreMode: "combined",
  validity: "active",
  minScore: 65,
  q: "",
};

export interface IdxPlanFilterState {
  setup: "all" | "swing" | "breakout";
  syariah: boolean;
  liquid: boolean;
  q: string;
}

export const DEFAULT_IDX_PLAN_FILTERS: IdxPlanFilterState = {
  setup: "all",
  syariah: false,
  liquid: false,
  q: "",
};

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

function getSafeSessionStorage(storage?: StorageLike | null): StorageLike | null {
  if (storage !== undefined) return storage;
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

export function serializeIdxHomeHref(filters: Partial<IdxHomeFilterState>): string {
  const f: IdxHomeFilterState = { ...DEFAULT_IDX_HOME_FILTERS, ...filters };
  const qs = new URLSearchParams();
  qs.set("market", "idx");
  if (f.tab !== "signals") qs.set("tab", f.tab);
  if (f.syariah) qs.set("syariah", "1");
  if (f.strategy && f.strategy !== "all") qs.set("strategy", f.strategy);
  if (f.scoreMode !== "combined") qs.set("scoreMode", f.scoreMode);
  if (f.validity !== "active") qs.set("validity", f.validity);
  if (f.minScore !== 65) qs.set("minScore", String(f.minScore));
  if (f.q.trim()) qs.set("q", f.q.trim());
  return `/?${qs.toString()}`;
}

export function parseIdxHomeFromSearch(search: string): {
  market: "crypto" | "idx";
  filters: IdxHomeFilterState;
  hasExplicitMarket: boolean;
} {
  const qs = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  const m = qs.get("market")?.toLowerCase();
  const market: "crypto" | "idx" = m === "idx" ? "idx" : "crypto";
  const tabRaw = qs.get("tab")?.toLowerCase();
  const tab: IdxHomeTab =
    tabRaw === "watchlist" || tabRaw === "universe" || tabRaw === "signals" ? tabRaw : "signals";
  const scoreRaw = qs.get("scoreMode")?.toLowerCase();
  const scoreMode: IdxHomeFilterState["scoreMode"] =
    scoreRaw === "technical" || scoreRaw === "context" ? scoreRaw : "combined";
  const valRaw = qs.get("validity")?.toLowerCase();
  const validity: IdxHomeFilterState["validity"] =
    valRaw === "ideal" || valRaw === "all" ? valRaw : "active";
  const minRaw = Number(qs.get("minScore"));
  const minScore = Number.isFinite(minRaw) && minRaw >= 65 && minRaw <= 95 ? minRaw : 65;

  return {
    market,
    hasExplicitMarket: m === "idx" || m === "crypto",
    filters: {
      tab,
      syariah: qs.get("syariah") === "1" || qs.get("syariah") === "true",
      strategy: qs.get("strategy") || "all",
      scoreMode,
      validity,
      minScore,
      q: qs.get("q") || "",
    },
  };
}

export function serializeIdxPlanHref(filters: Partial<IdxPlanFilterState>): string {
  const f: IdxPlanFilterState = { ...DEFAULT_IDX_PLAN_FILTERS, ...filters };
  const qs = new URLSearchParams();
  if (f.setup !== "all") qs.set("setup", f.setup);
  if (f.syariah) qs.set("syariah", "1");
  if (f.liquid) qs.set("liquid", "1");
  if (f.q.trim()) qs.set("q", f.q.trim());
  const qStr = qs.toString();
  return qStr ? `/idx-plan?${qStr}` : "/idx-plan";
}

export function parseIdxPlanFromSearch(search: string): IdxPlanFilterState {
  const qs = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  const setupRaw = qs.get("setup")?.toLowerCase();
  const setup: IdxPlanFilterState["setup"] =
    setupRaw === "swing" || setupRaw === "breakout" ? setupRaw : "all";
  return {
    setup,
    syariah: qs.get("syariah") === "1" || qs.get("syariah") === "true",
    liquid: qs.get("liquid") === "1" || qs.get("liquid") === "true",
    q: qs.get("q") || "",
  };
}

/** Validates that a returnHref is a safe internal IDX destination (prevents open redirect or crypto bleed). */
export function isValidIdxReturnHref(href: string | null | undefined): boolean {
  if (!href || !href.startsWith("/") || href.startsWith("//")) return false;
  if (href.startsWith("/idx-plan") || href.startsWith("/idx/")) return true;
  if (href.startsWith("/?") && href.includes("market=idx")) return true;
  return false;
}

export function saveIdxReturnHref(href: string, storage?: StorageLike | null): void {
  if (!isValidIdxReturnHref(href)) return;
  const s = getSafeSessionStorage(storage);
  if (!s) return;
  try {
    s.setItem(IDX_RETURN_HREF_KEY, href);
  } catch {
    // ignore quota/private-mode errors
  }
}

export function readIdxReturnHref(
  explicitFromQuery?: string | null,
  storage?: StorageLike | null,
  fallback = "/?market=idx"
): string {
  if (isValidIdxReturnHref(explicitFromQuery)) {
    return explicitFromQuery as string;
  }
  const s = getSafeSessionStorage(storage);
  if (s) {
    try {
      const stored = s.getItem(IDX_RETURN_HREF_KEY);
      if (isValidIdxReturnHref(stored)) {
        return stored as string;
      }
    } catch {
      // ignore
    }
  }
  return fallback;
}

export function saveIdxHomeFilters(filters: IdxHomeFilterState, storage?: StorageLike | null): void {
  const s = getSafeSessionStorage(storage);
  if (!s) return;
  try {
    s.setItem(IDX_HOME_FILTERS_KEY, JSON.stringify(filters));
  } catch {
    // ignore
  }
}

export function loadIdxHomeFilters(storage?: StorageLike | null): IdxHomeFilterState | null {
  const s = getSafeSessionStorage(storage);
  if (!s) return null;
  try {
    const raw = s.getItem(IDX_HOME_FILTERS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<IdxHomeFilterState>;
    return { ...DEFAULT_IDX_HOME_FILTERS, ...parsed };
  } catch {
    return null;
  }
}

export function getIdxReturnLabel(href: string): string {
  if (href.startsWith("/idx/broksum")) return "Broksum IDX";
  if (href.startsWith("/idx/compare")) return "Compare IDX";
  if (href.startsWith("/idx-plan")) return "IDX Plan";
  return "Saham IDX";
}

export function buildIdxChartHref(ticker: string, returnHref?: string): string {
  const clean = ticker.trim().toUpperCase().replace(/\.JK$/i, "");
  const qs = new URLSearchParams({ market: "idx" });
  if (returnHref && isValidIdxReturnHref(returnHref)) {
    qs.set("returnTo", returnHref);
  }
  return `/chart/${encodeURIComponent(clean)}?${qs.toString()}`;
}
