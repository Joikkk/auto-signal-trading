import type { ObZoneOverlay } from "@/components/chart/tradeMarkers";
import type { ChartZoneOverlay, SmcProfileMeta } from "@/lib/types";

export interface SignalObLike {
  direction: "LONG" | "SHORT";
  timeframe: string;
  strategy_version: string;
  entry_min: number;
  entry_max: number;
  stop_loss: number;
  created_at?: string;
  candle_time?: string;
  rule_breakdown?: {
    smc_profile?: SmcProfileMeta;
    smc_ob?: {
      tf_pair?: string;
      htf_ob_low?: number;
      htf_ob_high?: number;
      htf_ob_ts_ms?: number;
      refined_low?: number;
      refined_high?: number;
      refined_source?: string;
    };
  } | null;
  chart_overlays?: {
    support_zones?: ChartZoneOverlay[];
    resistance_zones?: ChartZoneOverlay[];
    signal_candle_ts?: number;
  } | null;
}

function parseTimestampMs(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? ms : null;
}

/**
 * Extracts shaded Order Block zone overlays for a signal (read-only, never mutates DB):
 *  1. Snapshot in `rule_breakdown.smc_profile` (6 SMC Track B profiles, includes `layer_id` for V4L).
 *  2. Snapshot in `rule_breakdown.smc_ob` (SMCOB 0.1).
 *  3. Snapshot in `chart_overlays.support_zones` / `resistance_zones`.
 *  4. Read-only UI fallback from `[entry_min, entry_max]` (or ±0.15R around entry if single-price limit).
 */
export function extractSignalObZones(signal: SignalObLike | null | undefined): {
  zones: ObZoneOverlay[];
  source: "snapshot" | "overlay" | "fallback";
} {
  if (!signal) return { zones: [], source: "fallback" };
  const dir: "BULLISH" | "BEARISH" = signal.direction === "LONG" ? "BULLISH" : "BEARISH";
  const dirLbl = dir === "BULLISH" ? "BUY" : "SELL";
  const fallbackTs =
    signal.chart_overlays?.signal_candle_ts ??
    parseTimestampMs(signal.candle_time) ??
    parseTimestampMs(signal.created_at);

  const smc = signal.rule_breakdown?.smc_profile;
  if (smc && smc.htf_ob_low != null && smc.htf_ob_high != null) {
    const tfTag = smc.tf_pair ? ` ${smc.tf_pair.replace("_", "→")}` : "";
    const layerTag = smc.layer_id ? ` • ${smc.layer_id.split(":").slice(-1)[0]}` : "";
    const startTs = smc.htf_ob_ts_ms ?? fallbackTs;
    const zones: ObZoneOverlay[] = [
      {
        low: Number(smc.htf_ob_low),
        high: Number(smc.htf_ob_high),
        direction: dir,
        label: `OB ${dirLbl}${tfTag} [${smc.profile_id}]${layerTag}`,
        kind: "htf",
        startTsMs: startTs,
      },
    ];
    if (smc.refined_low != null && smc.refined_high != null) {
      zones.push({
        low: Number(smc.refined_low),
        high: Number(smc.refined_high),
        direction: dir,
        label: smc.refined_source === "HTF_MID_50" ? "50% HTF OB" : "REFINED LTF OB",
        kind: "refined",
        startTsMs: fallbackTs ?? startTs,
      });
    }
    return { zones, source: "snapshot" };
  }

  const legacyOb = signal.rule_breakdown?.smc_ob;
  if (legacyOb && legacyOb.htf_ob_low != null && legacyOb.htf_ob_high != null) {
    const tfTag = legacyOb.tf_pair ? ` ${legacyOb.tf_pair.replace("_", "→")}` : "";
    const startTs = legacyOb.htf_ob_ts_ms ?? fallbackTs;
    const zones: ObZoneOverlay[] = [
      {
        low: Number(legacyOb.htf_ob_low),
        high: Number(legacyOb.htf_ob_high),
        direction: dir,
        label: `OB ${dirLbl}${tfTag} [${signal.strategy_version}]`,
        kind: "htf",
        startTsMs: startTs,
      },
    ];
    if (legacyOb.refined_low != null && legacyOb.refined_high != null) {
      zones.push({
        low: Number(legacyOb.refined_low),
        high: Number(legacyOb.refined_high),
        direction: dir,
        label: legacyOb.refined_source === "HTF_MID_50" ? "50% HTF OB" : "REFINED LTF OB",
        kind: "refined",
        startTsMs: fallbackTs ?? startTs,
      });
    }
    return { zones, source: "snapshot" };
  }

  const overlayZones =
    dir === "BULLISH"
      ? signal.chart_overlays?.support_zones
      : signal.chart_overlays?.resistance_zones;
  if (Array.isArray(overlayZones) && overlayZones.length > 0) {
    const z0 = overlayZones[0];
    if (Number.isFinite(Number(z0.low)) && Number.isFinite(Number(z0.high)) && Number(z0.high) > Number(z0.low)) {
      return {
        zones: [
          {
            low: Number(z0.low),
            high: Number(z0.high),
            direction: dir,
            label: `OB ${dirLbl} (${signal.timeframe}) [${signal.strategy_version}]`,
            kind: "htf",
            startTsMs: fallbackTs,
          },
        ],
        source: "overlay",
      };
    }
  }

  // Read-only UI fallback when older records lack an OB snapshot
  const eMin = Number(signal.entry_min);
  const eMax = Number(signal.entry_max);
  const sl = Number(signal.stop_loss);
  const r = Math.abs(eMax - sl);
  const lo = eMin < eMax ? eMin : eMin - (r > 0 ? r * 0.15 : eMin * 0.002);
  const hi = eMin < eMax ? eMax : eMax + (r > 0 ? r * 0.15 : eMax * 0.002);
  return {
    zones: [
      {
        low: Math.min(lo, hi),
        high: Math.max(lo, hi),
        direction: dir,
        label: `OB ZONE (${signal.timeframe}) [${signal.strategy_version}]`,
        kind: "htf",
        startTsMs: fallbackTs,
      },
    ],
    source: "fallback",
  };
}
