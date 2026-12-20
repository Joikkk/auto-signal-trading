import type { KLineData } from "klinecharts";
import { roundIdxPrice } from "@/lib/idx-tick";
import type { ChartZoneOverlay, Market, RuleCheck } from "@/lib/types";

export interface OnDemandAnalysis {
  recommendation: "BUY (LONG)" | "SELL (SHORT)" | "WAIT / NEUTRAL";
  direction: "LONG" | "SHORT";
  score: number;
  trend: "UP" | "DOWN" | "NEUTRAL";
  rsi: number;
  macdHist: number;
  volRatio: number;
  atr: number;
  entryMin: number;
  entryMax: number;
  stopLoss: number;
  tp1: number;
  tp2: number;
  tp3: number;
  rr: number;
  slPct: number;
  patterns: string[];
  supportZones: ChartZoneOverlay[];
  resistanceZones: ChartZoneOverlay[];
  checks: RuleCheck[];
  summaryText: string;
}

function calcEma(values: number[], period: number): number[] {
  const k = 2 / (period + 1);
  const out: number[] = [];
  let prev = values[0] ?? 0;
  for (let i = 0; i < values.length; i++) {
    prev = i === 0 ? values[i] : values[i] * k + prev * (1 - k);
    out.push(prev);
  }
  return out;
}

function calcRsi(closes: number[], period = 14): number[] {
  const out = new Array(closes.length).fill(50);
  if (closes.length <= period) return out;
  let avgGain = 0;
  let avgLoss = 0;
  for (let i = 1; i <= period; i++) {
    const d = closes[i] - closes[i - 1];
    if (d > 0) avgGain += d;
    else avgLoss -= d;
  }
  avgGain /= period;
  avgLoss /= period;
  out[period] = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
  for (let i = period + 1; i < closes.length; i++) {
    const d = closes[i] - closes[i - 1];
    avgGain = (avgGain * (period - 1) + Math.max(d, 0)) / period;
    avgLoss = (avgLoss * (period - 1) + Math.max(-d, 0)) / period;
    out[i] = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
  }
  return out;
}

function calcAtr(candles: KLineData[], period = 14): number {
  if (candles.length < 2) return 0;
  const trs: number[] = [];
  for (let i = 1; i < candles.length; i++) {
    const h = candles[i].high;
    const l = candles[i].low;
    const pc = candles[i - 1].close;
    trs.push(Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc)));
  }
  const slice = trs.slice(-period);
  return slice.reduce((a, b) => a + b, 0) / Math.max(slice.length, 1);
}

function fmtPrice(price: number, market: Market, dir: "up" | "down"): number {
  if (market === "idx") return roundIdxPrice(price, dir);
  if (price >= 10) return Number(price.toFixed(2));
  if (price >= 1) return Number(price.toFixed(4));
  if (price >= 0.01) return Number(price.toFixed(5));
  if (price >= 0.0001) return Number(price.toFixed(6));
  return Number(price.toFixed(8));
}

/**
 * Deterministic on-demand analyzer for ANY open chart (0 API calls, runs instantly in browser).
 * Mirrors PRD v1.1 Lampiran A rules (EMA 20/50/200, RSI 14, MACD, ATR, confirmed N=5 pivots, S&R, patterns).
 */
export function analyzeCandlesOnDemand(
  candles: KLineData[],
  market: Market
): OnDemandAnalysis | null {
  if (candles.length < 30) return null;

  const closes = candles.map((c) => c.close);
  const volumes = candles.map((c) => c.volume ?? 0);
  const last = candles[candles.length - 1];
  const prev = candles[candles.length - 2];

  const ema20 = calcEma(closes, 20);
  const ema50 = calcEma(closes, 50);
  const ema12 = calcEma(closes, 12);
  const ema26 = calcEma(closes, 26);
  const macdLine = ema12.map((v, i) => v - ema26[i]);
  const signalLine = calcEma(macdLine, 9);
  const macdHist = macdLine.map((v, i) => v - signalLine[i]);
  const rsiArr = calcRsi(closes, 14);
  const atrVal = Math.max(calcAtr(candles, 14), last.close * 0.002);

  const e20 = ema20[ema20.length - 1];
  const e50 = ema50[ema50.length - 1];
  const rsiNow = rsiArr[rsiArr.length - 1];
  const rsiPrev = rsiArr[rsiArr.length - 2];
  const histNow = macdHist[macdHist.length - 1];
  const histPrev = macdHist[macdHist.length - 2];

  const priorVols = volumes.slice(-21, -1);
  const volMa20 =
    priorVols.length >= 20
      ? priorVols.reduce((a, b) => a + b, 0) / priorVols.length
      : 0;
  const volRatio = volMa20 > 0 ? (last.volume ?? 0) / volMa20 : 1;

  const trend: "UP" | "DOWN" | "NEUTRAL" =
    e20 > e50 && last.close > e50
      ? "UP"
      : e20 < e50 && last.close < e50
      ? "DOWN"
      : "NEUTRAL";

  // Confirmed swing pivots (N=5 left & right, anti-lookahead)
  const pivotHighs: number[] = [];
  const pivotLows: number[] = [];
  const n = 5;
  for (let i = n; i < candles.length - n; i++) {
    let isHigh = true;
    let isLow = true;
    for (let j = i - n; j <= i + n; j++) {
      if (j === i) continue;
      if (candles[j].high > candles[i].high) isHigh = false;
      if (candles[j].low < candles[i].low) isLow = false;
    }
    if (isHigh) pivotHighs.push(candles[i].high);
    if (isLow) pivotLows.push(candles[i].low);
  }

  // Cluster pivots within 0.5 * ATR into S&R zones
  const radius = 0.5 * atrVal;
  const clusterLevels = (levels: number[]): ChartZoneOverlay[] => {
    const sorted = [...levels].sort((a, b) => a - b);
    const groups: number[][] = [];
    for (const lv of sorted) {
      const g = groups[groups.length - 1];
      if (!g || lv - g[g.length - 1] > radius) groups.push([lv]);
      else g.push(lv);
    }
    return groups
      .map((g) => ({
        low: Math.min(...g),
        high: Math.max(...g),
        strength: g.length,
        is_major: g.length >= 3,
      }))
      .sort((a, b) => b.strength - a.strength);
  };

  const allZones = clusterLevels([...pivotHighs, ...pivotLows]);
  const supportZones = allZones.filter((z) => (z.low + z.high) / 2 <= last.close).slice(0, 3);
  const resistanceZones = allZones.filter((z) => (z.low + z.high) / 2 > last.close).slice(0, 3);

  // Candlestick pattern check
  const patterns: string[] = [];
  const b2 = Math.abs(last.close - last.open);
  const r2 = Math.max(last.high - last.low, 1e-12);
  const b1 = Math.abs(prev.close - prev.open);
  const lw2 = Math.min(last.open, last.close) - last.low;
  const uw2 = last.high - Math.max(last.open, last.close);
  if (prev.close < prev.open && last.close > last.open && b2 >= b1 && last.open <= prev.close && last.close >= prev.open && b2 / r2 >= 0.5) {
    patterns.push("Bullish Engulfing");
  }
  if (prev.close > prev.open && last.close < last.open && b2 >= b1 && last.open >= prev.close && last.close <= prev.open && b2 / r2 >= 0.5) {
    patterns.push("Bearish Engulfing");
  }
  if (lw2 >= 2 * Math.max(b2, 1e-12) && lw2 / r2 >= 0.6 && uw2 / r2 <= 0.25) {
    patterns.push("Hammer / Pin Bar");
  }
  if (uw2 >= 2 * Math.max(b2, 1e-12) && uw2 / r2 >= 0.6 && lw2 / r2 <= 0.25) {
    patterns.push("Shooting Star");
  }
  if (b2 / r2 >= 0.85) {
    patterns.push(last.close > last.open ? "Bullish Marubozu" : "Bearish Marubozu");
  }

  // Decide direction (IDX is LONG-only; Crypto picks stronger side)
  const bullBias =
    (trend === "UP" ? 2 : 0) +
    (histNow > 0 ? 1 : 0) +
    (rsiNow >= 45 && rsiNow <= 68 && rsiNow >= rsiPrev ? 1 : 0);
  const bearBias =
    (trend === "DOWN" ? 2 : 0) +
    (histNow < 0 ? 1 : 0) +
    (rsiNow <= 55 && rsiNow >= 32 && rsiNow <= rsiPrev ? 1 : 0);

  const direction: "LONG" | "SHORT" =
    market === "idx" ? "LONG" : bearBias > bullBias ? "SHORT" : "LONG";

  // Sub-scores (0-100 each)
  const alignedTrend = (direction === "LONG" && trend === "UP") || (direction === "SHORT" && trend === "DOWN");
  const sTrend = alignedTrend ? 90 : trend === "NEUTRAL" ? 50 : 20;

  const nearSup = supportZones.some((z) => Math.abs(last.close - z.high) <= atrVal);
  const nearRes = resistanceZones.some((z) => Math.abs(last.close - z.low) <= atrVal);
  const nearGoodZone = direction === "LONG" ? nearSup : nearRes;
  const sSr = nearGoodZone ? 85 : 55;

  const rsiGood =
    direction === "LONG"
      ? (rsiNow >= 45 && rsiNow <= 65 && rsiNow >= rsiPrev) || (rsiPrev < 35 && rsiNow > rsiPrev)
      : (rsiNow >= 35 && rsiNow <= 55 && rsiNow <= rsiPrev) || (rsiPrev > 65 && rsiNow < rsiPrev);
  const macdGood = direction === "LONG" ? histNow > 0 && histNow >= histPrev : histNow < 0 && histNow <= histPrev;
  const sMom = (rsiGood ? 50 : rsiNow > 30 && rsiNow < 72 ? 25 : 0) + (macdGood ? 50 : 20);

  const hasDirPattern = patterns.some((p) =>
    direction === "LONG"
      ? p.includes("Bullish") || p.includes("Hammer")
      : p.includes("Bearish") || p.includes("Shooting")
  );
  const sPat = hasDirPattern ? 80 : 30;
  const sVol = volRatio >= 1.8 ? 90 : volRatio >= 1.2 ? 65 : 35;

  const score = Math.round(
    0.30 * sTrend + 0.25 * sSr + 0.20 * sMom + 0.10 * sPat + 0.15 * sVol
  );

  // Conservative Entry Zone, SL, TP1-TP3
  let entryMin: number;
  let entryMax: number;
  let stopLoss: number;
  let tp1: number;
  let tp2: number;
  let tp3: number;

  if (direction === "LONG") {
    const recentLow = pivotLows[pivotLows.length - 1] ?? Math.min(...candles.slice(-10).map((c) => c.low));
    const rawSl = Math.min(recentLow - 0.5 * atrVal, last.close - 1.2 * atrVal);
    entryMin = fmtPrice(last.close - 0.25 * atrVal, market, "up");
    entryMax = fmtPrice(last.close, market, "down");
    if (entryMin > entryMax) entryMin = entryMax;
    stopLoss = fmtPrice(Math.max(rawSl, entryMax * 0.90), market, "down");
    const r = Math.max(entryMax - stopLoss, atrVal * 0.5);
    tp1 = fmtPrice(entryMax + 1.5 * r, market, "down");
    tp2 = fmtPrice(entryMax + 2.5 * r, market, "down");
    tp3 = fmtPrice(entryMax + 4.0 * r, market, "down");
  } else {
    const recentHigh = pivotHighs[pivotHighs.length - 1] ?? Math.max(...candles.slice(-10).map((c) => c.high));
    const rawSl = Math.max(recentHigh + 0.5 * atrVal, last.close + 1.2 * atrVal);
    entryMin = fmtPrice(last.close, market, "up");
    entryMax = fmtPrice(last.close + 0.25 * atrVal, market, "down");
    if (entryMin > entryMax) entryMax = entryMin;
    stopLoss = fmtPrice(Math.min(rawSl, entryMin * 1.10), market, "up");
    const r = Math.max(stopLoss - entryMin, atrVal * 0.5);
    tp1 = fmtPrice(Math.max(entryMin - 1.5 * r, entryMin * 0.5), market, "up");
    tp2 = fmtPrice(Math.max(entryMin - 2.5 * r, entryMin * 0.4), market, "up");
    tp3 = fmtPrice(Math.max(entryMin - 4.0 * r, entryMin * 0.25), market, "up");
  }

  const worstEntry = direction === "LONG" ? entryMax : entryMin;
  const rUnit = Math.abs(worstEntry - stopLoss);
  const rr = rUnit > 0 ? Number((Math.abs(tp1 - worstEntry) / rUnit).toFixed(2)) : 1.5;
  const slPct = worstEntry > 0 ? Number(((rUnit / worstEntry) * 100).toFixed(2)) : 0;

  const recommendation: OnDemandAnalysis["recommendation"] =
    score >= 65
      ? direction === "LONG"
        ? "BUY (LONG)"
        : "SELL (SHORT)"
      : "WAIT / NEUTRAL";

  const summaryText =
    recommendation === "WAIT / NEUTRAL"
      ? `Skor ${score}/100 belum memenuhi ambang kuat (≥ 65). Tren ${trend}, RSI ${rsiNow.toFixed(1)}, Volume ${volRatio.toFixed(2)}× MA20 — disarankan tunggu konfirmasi lebih jelas.`
      : `Setup ${recommendation} terdeteksi (Skor ${score}/100). Tren ${trend}, RSI ${rsiNow.toFixed(1)}, Volume ${volRatio.toFixed(2)}× MA20, estimasi SL ${slPct}% dengan R:R 1:${rr}.`;

  const checks: RuleCheck[] = [
    {
      group: "Tren EMA",
      label: `Status ${trend} (EMA20 ${e20.toFixed(2)} vs EMA50 ${e50.toFixed(2)})`,
      passed: alignedTrend,
      weight_in_combined: 30,
    },
    {
      group: "S&R",
      label: nearGoodZone
        ? `Harga dekat zona ${direction === "LONG" ? "Support" : "Resistance"} terkonfirmasi`
        : "Harga di tengah range (jauh dari S&R terdekat)",
      passed: nearGoodZone,
      weight_in_combined: 25,
    },
    {
      group: "Momentum",
      label: `RSI(14) ${rsiNow.toFixed(1)} • MACD Hist ${histNow >= 0 ? "+" : ""}${histNow.toFixed(4)}`,
      passed: rsiGood || macdGood,
      weight_in_combined: 20,
    },
    {
      group: "Pola",
      label: patterns.length > 0 ? patterns.join(", ") : "Belum ada pola candlestick kuat",
      passed: hasDirPattern,
      weight_in_combined: 10,
    },
    {
      group: "Volume",
      label: `Volume ${volRatio.toFixed(2)}× MA20`,
      passed: volRatio >= 1.2,
      weight_in_combined: 15,
    },
  ];

  return {
    recommendation,
    direction,
    score,
    trend,
    rsi: Number(rsiNow.toFixed(1)),
    macdHist: Number(histNow.toFixed(4)),
    volRatio: Number(volRatio.toFixed(2)),
    atr: Number(atrVal.toFixed(4)),
    entryMin,
    entryMax,
    stopLoss,
    tp1,
    tp2,
    tp3,
    rr,
    slPct,
    patterns,
    supportZones,
    resistanceZones,
    checks,
    summaryText,
  };
}
