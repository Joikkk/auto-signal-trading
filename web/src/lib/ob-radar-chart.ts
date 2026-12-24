import type { KLineData } from "klinecharts";
import type { ChochMarker, ObZoneOverlay } from "@/components/chart/tradeMarkers";
import type { ObRadarBoxPayload, ObRadarRow } from "@/lib/types";

export const OB_SEMANTIC_COLORS = {
  htf: {
    BULLISH: "#10b981", // Hijau
    BEARISH: "#ef4444", // Merah
  },
  ltf: {
    BULLISH: "#3b82f6", // Biru (berbeda dari HTF Hijau)
    BEARISH: "#f97316", // Oranye (berbeda dari HTF Merah)
  },
} as const;

export function getObSemanticColor(
  scope: "htf" | "context" | "refined" | "ltf",
  direction: "BULLISH" | "BEARISH"
): string {
  return scope === "ltf"
    ? OB_SEMANTIC_COLORS.ltf[direction]
    : OB_SEMANTIC_COLORS.htf[direction];
}

/**
 * klinecharts `zoomAtCoordinate(scale, coord, duration)` expects a strictly POSITIVE
 * multiplicative scale factor centered at `1.0` (barSpace *= scale), NOT a delta centered at 0.
 */
export function computeWheelZoomScale(stepDelta: number): number {
  const clamped = Math.max(-0.45, Math.min(0.45, stepDelta));
  return Math.exp(clamped);
}

/**
 * Computes klinecharts pricePrecision dynamically so low-priced coins (0.000xxx / 0.0000xxxx)
 * auto-scale cleanly on initial chart load instead of collapsing into a flat horizontal line.
 */
export function getDynamicPricePrecision(
  price: number,
  market: "crypto" | "idx" = "crypto"
): number {
  if (market === "idx") return 0;
  const abs = Math.abs(Number(price));
  if (!Number.isFinite(abs) || abs <= 0) return 4;
  if (abs >= 10) return 2;
  if (abs >= 1) return 4;
  if (abs >= 0.01) return 5;
  if (abs >= 0.001) return 6;
  if (abs >= 0.0001) return 7;
  if (abs >= 0.00001) return 8;
  return 10;
}

export interface RawObBox {
  obId?: string;
  low: number;
  high: number;
  direction: "BULLISH" | "BEARISH";
  sources: string[];
  sourceTag?: string;
  originTsMs?: number | null;
  isBreaker?: boolean;
  isLockedFirstHit?: boolean;
  overlapNote?: string;
  overlapsWith?: string[];
  score?: number;
}

export interface RadarChecklistState {
  tfGroup: string;
  tfPair: string;
  htf: string;
  ltf: string;
  obScore: number;
  sourcesHit: string[];
  firstHitObId: string | null;
  reactionState: string;
  isBreaker: boolean;
  chochState: string;
  rearmedAfterBos: boolean;
  archivedChochCount: number;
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
  contextBoxes: ObZoneOverlay[];
  ltfBoxes: ObZoneOverlay[];
  ltfBox: ObZoneOverlay | null;
  chochMarkers: ChochMarker[];
  checklist: RadarChecklistState;
}

const SOURCE_SHORT: Record<string, string> = {
  OB_BREAKER: "OB&Brk",
  OB_DETECTOR: "VolOB",
  SMC_LUXALGO: "LuxSMC",
};

function shortSourceLabel(box: RawObBox): string {
  if (box.sourceTag) return box.sourceTag;
  const tags = Array.from(new Set(box.sources.map((s) => SOURCE_SHORT[s] ?? s)));
  return tags.join("+") || "OB";
}

/**
 * Non-Merge OB Box Annotator (strictly NO mega-merging!):
 * - Preserves every OB's exact original `[low, high, originTsMs]` coordinates.
 * - Deduplicates only exact coordinate duplicates (`direction + low + high + originTsMs`).
 * - Computes explicit `overlapNote` (e.g. `Overlap: VolOB + LuxSMC`) for boxes that overlap.
 */
export function annotateNonMergedObBoxes(boxes: RawObBox[]): RawObBox[] {
  const valid = boxes.filter(
    (b) => Number.isFinite(b.low) && Number.isFinite(b.high) && b.high > b.low
  );
  const seen = new Set<string>();
  const dedup: RawObBox[] = [];
  for (const b of valid) {
    const key = `${b.direction}|${b.low.toFixed(6)}|${b.high.toFixed(6)}|${b.originTsMs ?? 0}|${shortSourceLabel(b)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    dedup.push({ ...b });
  }

  return dedup.map((box, i) => {
    if (box.overlapNote) return box;
    const ovTags: string[] = [];
    const ovIds: string[] = [];
    for (let j = 0; j < dedup.length; j++) {
      if (i === j) continue;
      const other = dedup[j];
      if (box.low <= other.high && box.high >= other.low) {
        const tag = shortSourceLabel(other);
        if (!ovTags.includes(tag)) ovTags.push(tag);
        if (other.obId) ovIds.push(other.obId);
      }
    }
    return {
      ...box,
      overlapsWith: box.overlapsWith?.length ? box.overlapsWith : ovIds,
      overlapNote: ovTags.length > 0 ? `Overlap: ${ovTags.join(" + ")}` : "",
    };
  });
}

function payloadToRaw(b: ObRadarBoxPayload, fallbackSources: string[] = ["OB"]): RawObBox {
  return {
    obId: b.ob_id,
    low: Number(b.low),
    high: Number(b.high),
    direction: b.direction,
    sources: Array.isArray(b.sources_hit) && b.sources_hit.length > 0 ? b.sources_hit : b.source ? [b.source] : fallbackSources,
    sourceTag: b.source_tag,
    originTsMs: b.origin_ts_ms ?? null,
    isBreaker: Boolean(b.is_breaker),
    isLockedFirstHit: Boolean(b.is_locked_first_hit),
    overlapNote: b.overlap_note ?? "",
    overlapsWith: b.overlaps_with ?? [],
    score: b.ob_score,
  };
}

/**
 * Read-only fallback LTF OB detector from loaded LTF candles when older DB rows
 * do not yet carry `checklist_json.ltf_ob_boxes`. Never emits trade calls or mutates DB.
 */
export function detectFallbackLtfOb(
  candles: KLineData[],
  direction: "BULLISH" | "BEARISH"
): { low: number; high: number; originTsMs: number } | null {
  if (candles.length < 15) return null;
  const recent = candles.slice(-60);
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
 * Builds strictly NON-CALL visual state for `/chart/[symbol]` from `ob_radar_items`:
 * - Strictly NO HTF mega-merge: renders individual HTF OBs with `★ LOCK` on First-Hit OB
 *   and explicit `Overlap: ...` annotations whenever boxes overlap.
 * - Keeps non-hit context OBs separate (also non-merged).
 * - Renders all non-merged LTF OBs formed during CHoCH with overlap annotations.
 * - Renders active LTF CHoCH marker + archived/first CHoCH markers after BOS-in-range.
 */
export function buildRadarChartState(
  primary: ObRadarRow,
  peerRows: ObRadarRow[] = []
): RadarChartState {
  const rowsInGroup = [
    primary,
    ...peerRows.filter((r) => r.tf_group === primary.tf_group && r.radar_key !== primary.radar_key),
  ];

  // 1. Active / First-Hit Locked HTF OB boxes (NON-MERGED!)
  const rawHitHtf: RawObBox[] = [];
  for (const r of rowsInGroup) {
    const payloadBoxes =
      r.checklist_json?.htf_ob_boxes ??
      r.checklist_json?.hit_merged_boxes ??
      r.checklist_json?.htf_merged_obs;
    if (Array.isArray(payloadBoxes) && payloadBoxes.length > 0) {
      for (const b of payloadBoxes) {
        const raw = payloadToRaw(b, r.sources_hit ?? ["OB"]);
        if (!raw.originTsMs && r.origin_ts_ms) raw.originTsMs = r.origin_ts_ms;
        if (!raw.isLockedFirstHit && r.ob_id && b.ob_id && b.ob_id === r.ob_id) {
          raw.isLockedFirstHit = true;
        }
        rawHitHtf.push(raw);
      }
    } else {
      rawHitHtf.push({
        obId: r.ob_id,
        low: Number(r.ob_low),
        high: Number(r.ob_high),
        direction: r.direction,
        sources: r.sources_hit ?? ["OB"],
        originTsMs: r.origin_ts_ms ?? null,
        isBreaker: Boolean(r.is_breaker),
        isLockedFirstHit: true,
        score: r.ob_score,
      });
    }
  }

  const annotatedHtf = annotateNonMergedObBoxes(rawHitHtf);
  const htfBoxes: ObZoneOverlay[] = annotatedHtf.map((m) => {
    const srcTag = shortSourceLabel(m);
    const lockTag = m.isLockedFirstHit ? "★ LOCK • " : "";
    const brkTag = m.isBreaker ? " • BREAKER" : "";
    const ovTag = m.overlapNote ? ` • ${m.overlapNote}` : "";
    const dirShort = m.direction === "BULLISH" ? "Bull" : "Bear";
    return {
      obId: m.obId,
      low: m.low,
      high: m.high,
      direction: m.direction,
      label: `${lockTag}HTF OB (${dirShort} • ${srcTag})${brkTag}${ovTag}`,
      kind: "htf",
      startTsMs: m.originTsMs,
      score: m.score ?? primary.ob_score,
      sources: m.sources,
      borderStyle: "solid",
      isLockedFirstHit: Boolean(m.isLockedFirstHit),
      overlapNote: m.overlapNote || undefined,
      overlapsWith: m.overlapsWith,
    };
  });

  // 2. Non-Hit Context OB boxes (NON-MERGED — prevents oversized bearish boxes at top!)
  const rawContext: RawObBox[] = [];
  const ctxPayload = primary.checklist_json?.context_ob_boxes;
  if (Array.isArray(ctxPayload)) {
    for (const b of ctxPayload) {
      rawContext.push(payloadToRaw(b));
    }
  }
  const annotatedCtx = annotateNonMergedObBoxes(rawContext);
  const contextBoxes: ObZoneOverlay[] = annotatedCtx.map((m) => {
    const srcTag = shortSourceLabel(m);
    const dirShort = m.direction === "BULLISH" ? "Bull" : "Bear";
    const ovTag = m.overlapNote ? ` • ${m.overlapNote}` : "";
    return {
      obId: m.obId,
      low: m.low,
      high: m.high,
      direction: m.direction,
      label: `Context OB (${dirShort} • ${srcTag})${ovTag}`,
      kind: "context",
      startTsMs: m.originTsMs,
      score: m.score ?? 1,
      sources: m.sources,
      borderStyle: "dashed",
      overlapNote: m.overlapNote || undefined,
      overlapsWith: m.overlapsWith,
    };
  });

  // 3. Non-merged LTF OB overlays formed during CHoCH (distinct dashed styling)
  const rawLtf: RawObBox[] = [];
  const ltfBoxesPayload = primary.checklist_json?.ltf_ob_boxes;
  if (Array.isArray(ltfBoxesPayload) && ltfBoxesPayload.length > 0) {
    for (const b of ltfBoxesPayload) {
      rawLtf.push(payloadToRaw(b));
    }
  } else if (primary.checklist_json?.ltf_ob) {
    rawLtf.push(payloadToRaw(primary.checklist_json.ltf_ob));
  }
  const annotatedLtf = annotateNonMergedObBoxes(rawLtf);
  const ltfBoxes: ObZoneOverlay[] = annotatedLtf.map((m) => {
    const srcTag = shortSourceLabel(m);
    const ovTag = m.overlapNote ? ` • ${m.overlapNote}` : "";
    return {
      obId: m.obId,
      low: m.low,
      high: m.high,
      direction: m.direction,
      label: `LTF OB ${primary.ltf.toUpperCase()} (${srcTag})${ovTag}`,
      kind: "ltf",
      startTsMs: m.originTsMs ?? primary.origin_ts_ms ?? null,
      score: m.score ?? 1,
      sources: m.sources,
      borderStyle: "dashed",
      overlapNote: m.overlapNote || undefined,
      overlapsWith: m.overlapsWith,
    };
  });

  // 4. CHoCH markers on chart (active CHoCH + archived first CHoCH after BOS-in-range)
  const chochMarkers: ChochMarker[] = [];
  for (const r of rowsInGroup) {
    if (r.choch_level != null && r.choch_ts_ms != null && Number(r.choch_ts_ms) > 0) {
      const atrTag = r.choch_atr_dist != null ? ` (+${Number(r.choch_atr_dist).toFixed(2)} ATR)` : "";
      const rearmTag = r.checklist_json?.rearmed_after_bos ? " [Re-Armed]" : "";
      chochMarkers.push({
        timeMs: Number(r.choch_ts_ms),
        price: Number(r.choch_level),
        direction: r.direction,
        label: `CHoCH ${r.ltf.toUpperCase()}${rearmTag}${atrTag}`,
        archived: false,
      });
    }
    const archived = r.checklist_json?.archived_chochs ?? [];
    for (const arch of archived) {
      if (arch && Number.isFinite(Number(arch.level)) && Number(arch.ts_ms) > 0) {
        chochMarkers.push({
          timeMs: Number(arch.ts_ms),
          price: Number(arch.level),
          direction: r.direction,
          label: `1st CHoCH ${r.ltf.toUpperCase()} (BOS in OB)`,
          archived: true,
        });
      }
    }
  }

  return {
    htfBoxes,
    contextBoxes,
    ltfBoxes,
    ltfBox: ltfBoxes[0] ?? null,
    chochMarkers,
    checklist: {
      tfGroup: primary.tf_group,
      tfPair: `${primary.htf.toUpperCase()} ↔ ${primary.ltf.toUpperCase()}`,
      htf: primary.htf,
      ltf: primary.ltf,
      obScore: primary.ob_score,
      sourcesHit: primary.checklist_json?.hit_sources ?? primary.sources_hit ?? [],
      firstHitObId: primary.checklist_json?.first_hit_ob_id ?? primary.ob_id ?? null,
      reactionState: primary.reaction_state,
      isBreaker: Boolean(primary.is_breaker),
      chochState: primary.checklist_json?.choch_state ?? (primary.choch_level != null ? "CONFIRMED" : "AWAITING_CHOCH"),
      rearmedAfterBos: Boolean(primary.checklist_json?.rearmed_after_bos),
      archivedChochCount: (primary.checklist_json?.archived_chochs ?? []).length,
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
