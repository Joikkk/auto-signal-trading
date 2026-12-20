import type { ScoreCalibrationRow, SignalRow } from "./types";

/**
 * Returns true if the signal is a Watch Zone / Limit Order setup (Saran 2 / R1 zone_limit)
 * where price has not yet entered the zone and the trader should wait at limit order.
 */
export function isWatchZoneLimit(signal: SignalRow): boolean {
  const style = signal.rule_breakdown?.plan?.entry_style;
  return style === "limit_watch" || style === "zone_limit";
}

/**
 * Finds the matching E4 empirical score calibration bucket for a signal.
 * Prefers exact strategy_version match; falls back to latest bucket for (market, strategy_type).
 */
export function findCalibrationBucket(
  rows: ScoreCalibrationRow[],
  signal: SignalRow
): ScoreCalibrationRow | null {
  if (!rows.length) return null;
  const techScore = Number(signal.tech_score);
  const candidates = rows.filter(
    (r) =>
      r.market === signal.market &&
      r.strategy_type === signal.strategy_type &&
      techScore >= Number(r.score_low) &&
      techScore <= Number(r.score_high) + 0.01
  );
  if (!candidates.length) return null;
  const exact = candidates.find((r) => r.strategy_version === signal.strategy_version);
  return exact ?? candidates[0];
}
