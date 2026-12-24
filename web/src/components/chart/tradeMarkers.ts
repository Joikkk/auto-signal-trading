import { LineType, registerIndicator, registerOverlay, type KLineData, type OverlayFigure } from "klinecharts";

/** One entry/exit/TP event drawn on the evaluation chart. */
export interface TradeMarker {
  /** Event time (ms). Forward-test times are candle CLOSE times, so the marker goes on the candle containing `timeMs - 1`. */
  timeMs: number;
  /** Execution price; null = use the close of the candle it lands on (e.g. TIMEOUT). */
  price: number | null;
  kind: "entry" | "tp" | "exit";
  /** Short label, e.g. "ENTRY 100.5" or "EXIT SL". */
  label: string;
  /** Trade direction: LONG entry arrow sits below the candle pointing up; SHORT entry above pointing down. */
  direction: "LONG" | "SHORT";
  tone: "entry" | "win" | "loss" | "neutral";
}

export const TRADE_MARKER_OVERLAY = "tradeMarker";
export const OB_ZONE_BOX_OVERLAY = "obZoneBox";
export const CHOCH_MARKER_OVERLAY = "chochMarker";
export const USER_RECT_BOX_OVERLAY = "userRectBox";
export const STOCH_RSI_INDICATOR = "STOCH_RSI";

export interface ChochMarker {
  timeMs: number;
  price: number;
  direction: "BULLISH" | "BEARISH";
  label: string;
  archived?: boolean;
}

export interface ObZoneOverlay {
  obId?: string;
  low: number;
  high: number;
  direction: "BULLISH" | "BEARISH";
  label: string;
  kind: "htf" | "context" | "refined" | "ltf";
  /** Origin candle open timestamp (ms). Box starts at this candle and extends to the right edge. */
  startTsMs?: number | null;
  score?: number;
  sources?: string[];
  borderStyle?: "solid" | "dashed";
  isLockedFirstHit?: boolean;
  overlapNote?: string;
  overlapsWith?: string[];
}

const TONE_COLORS: Record<TradeMarker["tone"], string> = {
  entry: "#38bdf8",
  win: "#10b981",
  loss: "#f43f5e",
  neutral: "#94a3b8",
};

let registered = false;

/**
 * Registers custom chart overlays:
 * 1) `tradeMarker`: small arrow + label pinned to one candle (Performance evaluation only).
 * 2) `obZoneBox`: shaded Order Block rectangle (supports solid HTF & dashed LTF styles).
 * 3) `chochMarker`: crisp Change of Character (CHoCH) close-body marker + label.
 */
export function ensureTradeMarkerOverlay(): void {
  if (registered) return;
  registered = true;
  registerOverlay({
    name: TRADE_MARKER_OVERLAY,
    totalStep: 2,
    needDefaultPointFigure: false,
    needDefaultXAxisFigure: false,
    needDefaultYAxisFigure: false,
    createPointFigures: ({ overlay, coordinates }): OverlayFigure[] => {
      const p = coordinates[0];
      if (!p) return [];
      const data = (overlay.extendData ?? {}) as { text?: string; color?: string; below?: boolean };
      const color = data.color ?? "#94a3b8";
      const below = data.below ?? true;
      const gap = 4;
      const size = 7;
      const tipY = below ? p.y + gap : p.y - gap;
      const baseY = below ? tipY + size : tipY - size;
      const arrow: OverlayFigure = {
        type: "polygon",
        attrs: {
          coordinates: [
            { x: p.x, y: tipY },
            { x: p.x - size * 0.7, y: baseY },
            { x: p.x + size * 0.7, y: baseY },
          ],
        },
        styles: { style: "fill", color },
        ignoreEvent: true,
      };
      const label: OverlayFigure = {
        type: "text",
        attrs: { x: p.x, y: below ? baseY + 2 : baseY - 2, text: data.text ?? "", align: "center", baseline: below ? "top" : "bottom" },
        styles: {
          color: "#0b0f17",
          size: 10,
          weight: "bold",
          backgroundColor: color,
          borderRadius: 3,
          paddingLeft: 4,
          paddingRight: 4,
          paddingTop: 2,
          paddingBottom: 2,
        },
        ignoreEvent: true,
      };
      return [arrow, label];
    },
  });

  registerOverlay({
    name: OB_ZONE_BOX_OVERLAY,
    totalStep: 3,
    needDefaultPointFigure: false,
    needDefaultXAxisFigure: false,
    needDefaultYAxisFigure: false,
    createPointFigures: ({ overlay, coordinates, bounding }): OverlayFigure[] => {
      if (coordinates.length < 2) return [];
      const yTop = Math.min(coordinates[0].y, coordinates[1].y);
      const yBottom = Math.max(coordinates[0].y, coordinates[1].y);
      const height = Math.max(2, yBottom - yTop);
      const rawStartX = coordinates[0].x;
      // If origin candle is scrolled off to the right of the viewport, don't draw a box.
      if (rawStartX > bounding.width) return [];
      const startX = Math.max(0, rawStartX);
      const width = Math.max(24, bounding.width - startX);
      const data = (overlay.extendData ?? {}) as {
        label?: string;
        fillColor?: string;
        borderColor?: string;
        badgeColor?: string;
        borderStyle?: "solid" | "dashed";
        borderSize?: number;
        labelAlign?: "top" | "bottom";
      };
      const fillColor = data.fillColor ?? "rgba(16, 185, 129, 0.16)";
      const borderColor = data.borderColor ?? "#10b981";
      const badgeColor = data.badgeColor ?? borderColor;
      const isDashed = data.borderStyle === "dashed";
      const borderSize = typeof data.borderSize === "number" ? data.borderSize : 1.5;
      const box: OverlayFigure = {
        type: "rect",
        attrs: { x: startX, y: yTop, width, height },
        styles: {
          style: "stroke_fill",
          color: fillColor,
          borderColor,
          borderSize,
          borderStyle: isDashed ? "dashed" : "solid",
          borderDashedValue: isDashed ? [5, 4] : [0, 0],
        },
        ignoreEvent: true,
      };
      const placeBottom = data.labelAlign === "bottom";
      const text: OverlayFigure = {
        type: "text",
        attrs: {
          x: bounding.width - 8,
          y: placeBottom ? yBottom - 4 : yTop + 4,
          text: data.label ?? "OB ZONE",
          align: "right",
          baseline: placeBottom ? "bottom" : "top",
        },
        styles: {
          color: "#0b0f17",
          size: 10,
          weight: "bold",
          backgroundColor: badgeColor,
          borderRadius: 3,
          paddingLeft: 5,
          paddingRight: 5,
          paddingTop: 2,
          paddingBottom: 2,
        },
        ignoreEvent: true,
      };
      return [box, text];
    },
  });

  registerOverlay({
    name: CHOCH_MARKER_OVERLAY,
    totalStep: 2,
    needDefaultPointFigure: false,
    needDefaultXAxisFigure: false,
    needDefaultYAxisFigure: false,
    createPointFigures: ({ overlay, coordinates }): OverlayFigure[] => {
      const p = coordinates[0];
      if (!p) return [];
      const data = (overlay.extendData ?? {}) as { text?: string; color?: string; above?: boolean };
      const color = data.color ?? "#22d3ee";
      const above = data.above ?? true;
      const r = 6;
      const diamond: OverlayFigure = {
        type: "polygon",
        attrs: {
          coordinates: [
            { x: p.x, y: p.y - r },
            { x: p.x + r, y: p.y },
            { x: p.x, y: p.y + r },
            { x: p.x - r, y: p.y },
          ],
        },
        styles: { style: "fill", color },
        ignoreEvent: true,
      };
      const label: OverlayFigure = {
        type: "text",
        attrs: {
          x: p.x,
          y: above ? p.y - r - 4 : p.y + r + 4,
          text: data.text ?? "CHoCH",
          align: "center",
          baseline: above ? "bottom" : "top",
        },
        styles: {
          color: "#0b0f17",
          size: 10,
          weight: "bold",
          backgroundColor: color,
          borderRadius: 3,
          paddingLeft: 5,
          paddingRight: 5,
          paddingTop: 2,
          paddingBottom: 2,
        },
        ignoreEvent: true,
      };
      return [diamond, label];
    },
  });

  // 4) Interactive 2-point Rectangle / Box drawing tool for Vela Left Drawing Rail
  registerOverlay({
    name: USER_RECT_BOX_OVERLAY,
    totalStep: 3,
    needDefaultPointFigure: true,
    needDefaultXAxisFigure: true,
    needDefaultYAxisFigure: true,
    createPointFigures: ({ overlay, coordinates }): OverlayFigure[] => {
      if (coordinates.length < 2) return [];
      const x1 = Math.min(coordinates[0].x, coordinates[1].x);
      const y1 = Math.min(coordinates[0].y, coordinates[1].y);
      const width = Math.max(2, Math.abs(coordinates[1].x - coordinates[0].x));
      const height = Math.max(2, Math.abs(coordinates[1].y - coordinates[0].y));
      const ext = (overlay.extendData ?? {}) as { color?: string; fillColor?: string };
      const borderColor = ext.color ?? "#22d3ee";
      const fillColor = ext.fillColor ?? "rgba(34, 211, 238, 0.14)";
      return [
        {
          type: "rect",
          attrs: { x: x1, y: y1, width, height },
          styles: {
            style: "stroke_fill",
            color: fillColor,
            borderColor,
            borderSize: 1.5,
          },
        },
      ];
    },
  });

  // 5) Native Stochastic RSI (14, 14, 3, 3) bottom pane indicator
  registerIndicator({
    name: STOCH_RSI_INDICATOR,
    shortName: "StochRSI",
    calcParams: [14, 14, 3, 3],
    figures: [
      { key: "k", title: "K: ", type: "line" },
      { key: "d", title: "D: ", type: "line" },
    ],
    styles: {
      lines: [
        { color: "#2962FF", size: 1.5, smooth: false, style: LineType.Solid, dashedValue: [] },
        { color: "#FF6D00", size: 1.5, smooth: false, style: LineType.Solid, dashedValue: [] },
      ],
    },
    calc: (dataList: KLineData[], indicator) => {
      const [rsiLen = 14, stochLen = 14, smoothK = 3, smoothD = 3] = indicator.calcParams as number[];
      const n = dataList.length;
      const rsiVals: number[] = new Array(n).fill(50);
      let avgGain = 0;
      let avgLoss = 0;

      for (let i = 1; i < n; i++) {
        const diff = dataList[i].close - dataList[i - 1].close;
        const gain = diff > 0 ? diff : 0;
        const loss = diff < 0 ? -diff : 0;
        if (i <= rsiLen) {
          avgGain += gain / rsiLen;
          avgLoss += loss / rsiLen;
        } else {
          avgGain = (avgGain * (rsiLen - 1) + gain) / rsiLen;
          avgLoss = (avgLoss * (rsiLen - 1) + loss) / rsiLen;
        }
        if (i >= rsiLen) {
          rsiVals[i] = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
        }
      }

      const rawStoch: number[] = new Array(n).fill(50);
      for (let i = stochLen - 1; i < n; i++) {
        let lo = Infinity;
        let hi = -Infinity;
        for (let j = i - stochLen + 1; j <= i; j++) {
          if (rsiVals[j] < lo) lo = rsiVals[j];
          if (rsiVals[j] > hi) hi = rsiVals[j];
        }
        rawStoch[i] = hi > lo ? ((rsiVals[i] - lo) / (hi - lo)) * 100 : 50;
      }

      const kVals: number[] = new Array(n).fill(50);
      for (let i = 0; i < n; i++) {
        const start = Math.max(0, i - smoothK + 1);
        let sum = 0;
        for (let j = start; j <= i; j++) sum += rawStoch[j];
        kVals[i] = sum / (i - start + 1);
      }

      const result: Array<{ k?: number; d?: number }> = [];
      for (let i = 0; i < n; i++) {
        const start = Math.max(0, i - smoothD + 1);
        let sum = 0;
        for (let j = start; j <= i; j++) sum += kVals[j];
        const dVal = sum / (i - start + 1);
        result.push(i < rsiLen + stochLen ? {} : { k: kVals[i], d: dVal });
      }
      return result;
    },
  });
}

export function markerColor(tone: TradeMarker["tone"]): string {
  return TONE_COLORS[tone];
}

/** Index of the candle whose period contains `timeMs - 1` (event times are candle close times). */
export function findCandleIndex(rows: KLineData[], timeMs: number): number {
  const t = timeMs - 1;
  if (rows.length === 0 || t < rows[0].timestamp) return -1;
  let lo = 0;
  let hi = rows.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (rows[mid].timestamp <= t) lo = mid;
    else hi = mid - 1;
  }
  // Beyond the last loaded candle by more than one bar -> not in view
  if (lo === rows.length - 1 && rows.length >= 2) {
    const step = rows[rows.length - 1].timestamp - rows[rows.length - 2].timestamp;
    if (t >= rows[lo].timestamp + step) return -1;
  }
  return lo;
}

/** LONG entry & SHORT exit go below the candle; SHORT entry & LONG exit/TP go above. */
export function markerBelow(m: TradeMarker): boolean {
  const isLong = m.direction === "LONG";
  return m.kind === "entry" ? isLong : !isLong;
}
