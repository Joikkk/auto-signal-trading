import { registerOverlay, type KLineData, type OverlayFigure } from "klinecharts";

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

export interface ChochMarker {
  timeMs: number;
  price: number;
  direction: "BULLISH" | "BEARISH";
  label: string;
}

export interface ObZoneOverlay {
  low: number;
  high: number;
  direction: "BULLISH" | "BEARISH";
  label: string;
  kind: "htf" | "refined" | "ltf";
  /** Origin candle open timestamp (ms). Box starts at this candle and extends to the right edge. */
  startTsMs?: number | null;
  score?: number;
  sources?: string[];
  borderStyle?: "solid" | "dashed";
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
        labelAlign?: "top" | "bottom";
      };
      const fillColor = data.fillColor ?? "rgba(59, 130, 246, 0.16)";
      const borderColor = data.borderColor ?? "#3b82f6";
      const badgeColor = data.badgeColor ?? borderColor;
      const isDashed = data.borderStyle === "dashed";
      const box: OverlayFigure = {
        type: "rect",
        attrs: { x: startX, y: yTop, width, height },
        styles: {
          style: "stroke_fill",
          color: fillColor,
          borderColor,
          borderSize: isDashed ? 1.5 : 1.5,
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
