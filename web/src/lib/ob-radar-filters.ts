import type { ObRadarRow, ObRadarTfGroup } from "@/lib/types";

export type ObScoreValue = 1 | 2 | 3;
export type ObDirectionFilter = "ALL" | "BULLISH" | "BEARISH";
export type TrendDirectionFilter = "ALL" | "UP" | "DOWN";

export interface ObRadarFilterState {
  tfGroup: ObRadarTfGroup;
  /** Empty array = All (1/3, 2/3, 3/3). Non-empty = OR within selected scores (exact match, NOT >=). */
  selectedScores: ObScoreValue[];
  obDirection: ObDirectionFilter;
  /** Strict exclusion: "UP" excludes both "DOWN" and "SIDEWAYS"; "DOWN" excludes both "UP" and "SIDEWAYS". */
  trendDirection: TrendDirectionFilter;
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

/**
 * Strict multi-faceted OB Radar filter:
 * - Scoped to `filter.tfGroup` (`2H`, `H4`, or `D1`)
 * - AND across dimensions: (OB Score) AND (OB Direction) AND (Trend Direction) AND (Search)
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
      matchesTrendDirection(r, filter.trendDirection)
  );
  const forDir = inGroup.filter(
    (r) =>
      matchesScore(r, filter.selectedScores) &&
      matchesTrendDirection(r, filter.trendDirection)
  );
  const forTrend = inGroup.filter(
    (r) =>
      matchesScore(r, filter.selectedScores) &&
      matchesObDirection(r, filter.obDirection)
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
  };
}

export function hasActiveRadarFilters(filter: ObRadarFilterState): boolean {
  return (
    filter.selectedScores.length > 0 ||
    filter.obDirection !== "ALL" ||
    filter.trendDirection !== "ALL" ||
    filter.search.trim().length > 0
  );
}
