import type { KLineData } from "klinecharts";
import type { ChochMarker, ObZoneOverlay } from "@/components/chart/tradeMarkers";
import type { ObRadarRow } from "@/lib/types";

export interface RawObBox {
  low: number;
  high: number;
  direction: "BULLISH" | "BEARISH";
  sources: string[];
  originTsMs?: number | null;
  isBreaker?: boolean;
}

export interface MergedObBox {
  low: number;
  high: number;
  direction: "BULLISH" | "BEARISH";
  score: number; // 1..3 (1 point per distinct OB indicator)
  sources: string[];
  originTsMs: number | null;
  isBreaker: boolean;
}

export interface RadarChecklistState {
  tfGroup: string;
  tfPair: string;
  htf: string;
  ltf: string;
  obScore: number;
  sourcesHit: string[];
  reactionState: string;
  isBreaker: boolean;
  trendLabel: "UP" | "DOWN" | "SIDEWAYS";
  emaAlignment: string | null;
  adx: number | null;
  plusDi: number | null;
  minusDi: number | null;
  ichimokuContext: string | null;
  stochRsiK: number | null;
  stochRsiD: number | null;
  stochRsiLabel: "OVERSOLD" | "OVERBOUGHT" | "NEUTRAL";
  chochLevel: number | null;
  chochAtrDist: number | null;
  bounceAtrDist: number | null;
  contextHint: string;
}

export interface RadarChartState {
  htfBoxes: ObZoneOverlay[];
  ltfBox: ObZoneOverlay | null;
  chochMarkers: ChochMarker[];
  checklist: RadarChecklistState;
}

const SOURCE_SHORT: Record<string, string> = {
  OB_BREAKER: "OB&Brk",
  OB_DETECTOR: "VolOB",
  SMC_LUXALGO: "LuxSMC",
};

/**
 * Deterministic union-merge & deduplicator for overlapping / nearby OB boxes.
 * Rule: two same-direction boxes merge when they overlap or lie within `tolAbs` price units
 * (union range: `merged_high = max(high)`, `merged_low = min(low)`).
 * Score `X/3` counts distinct OB indicator sources (capped at 3).
 * Non-overlapping boxes remain separate.
 */
export function mergeOverlappingObBoxes(
  boxes: RawObBox[],
  tolAbs: number = 0
): MergedObBox[] {
  if (!boxes.length) return [];
  const tol = Math.max(0, Number.isFinite(tolAbs) ? tolAbs : 0);

  // Sort newest first so the most recent origin anchors the merged box
  const sorted = [...boxes]
    .filter((b) => Number.isFinite(b.low) && Number.isFinite(b.high) && b.high > b.low)
    .sort((a, b) => (b.originTsMs ?? 0) - (a.originTsMs ?? 0));

  const merged: MergedObBox[] = [];
  for (const box of sorted) {
    const match = merged.find(
      (m) =>
        m.direction === box.direction &&
        box.low <= m.high + tol &&
        box.high >= m.low - tol
    );
    if (match) {
      match.low = Math.min(match.low, box.low);
      match.high = Math.max(match.high, box.high);
      const srcSet = new Set([...match.sources, ...box.sources]);
      match.sources = Array.from(srcSet).sort();
      match.score = Math.min(3, match.sources.length);
      if (box.isBreaker) match.isBreaker = true;
      if (!match.originTsMs && box.originTsMs) match.originTsMs = box.originTsMs;
    } else {
      const uniq = Array.from(new Set(box.sources)).sort();
      merged.push({
        low: box.low,
        high: box.high,
        direction: box.direction,
        score: Math.min(3, Math.max(1, uniq.length)),
        sources: uniq,
        originTsMs: box.originTsMs ?? null,
        isBreaker: Boolean(box.isBreaker),
      });
    }
  }
  return merged;
}

/**
 * Read-only fallback LTF OB detector from loaded LTF candles when older DB rows
 * do not yet carry `checklist_json.ltf_ob`. Never emits trade calls or mutates DB.
 */
export function detectFallbackLtfOb(
  candles: KLineData[],
  direction: "BULLISH" | "BEARISH"
): { low: number; high: number; originTsMs: number } | null {
  if (candles.length < 15) return null;
  const recent = candles.slice(-60);
  // Look for the most recent opposite candle followed by a strong displacement candle (>1.2x avg range)
  const ranges = recent.map((c) => Math.max(0, c.high - c.low));
  const avgRange = ranges.reduce((a, b) => a + b, 0) / Math.max(1, ranges.length);
  for (let i = recent.length - 3; i >= 1; i--) {
    const c = recent[i];
    const next = recent[i + 1];
    const nextBody = Math.abs(next.close - next.open);
    if (nextBody < avgRange * 1.1) continue;
    if (direction === "BULLISH" && c.close < c.open && next.close > next.open && next.close > c.high) {
      return { low: c.low, high: c.high, originTsMs: c.timestamp };
    }
    if (direction === "BEARISH" && c.close > c.open && next.close < next.open && next.close < c.low) {
      return { low: c.low, high: c.high, originTsMs: c.timestamp };
    }
  }
  return null;
}

/**
 * Builds strictly NON-CALL visual state for `/chart/[symbol]` from `ob_radar_items`.
 * Contains ZERO long/short call, entry, stop-loss, take-profit, or R:R fields.
 */
export function buildRadarChartState(
  primary: ObRadarRow,
  peerRows: ObRadarRow[] = []
): RadarChartState {
  const tolAbs =
    primary.htf_atr != null && Number.isFinite(Number(primary.htf_atr))
      ? Number(primary.htf_atr) * 0.5
      : Number(primary.ob_low) * 0.004;

  // Gather HTF boxes from primary + any peer OB clusters in the same timeframe group
  const rawHtf: RawObBox[] = [];
  const rowsInGroup = [primary, ...peerRows.filter((r) => r.tf_group === primary.tf_group && r.radar_key !== primary.radar_key)];

  for (const r of rowsInGroup) {
    const payloadHtf = r.checklist_json?.htf_merged_obs;
    if (Array.isArray(payloadHtf) && payloadHtf.length > 0) {
      for (const b of payloadHtf) {
        rawHtf.push({
          low: Number(b.low),
          high: Number(b.high),
          direction: b.direction,
          sources: Array.isArray(b.sources_hit) && b.sources_hit.length > 0 ? b.sources_hit : r.sources_hit ?? ["OB"],
          originTsMs: b.origin_ts_ms ?? r.origin_ts_ms ?? null,
          isBreaker: Boolean(b.is_breaker),
        });
      }
    } else {
      rawHtf.push({
        low: Number(r.ob_low),
        high: Number(r.ob_high),
        direction: r.direction,
        sources: r.sources_hit ?? ["OB"],
        originTsMs: r.origin_ts_ms ?? null,
        isBreaker: Boolean(r.is_breaker),
      });
    }
  }

  const mergedHtf = mergeOverlappingObBoxes(rawHtf, tolAbs);
  const htfBoxes: ObZoneOverlay[] = mergedHtf.map((m) => {
    const srcTags = m.sources.map((s) => SOURCE_SHORT[s] ?? s).join("+");
    const brkTag = m.isBreaker ? " • BREAKER" : "";
    const dirShort = m.direction === "BULLISH" ? "Bull" : "Bear";
    return {
      low: m.low,
      high: m.high,
      direction: m.direction,
      label: `HTF OB ${m.score}/3 (${dirShort} • ${srcTags})${brkTag}`,
      kind: "htf",
      startTsMs: m.originTsMs,
      score: m.score,
      sources: m.sources,
      borderStyle: "solid",
    };
  });

  // 1 distinct LTF OB overlay box (dashed amber/violet visual separation from HTF blue box)
  const payloadLtf = primary.checklist_json?.ltf_ob;
  const ltfBox: ObZoneOverlay | null =
    payloadLtf && Number.isFinite(Number(payloadLtf.low)) && Number.isFinite(Number(payloadLtf.high)) && Number(payloadLtf.high) > Number(payloadLtf.low)
      ? {
          low: Number(payloadLtf.low),
          high: Number(payloadLtf.high),
          direction: payloadLtf.direction,
          label: `LTF OB (${primary.ltf.toUpperCase()})${payloadLtf.ob_score ? ` ${payloadLtf.ob_score}/3` : ""}`,
          kind: "ltf",
          startTsMs: payloadLtf.origin_ts_ms ?? primary.origin_ts_ms ?? null,
          score: payloadLtf.ob_score,
          sources: payloadLtf.sources_hit,
          borderStyle: "dashed",
        }
      : null;

  // CHoCH markers on chart (confirmed close-body CHoCH on paired LTF)
  const chochMarkers: ChochMarker[] = [];
  for (const r of rowsInGroup) {
    if (r.choch_level != null && r.choch_ts_ms != null && Number(r.choch_ts_ms) > 0) {
      const atrTag = r.choch_atr_dist != null ? ` (+${Number(r.choch_atr_dist).toFixed(2)} ATR)` : "";
      chochMarkers.push({
        timeMs: Number(r.choch_ts_ms),
        price: Number(r.choch_level),
        direction: r.direction,
        label: `CHoCH ${r.ltf.toUpperCase()}${atrTag}`,
      });
    }
  }

  return {
    htfBoxes,
    ltfBox,
    chochMarkers,
    checklist: {
      tfGroup: primary.tf_group,
      tfPair: `${primary.htf.toUpperCase()} ↔ ${primary.ltf.toUpperCase()}`,
      htf: primary.htf,
      ltf: primary.ltf,
      obScore: primary.ob_score,
      sourcesHit: primary.sources_hit ?? [],
      reactionState: primary.reaction_state,
      isBreaker: Boolean(primary.is_breaker),
      trendLabel: primary.trend_label,
      emaAlignment: primary.ema_alignment,
      adx: primary.adx,
      plusDi: primary.plus_di,
      minusDi: primary.minus_di,
      ichimokuContext: primary.ichimoku_json?.context ?? null,
      stochRsiK: primary.stoch_rsi_k,
      stochRsiD: primary.stoch_rsi_d,
      stochRsiLabel: primary.stoch_rsi_label,
      chochLevel: primary.choch_level,
      chochAtrDist: primary.choch_atr_dist,
      bounceAtrDist: primary.bounce_atr_dist,
      contextHint: primary.context_hint,
    },
  };
}
