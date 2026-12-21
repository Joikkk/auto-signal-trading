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

const TONE_COLORS: Record<TradeMarker["tone"], string> = {
  entry: "#38bdf8",
  win: "#10b981",
  loss: "#f43f5e",
  neutral: "#94a3b8",
};

let registered = false;

/**
 * Small arrow + label pinned to one candle. `extendData` = { text, color, below }:
 * below=true draws the arrow under the price pointing up (LONG entry / SHORT exit), otherwise above pointing down.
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
