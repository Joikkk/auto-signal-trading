import type { ValidityStatus } from "@/lib/types";

export interface LiveValidity {
  status: ValidityStatus;
  liveRr: number;
  deviationPct: number;
  nearSlWarning: boolean;
}

/**
 * Browser-side port of PRD v1.1 Section 5.6 Live Entry Validity.
 * Keeps Live R:R & price deviation fresh without spamming Supabase writes.
 */
export function computeLiveValidity(params: {
  direction: "LONG" | "SHORT";
  entryMin: number;
  entryMax: number;
  stopLoss: number;
  tp1: number;
  currentPrice: number;
  expiresAt: string;
  missedRatio?: number;
  nearSlRatio?: number;
}): LiveValidity {
  const {
    direction,
    entryMin,
    entryMax,
    stopLoss,
    tp1,
    currentPrice,
    expiresAt,
    missedRatio = 0.45,
    nearSlRatio = 0.35,
  } = params;
  const expired = Date.now() > new Date(expiresAt).getTime();

  if (direction === "LONG") {
    const missedLevel = entryMax + missedRatio * (tp1 - entryMax);
    const nearSlLevel = stopLoss + nearSlRatio * (entryMin - stopLoss);
    const denom = currentPrice - stopLoss;
    const liveRr = denom > 0 ? Number(((tp1 - currentPrice) / denom).toFixed(2)) : 0;
    const deviationPct =
      currentPrice > entryMax
        ? Number((((currentPrice - entryMax) / entryMax) * 100).toFixed(2))
        : currentPrice < entryMin
        ? Number((((currentPrice - entryMin) / entryMin) * 100).toFixed(2))
        : 0;

    if (currentPrice <= stopLoss) return { status: "INVALIDATED", liveRr: 0, deviationPct, nearSlWarning: false };
    if (currentPrice >= missedLevel) return { status: "MISSED", liveRr, deviationPct, nearSlWarning: false };
    if (expired) return { status: "EXPIRED", liveRr, deviationPct, nearSlWarning: false };
    if (currentPrice <= entryMax) {
      return { status: "IDEAL", liveRr, deviationPct, nearSlWarning: currentPrice <= nearSlLevel };
    }
    return { status: "LATE", liveRr, deviationPct, nearSlWarning: false };
  }

  const missedLevel = entryMin - missedRatio * (entryMin - tp1);
  const nearSlLevel = stopLoss - nearSlRatio * (stopLoss - entryMax);
  const denom = stopLoss - currentPrice;
  const liveRr = denom > 0 ? Number(((currentPrice - tp1) / denom).toFixed(2)) : 0;
  const deviationPct =
    currentPrice < entryMin
      ? Number((((entryMin - currentPrice) / entryMin) * 100).toFixed(2))
      : currentPrice > entryMax
      ? Number((((entryMax - currentPrice) / entryMax) * 100).toFixed(2))
      : 0;

  if (currentPrice >= stopLoss) return { status: "INVALIDATED", liveRr: 0, deviationPct, nearSlWarning: false };
  if (currentPrice <= missedLevel) return { status: "MISSED", liveRr, deviationPct, nearSlWarning: false };
  if (expired) return { status: "EXPIRED", liveRr, deviationPct, nearSlWarning: false };
  if (currentPrice >= entryMin) {
    return { status: "IDEAL", liveRr, deviationPct, nearSlWarning: currentPrice >= nearSlLevel };
  }
  return { status: "LATE", liveRr, deviationPct, nearSlWarning: false };
}

export function formatRelativeAge(iso: string): string {
  const sec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (sec < 60) return `${sec}d lalu`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min}m lalu`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr}j lalu`;
  return `${Math.floor(hr / 24)}h lalu`;
}

export function estimateLiquidationPrice(
  direction: "LONG" | "SHORT",
  entryPrice: number,
  leverage: number,
  maintenanceMarginRate = 0.005
): number | null {
  if (leverage <= 1) return null;
  const factor = 1 / leverage - maintenanceMarginRate;
  if (direction === "LONG") return Number((entryPrice * Math.max(0, 1 - factor)).toFixed(6));
  return Number((entryPrice * (1 + factor)).toFixed(6));
}
