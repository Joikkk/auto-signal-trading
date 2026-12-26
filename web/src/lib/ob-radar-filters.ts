import type { ObRadarRow, ObRadarTfGroup } from "@/lib/types";

export type ObScoreValue = 1 | 2 | 3;
export type ObDirectionFilter = "ALL" | "BULLISH" | "BEARISH";
export type TrendDirectionFilter = "ALL" | "UP" | "DOWN";
export type ChochFilter = "ALL" | "WAIT" | "1/2" | "2/2";

export interface ObRadarFilterState {
  tfGroup: ObRadarTfGroup;
  /** Empty array = All (1/3, 2/3, 3/3). Non-empty = OR within selected scores (exact match, NOT >=). */
  selectedScores: ObScoreValue[];
  obDirection: ObDirectionFilter;
  /** Strict exclusion: "UP" excludes both "DOWN" and "SIDEWAYS"; "DOWN" excludes both "UP" and "SIDEWAYS". */
  trendDirection: TrendDirectionFilter;
  /** CHoCH belt confirmation filter: ALL | WAIT (0/2) | 1/2 | 2/2. */
  chochFilter?: ChochFilter;
  search: string;
}

export interface PartitionedRadarRows {
  pinnedChoch: ObRadarRow[];
  pinnedBounce: ObRadarRow[];
  inRange: ObRadarRow[];
  broken: ObRadarRow[];
  totalActive: number;
}

export interface RadarFacetCounts {
  score: Record<ObScoreValue, number>;
  obDirection: { ALL: number; BULLISH: number; BEARISH: number };
  trendDirection: { ALL: number; UP: number; DOWN: number; SIDEWAYS: number };
  choch: { ALL: number; WAIT: number; "1/2": number; "2/2": number };
}

/**
 * Resolves a radar row's CHoCH checklist bucket strictly from existing payload fields
 * (zero heavy UI recomputation), with safe fallback for legacy rows lacking `choch_score`/`choch_badge`:
 *  - `BOUNCE_WITH_CHOCH` with badge "2/2" or score >= 2 or >= 2 sources -> "2/2"
 *  - `BOUNCE_WITH_CHOCH` (1 belt or legacy without breakdown)           -> "1/2"
 *  - `BOUNCE` / `IN_RANGE` / `BROKEN` (no confirmed CHoCH)              -> "WAIT" (0/2)
 */
export function resolveRowChochBucket(row: ObRadarRow): "WAIT" | "1/2" | "2/2" {
  if (row.reaction_state !== "BOUNCE_WITH_CHOCH") {
    return "WAIT";
  }
  const badge = row.checklist_json?.choch_badge;
  if (badge === "2/2") return "2/2";
  if (badge === "1/2") return "1/2";

  const score = row.checklist_json?.choch_score;
  if (typeof score === "number" && Number.isFinite(score)) {
    return score >= 2 ? "2/2" : "1/2";
  }

  const sources = row.checklist_json?.choch_sources;
  if (Array.isArray(sources) && sources.length >= 2) {
    return "2/2";
  }
  // Safe fallback for legacy BOUNCE_WITH_CHOCH rows without 1/2 vs 2/2 metadata
  return "1/2";
}

function sortByScoreDesc(rows: ObRadarRow[]): ObRadarRow[] {
  return [...rows].sort((a, b) => {
    if (b.ob_score !== a.ob_score) return b.ob_score - a.ob_score;
    return a.symbol.localeCompare(b.symbol);
  });
}

function matchesSearch(row: ObRadarRow, queryUpper: string): boolean {
  if (!queryUpper) return true;
  return row.symbol.toUpperCase().includes(queryUpper);
}

function matchesScore(row: ObRadarRow, selectedScores: ObScoreValue[]): boolean {
  if (selectedScores.length === 0) return true;
  return selectedScores.includes(row.ob_score as ObScoreValue);
}

function matchesObDirection(row: ObRadarRow, obDirection: ObDirectionFilter): boolean {
  if (obDirection === "ALL") return true;
  return row.direction === obDirection;
}

function matchesTrendDirection(row: ObRadarRow, trendDirection: TrendDirectionFilter): boolean {
  if (trendDirection === "ALL") return true;
  // STRICT EXCLUSION: UP hides DOWN and SIDEWAYS; DOWN hides UP and SIDEWAYS.
  if (trendDirection === "UP") return row.trend_label === "UP";
  if (trendDirection === "DOWN") return row.trend_label === "DOWN";
  return false;
}

function matchesChoch(row: ObRadarRow, chochFilter: ChochFilter | undefined): boolean {
  if (!chochFilter || chochFilter === "ALL") return true;
  return resolveRowChochBucket(row) === chochFilter;
}

/**
 * Strict multi-faceted OB Radar filter:
 * - Scoped to `filter.tfGroup` (`2H`, `H4`, or `D1`)
 * - AND across dimensions: (OB Score) AND (OB Direction) AND (Trend Direction) AND (CHoCH) AND (Search)
 * - OR within multi-selected `selectedScores` (`[1]` = strictly 1/3; `[1, 2]` = 1/3 OR 2/3)
 * - Strict exclusion of `SIDEWAYS` when `trendDirection` is `"UP"` or `"DOWN"`
 */
export function filterObRadarRows(
  rows: ObRadarRow[],
  filter: ObRadarFilterState
): ObRadarRow[] {
  const q = filter.search.trim().toUpperCase();
  return rows.filter(
    (r) =>
      r.tf_group === filter.tfGroup &&
      matchesScore(r, filter.selectedScores) &&
      matchesObDirection(r, filter.obDirection) &&
      matchesTrendDirection(r, filter.trendDirection) &&
      matchesChoch(r, filter.chochFilter) &&
      matchesSearch(r, q)
  );
}

/**
 * Partitions ALREADY-FILTERED rows into Pinned #1 (`BOUNCE_WITH_CHOCH`),
 * Pinned #2 (`BOUNCE`), Main List (`IN_RANGE`), and Separate (`BROKEN`).
 * Guarantees pinning NEVER leaks an item that fails active filters.
 */
export function partitionPinnedRadarRows(filteredRows: ObRadarRow[]): PartitionedRadarRows {
  const pinnedChoch = sortByScoreDesc(
    filteredRows.filter((r) => r.reaction_state === "BOUNCE_WITH_CHOCH")
  );
  const pinnedBounce = sortByScoreDesc(
    filteredRows.filter((r) => r.reaction_state === "BOUNCE")
  );
  const inRange = sortByScoreDesc(
    filteredRows.filter((r) => r.reaction_state === "IN_RANGE")
  );
  const broken = sortByScoreDesc(
    filteredRows.filter((r) => r.reaction_state === "BROKEN")
  );
  return {
    pinnedChoch,
    pinnedBounce,
    inRange,
    broken,
    totalActive: pinnedChoch.length + pinnedBounce.length + inRange.length,
  };
}

/**
 * Computes per-option facet counts within the active timeframe group, applying the
 * OTHER dimensions so users can immediately see how many matches each choice yields.
 */
export function computeFacetCounts(
  rows: ObRadarRow[],
  filter: ObRadarFilterState,
  options?: { includeBroken?: boolean }
): RadarFacetCounts {
  const q = filter.search.trim().toUpperCase();
  const includeBroken = options?.includeBroken ?? false;
  const inGroup = rows.filter(
    (r) =>
      r.tf_group === filter.tfGroup &&
      (includeBroken || r.reaction_state !== "BROKEN") &&
      matchesSearch(r, q)
  );

  const forScore = inGroup.filter(
    (r) =>
      matchesObDirection(r, filter.obDirection) &&
      matchesTrendDirection(r, filter.trendDirection) &&
      matchesChoch(r, filter.chochFilter)
  );
  const forDir = inGroup.filter(
    (r) =>
      matchesScore(r, filter.selectedScores) &&
      matchesTrendDirection(r, filter.trendDirection) &&
      matchesChoch(r, filter.chochFilter)
  );
  const forTrend = inGroup.filter(
    (r) =>
      matchesScore(r, filter.selectedScores) &&
      matchesObDirection(r, filter.obDirection) &&
      matchesChoch(r, filter.chochFilter)
  );
  const forChoch = inGroup.filter(
    (r) =>
      matchesScore(r, filter.selectedScores) &&
      matchesObDirection(r, filter.obDirection) &&
      matchesTrendDirection(r, filter.trendDirection)
  );

  return {
    score: {
      1: forScore.filter((r) => r.ob_score === 1).length,
      2: forScore.filter((r) => r.ob_score === 2).length,
      3: forScore.filter((r) => r.ob_score === 3).length,
    },
    obDirection: {
      ALL: forDir.length,
      BULLISH: forDir.filter((r) => r.direction === "BULLISH").length,
      BEARISH: forDir.filter((r) => r.direction === "BEARISH").length,
    },
    trendDirection: {
      ALL: forTrend.length,
      UP: forTrend.filter((r) => r.trend_label === "UP").length,
      DOWN: forTrend.filter((r) => r.trend_label === "DOWN").length,
      SIDEWAYS: forTrend.filter((r) => r.trend_label === "SIDEWAYS").length,
    },
    choch: {
      ALL: forChoch.length,
      WAIT: forChoch.filter((r) => resolveRowChochBucket(r) === "WAIT").length,
      "1/2": forChoch.filter((r) => resolveRowChochBucket(r) === "1/2").length,
      "2/2": forChoch.filter((r) => resolveRowChochBucket(r) === "2/2").length,
    },
  };
}

export function hasActiveRadarFilters(filter: ObRadarFilterState): boolean {
  return (
    filter.selectedScores.length > 0 ||
    filter.obDirection !== "ALL" ||
    filter.trendDirection !== "ALL" ||
    (filter.chochFilter ?? "ALL") !== "ALL" ||
    filter.search.trim().length > 0
  );
}

// ---------------------------------------------------------------------------
// URL Query + sessionStorage Persistence (Explicit Reset Only)
// ---------------------------------------------------------------------------
export const RADAR_FILTERS_STORAGE_KEY = "radar_filters_v1";
export const RADAR_SCROLL_STORAGE_KEY = "radar_scroll_v1";

export interface PersistedRadarFilters extends ObRadarFilterState {
  chochFilter: ChochFilter;
  showBroken: boolean;
}

export const DEFAULT_RADAR_FILTERS: PersistedRadarFilters = {
  tfGroup: "H4",
  selectedScores: [],
  obDirection: "ALL",
  trendDirection: "ALL",
  chochFilter: "ALL",
  search: "",
  showBroken: false,
};

const VALID_GROUPS = new Set<ObRadarTfGroup>(["2H", "H4", "D1"]);
const VALID_SCORES = new Set<ObScoreValue>([1, 2, 3]);

function normalizeGroup(v: unknown): ObRadarTfGroup | null {
  const s = typeof v === "string" ? v.trim().toUpperCase() : "";
  return VALID_GROUPS.has(s as ObRadarTfGroup) ? (s as ObRadarTfGroup) : null;
}

function normalizeDirection(v: unknown): ObDirectionFilter | null {
  const s = typeof v === "string" ? v.trim().toUpperCase() : "";
  if (s === "ALL") return "ALL";
  if (s === "BULLISH" || s === "BULL") return "BULLISH";
  if (s === "BEARISH" || s === "BEAR") return "BEARISH";
  return null;
}

function normalizeTrend(v: unknown): TrendDirectionFilter | null {
  const s = typeof v === "string" ? v.trim().toUpperCase() : "";
  if (s === "ALL") return "ALL";
  if (s === "UP" || s === "UPTREND") return "UP";
  if (s === "DOWN" || s === "DOWNTREND") return "DOWN";
  return null;
}

function normalizeChoch(v: unknown): ChochFilter | null {
  const s = typeof v === "string" ? v.trim().toUpperCase() : "";
  if (s === "ALL") return "ALL";
  if (s === "WAIT" || s === "0" || s === "0/2") return "WAIT";
  if (s === "1/2" || s === "1") return "1/2";
  if (s === "2/2" || s === "2") return "2/2";
  return null;
}

function normalizeScores(raw: unknown): ObScoreValue[] {
  const arr = Array.isArray(raw)
    ? raw
    : typeof raw === "string"
    ? raw.split(",").map((x) => Number(x.trim()))
    : [];
  const uniq = new Set<ObScoreValue>();
  for (const item of arr) {
    const n = Number(item);
    if (VALID_SCORES.has(n as ObScoreValue)) {
      uniq.add(n as ObScoreValue);
    }
  }
  return Array.from(uniq).sort((a, b) => a - b);
}

/**
 * Serializes active OB Radar filter state into clean URL query parameters:
 * e.g. `group=H4&ratio=2,3&obDir=bullish&trend=uptrend&choch=1&q=BTC&broken=1`
 */
export function serializeRadarFiltersToQuery(filters: PersistedRadarFilters): string {
  const qs = new URLSearchParams();
  const choch = filters.chochFilter ?? "ALL";
  const anyNonDefault =
    filters.tfGroup !== DEFAULT_RADAR_FILTERS.tfGroup ||
    filters.selectedScores.length > 0 ||
    filters.obDirection !== "ALL" ||
    filters.trendDirection !== "ALL" ||
    choch !== "ALL" ||
    filters.search.trim().length > 0 ||
    filters.showBroken;

  if (!anyNonDefault) return "";

  qs.set("group", filters.tfGroup);
  if (filters.selectedScores.length > 0) {
    qs.set("ratio", filters.selectedScores.join(","));
  }
  if (filters.obDirection !== "ALL") {
    qs.set("obDir", filters.obDirection.toLowerCase());
  }
  if (filters.trendDirection !== "ALL") {
    qs.set("trend", filters.trendDirection === "UP" ? "uptrend" : "downtrend");
  }
  if (choch !== "ALL") {
    qs.set("choch", choch === "WAIT" ? "0" : choch === "1/2" ? "1" : "2");
  }
  const q = filters.search.trim();
  if (q) {
    qs.set("q", q);
  }
  if (filters.showBroken) {
    qs.set("broken", "1");
  }
  return qs.toString();
}

/**
 * Parses OB Radar filter params from a URLSearchParams or query string.
 */
export function parseRadarFiltersFromQuery(
  input: URLSearchParams | string | null | undefined
): { filters: PersistedRadarFilters; hasAnyParam: boolean } {
  if (!input) {
    return { filters: { ...DEFAULT_RADAR_FILTERS }, hasAnyParam: false };
  }
  const qs = typeof input === "string" ? new URLSearchParams(input.replace(/^\?/, "")) : input;
  const keys = ["group", "ratio", "obDir", "trend", "choch", "q", "broken"] as const;
  const hasAnyParam = keys.some((k) => qs.has(k));
  if (!hasAnyParam) {
    return { filters: { ...DEFAULT_RADAR_FILTERS }, hasAnyParam: false };
  }

  return {
    hasAnyParam: true,
    filters: {
      tfGroup: normalizeGroup(qs.get("group")) ?? DEFAULT_RADAR_FILTERS.tfGroup,
      selectedScores: normalizeScores(qs.get("ratio")),
      obDirection: normalizeDirection(qs.get("obDir")) ?? "ALL",
      trendDirection: normalizeTrend(qs.get("trend")) ?? "ALL",
      chochFilter: normalizeChoch(qs.get("choch")) ?? "ALL",
      search: qs.get("q") ?? "",
      showBroken: qs.get("broken") === "1" || qs.get("broken") === "true",
    },
  };
}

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

/**
 * Loads persisted filters with Priority:
 *  1. Primary: URL query string (bookmarkable / browser Back)
 *  2. Fallback: sessionStorage (`radar_filters_v1`) for full reloads or bare `/` links
 *  3. Default: `DEFAULT_RADAR_FILTERS`
 */
export function loadPersistedRadarFilters(
  searchInput?: URLSearchParams | string | null,
  storage?: StorageLike | null
): PersistedRadarFilters {
  const parsed = parseRadarFiltersFromQuery(searchInput);
  if (parsed.hasAnyParam) {
    return parsed.filters;
  }

  const store = getSafeSessionStorage(storage);
  if (!store) return { ...DEFAULT_RADAR_FILTERS };

  try {
    const raw = store.getItem(RADAR_FILTERS_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_RADAR_FILTERS };
    const data = JSON.parse(raw) as Record<string, unknown>;
    if (!data || typeof data !== "object" || data.version !== 1) {
      return { ...DEFAULT_RADAR_FILTERS };
    }
    return {
      tfGroup: normalizeGroup(data.tfGroup) ?? DEFAULT_RADAR_FILTERS.tfGroup,
      selectedScores: normalizeScores(data.selectedScores),
      obDirection: normalizeDirection(data.obDirection) ?? "ALL",
      trendDirection: normalizeTrend(data.trendDirection) ?? "ALL",
      chochFilter: normalizeChoch(data.chochFilter) ?? "ALL",
      search: typeof data.search === "string" ? data.search : "",
      showBroken: Boolean(data.showBroken),
    };
  } catch {
    return { ...DEFAULT_RADAR_FILTERS };
  }
}

export function savePersistedRadarFilters(
  filters: PersistedRadarFilters,
  storage?: StorageLike | null
): void {
  const store = getSafeSessionStorage(storage);
  if (!store) return;
  try {
    store.setItem(
      RADAR_FILTERS_STORAGE_KEY,
      JSON.stringify({
        version: 1,
        tfGroup: filters.tfGroup,
        selectedScores: filters.selectedScores,
        obDirection: filters.obDirection,
        trendDirection: filters.trendDirection,
        chochFilter: filters.chochFilter ?? "ALL",
        search: filters.search,
        showBroken: filters.showBroken,
      })
    );
  } catch {
    // ignore quota / privacy mode errors
  }
}

export function clearPersistedRadarFilters(storage?: StorageLike | null): void {
  const store = getSafeSessionStorage(storage);
  if (!store) return;
  try {
    store.removeItem(RADAR_FILTERS_STORAGE_KEY);
  } catch {
    // ignore
  }
}

export function buildRadarReturnHref(storage?: StorageLike | null): string {
  const restored = loadPersistedRadarFilters(null, storage);
  const qs = serializeRadarFiltersToQuery(restored);
  return qs ? `/?${qs}` : "/";
}

export function saveRadarScrollY(y: number, storage?: StorageLike | null): void {
  const store = getSafeSessionStorage(storage);
  if (!store || !Number.isFinite(y)) return;
  try {
    store.setItem(RADAR_SCROLL_STORAGE_KEY, String(Math.max(0, Math.round(y))));
  } catch {
    // ignore
  }
}

export function consumeRadarScrollY(storage?: StorageLike | null): number | null {
  const store = getSafeSessionStorage(storage);
  if (!store) return null;
  try {
    const raw = store.getItem(RADAR_SCROLL_STORAGE_KEY);
    if (raw == null) return null;
    store.removeItem(RADAR_SCROLL_STORAGE_KEY);
    const n = Number(raw);
    return Number.isFinite(n) && n > 0 ? n : null;
  } catch {
    return null;
  }
}

