"use client";

import { useEffect, useRef, useState } from "react";
import { init, dispose, LineType, type Chart, type KLineData } from "klinecharts";
import { Trash2 } from "lucide-react";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { ChartZoneOverlay, Market } from "@/lib/types";
import {
  CHOCH_MARKER_OVERLAY,
  OB_ZONE_BOX_OVERLAY,
  TRADE_MARKER_OVERLAY,
  ensureTradeMarkerOverlay,
  findCandleIndex,
  markerBelow,
  markerColor,
  type ChochMarker,
  type ObZoneOverlay,
  type TradeMarker,
} from "./tradeMarkers";

export type { ChochMarker, ObZoneOverlay, TradeMarker } from "./tradeMarkers";

export interface SignalOverlayProps {
  entryMin: number;
  entryMax: number;
  stopLoss: number;
  bepTriggerPrice?: number | null;
  tp1: number;
  tp2: number;
  tp3: number;
  supportZones?: ChartZoneOverlay[];
  resistanceZones?: ChartZoneOverlay[];
}

const CRYPTO_TFS = ["5m", "15m", "1h", "2h", "4h", "1d", "1w"];
const TF_MS: Record<string, number> = {
  "5m": 300_000,
  "15m": 900_000,
  "1h": 3_600_000,
  "2h": 7_200_000,
  "4h": 14_400_000,
  "1d": 86_400_000,
  "1w": 604_800_000,
};
const BINANCE_MAX_LIMIT = 1000;
const FOCUS_PAD_BARS = 60;

/**
 * Crypto kline request. With a focus range (evaluation of a past trade) the window is placed so the
 * entry candle (and the exit when it fits in 1000 bars) is loaded; `live` = window ends at now.
 */
function cryptoKlineQuery(tf: string, focusFrom?: number, focusTo?: number | null): { qs: string; live: boolean } {
  const step = TF_MS[tf] ?? 3_600_000;
  if (!focusFrom) return { qs: "limit=300", live: true };
  const now = Date.now();
  const end = focusTo ?? now;
  const spanBars = Math.ceil((end - focusFrom) / step);
  if (spanBars + 2 * FOCUS_PAD_BARS <= BINANCE_MAX_LIMIT) {
    const endTime = Math.min(now, end + FOCUS_PAD_BARS * step);
    const live = endTime >= now - step;
    return { qs: live ? `limit=${BINANCE_MAX_LIMIT}` : `endTime=${endTime}&limit=${BINANCE_MAX_LIMIT}`, live };
  }
  // Very long trade: anchor on the entry so it is always visible
  const startTime = focusFrom - FOCUS_PAD_BARS * step;
  return { qs: `startTime=${startTime}&limit=${BINANCE_MAX_LIMIT}`, live: false };
}
const IDX_TFS = ["1d", "1w", "1h", "15m", "5m"];
const INDICATORS = ["EMA", "MA", "BOLL", "VOL", "RSI", "MACD", "KDJ"] as const;
const DRAW_TOOLS = [
  { id: "segment", label: "Trendline" },
  { id: "rayLine", label: "Ray" },
  { id: "horizontalStraightLine", label: "Horizontal" },
  { id: "fibonacciLine", label: "Fib" },
  { id: "parallelStraightLine", label: "Channel" },
] as const;

function formatPrice(v: number): string {
  if (!Number.isFinite(v)) return "";
  const abs = Math.abs(v);
  const digits = abs >= 1000 ? 0 : abs >= 10 ? 2 : abs >= 1 ? 4 : abs >= 0.01 ? 5 : 8;
  return v.toLocaleString("en-US", { maximumFractionDigits: digits });
}

export function TradingChart({
  market,
  symbol,
  defaultTimeframe,
  signalOverlay,
  obZones,
  chochMarkers,
  radarMode = false,
  onLivePrice,
  onCandlesLoaded,
  tradeMarkers,
  focusRange,
}: {
  market: Market;
  symbol: string;
  defaultTimeframe?: string;
  signalOverlay?: SignalOverlayProps;
  /** Shaded Order Block zones (merged HTF OB + dashed LTF OB). */
  obZones?: ObZoneOverlay[];
  /** CHoCH close-body markers on the chart. */
  chochMarkers?: ChochMarker[];
  /** Strictly non-call OB Radar mode: hides Entry/SL/TP/S&R/Entry-Exit controls. */
  radarMode?: boolean;
  onLivePrice?: (price: number) => void;
  onCandlesLoaded?: (candles: KLineData[], timeframe: string) => void;
  /** Entry / TP / exit arrows on the exact candles (Performance evaluation). */
  tradeMarkers?: TradeMarker[];
  /** Load history around this trade instead of only the latest 300 candles (crypto). */
  focusRange?: { fromMs: number; toMs: number | null };
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<Chart | null>(null);
  const tfs = market === "crypto" ? CRYPTO_TFS : IDX_TFS;
  const [tf, setTf] = useState(
    defaultTimeframe && tfs.includes(defaultTimeframe) ? defaultTimeframe : market === "crypto" ? "1h" : "1d"
  );
  const [activeIndicators, setActiveIndicators] = useState<string[]>(["EMA", "VOL"]);
  const [showSignalLines, setShowSignalLines] = useState(!radarMode);
  const [showSrZones, setShowSrZones] = useState(!radarMode);
  const [showChoch, setShowChoch] = useState(true);
  const [showObBoxes, setShowObBoxes] = useState(true);
  const [statusMsg, setStatusMsg] = useState<string>("Memuat chart...");
  const [showMarkers, setShowMarkers] = useState(!radarMode);
  const [loadedRows, setLoadedRows] = useState<KLineData[]>([]);
  const [markerNote, setMarkerNote] = useState<string>("");
  const focusFrom = focusRange?.fromMs;
  const focusTo = focusRange?.toMs ?? null;

  // 1. Initialize KLineChart instance
  useEffect(() => {
    if (!containerRef.current) return;
    ensureTradeMarkerOverlay();
    const chart = init(containerRef.current, {
      styles: {
        grid: {
          horizontal: { color: "#1e293b" },
          vertical: { color: "#1e293b" },
        },
        candle: {
          bar: {
            upColor: "#10b981",
            downColor: "#f43f5e",
            upBorderColor: "#10b981",
            downBorderColor: "#f43f5e",
            upWickColor: "#10b981",
            downWickColor: "#f43f5e",
          },
        },
      },
    });
    chartRef.current = chart;
    if (chart) {
      chart.createIndicator(
        {
          name: "EMA",
          calcParams: [21, 50, 200],
          styles: {
            lines: [
              { color: "#f59e0b", size: 1.5, smooth: false, style: LineType.Solid, dashedValue: [] }, // EMA 21
              { color: "#22d3ee", size: 1.5, smooth: false, style: LineType.Solid, dashedValue: [] }, // EMA 50
              { color: "#a855f7", size: 2, smooth: false, style: LineType.Solid, dashedValue: [] },   // EMA 200
            ],
          },
        },
        false,
        { id: "candle_pane" }
      );
      chart.createIndicator("VOL", false, { id: "pane_VOL" });
    }

    const onResize = () => chart?.resize();
    window.addEventListener("resize", onResize);
    const ro =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => chart?.resize())
        : null;
    if (ro && containerRef.current) ro.observe(containerRef.current);
    return () => {
      window.removeEventListener("resize", onResize);
      ro?.disconnect();
      if (containerRef.current) dispose(containerRef.current);
      chartRef.current = null;
    };
  }, []);

  // 2. Load OHLCV data (Crypto: Binance Vision REST + live WS; IDX: Supabase Storage snapshot)
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !symbol) return;

    let cancelled = false;
    let ws: WebSocket | null = null;

    const loadFromStorage = async (fallbackTf?: string): Promise<KLineData[]> => {
      const supabase = getSupabaseBrowserClient();
      if (!supabase) return [];
      const path = `${market}/${symbol}/${fallbackTf ?? tf}.json`;
      const { data, error } = await supabase.storage.from("ohlcv").download(path);
      if (error || !data) return [];
      const text = await data.text();
      return JSON.parse(text) as KLineData[];
    };

    const loadData = async () => {
      setStatusMsg(`Memuat ${symbol} (${tf})...`);
      try {
        let rows: KLineData[] = [];
        const query = cryptoKlineQuery(tf, focusFrom, focusTo);
        if (market === "crypto") {
          const resp = await fetch(
            `https://data-api.binance.vision/api/v3/klines?symbol=${encodeURIComponent(symbol)}&interval=${tf}&${query.qs}`
          );
          if (resp.ok) {
            const raw = (await resp.json()) as Array<Array<string | number>>;
            rows = raw.map((r) => ({
              timestamp: Number(r[0]),
              open: Number(r[1]),
              high: Number(r[2]),
              low: Number(r[3]),
              close: Number(r[4]),
              volume: Number(r[5]),
            }));
          } else {
            rows = await loadFromStorage();
          }
        } else {
          const idxTicker = symbol.trim().toUpperCase().replace(/\.JK$/i, "");
          let idxSourceLabel = `IDX (${tf.toUpperCase()})`;
          try {
            const resp = await fetch(
              `/api/idx/history?ticker=${encodeURIComponent(idxTicker)}&tf=${encodeURIComponent(tf)}`
            );
            const payload = (await resp.json().catch(() => ({}))) as {
              candles?: KLineData[];
              source_provider?: string;
              timeframe?: string;
              fallback_used?: boolean;
            };
            if (Array.isArray(payload.candles) && payload.candles.length > 0) {
              rows = payload.candles;
              const src = payload.source_provider?.includes("sidecar") ? "IDX Sidecar" : "Yahoo Finance";
              idxSourceLabel = payload.fallback_used
                ? `${src} (Fallback ${(payload.timeframe ?? "1d").toUpperCase()})`
                : `${src} (${(payload.timeframe ?? tf).toUpperCase()})`;
            }
          } catch {
            // fall through to Supabase Storage snapshot
          }
          if (rows.length === 0) {
            rows = await loadFromStorage(tf);
            if (rows.length === 0 && tf !== "1d") {
              rows = await loadFromStorage("1d");
            }
            if (rows.length > 0) {
              idxSourceLabel = `Snapshot Storage (${tf})`;
            }
          }
          if (cancelled) return;
          if (rows.length === 0) {
            setStatusMsg(`Candle ${idxTicker} (${tf.toUpperCase()}) belum tersedia. Coba timeframe 1D.`);
            chart.applyNewData([]);
            return;
          }
          const lastClose = rows[rows.length - 1].close;
          chart.setPriceVolumePrecision(0, 0);
          chart.applyNewData(rows);
          setLoadedRows(rows);
          onLivePrice?.(lastClose);
          onCandlesLoaded?.(rows, tf);
          setStatusMsg(idxSourceLabel);
          return;
        }

        if (cancelled) return;
        if (rows.length === 0) {
          setStatusMsg(`Snapshot OHLCV untuk ${symbol} (${tf}) belum tersedia di Storage.`);
          chart.applyNewData([]);
          return;
        }

        const lastClose = rows[rows.length - 1].close;
        const pricePrecision =
          lastClose >= 10
            ? 2
            : lastClose >= 1
            ? 4
            : lastClose >= 0.01
            ? 5
            : lastClose >= 0.0001
            ? 6
            : 8;
        chart.setPriceVolumePrecision(pricePrecision, 2);
        chart.applyNewData(rows);
        setLoadedRows(rows);
        onLivePrice?.(lastClose);
        onCandlesLoaded?.(rows, tf);
        setStatusMsg(
          query.live
            ? "Live WebSocket (Binance Vision)"
            : "Histori di sekitar trade (Binance Vision)"
        );

        // Connect live WebSocket for Crypto (only when the loaded window reaches the present)
        if (market === "crypto" && query.live) {
          ws = new WebSocket(
            `wss://data-stream.binance.vision/ws/${symbol.toLowerCase()}@kline_${tf}`
          );
          ws.onmessage = (evt) => {
            try {
              const msg = JSON.parse(evt.data);
              const k = msg.k;
              if (!k || cancelled) return;
              const bar: KLineData = {
                timestamp: Number(k.t),
                open: Number(k.o),
                high: Number(k.h),
                low: Number(k.l),
                close: Number(k.c),
                volume: Number(k.v),
              };
              chart.updateData(bar);
              onLivePrice?.(bar.close);
            } catch {
              // ignore malformed tick
            }
          };
        }
      } catch {
        if (!cancelled) setStatusMsg("Gagal memuat data chart.");
      }
    };

    void loadData();
    return () => {
      cancelled = true;
      if (ws) ws.close();
    };
  }, [market, symbol, tf, onLivePrice, focusFrom, focusTo]);

  // 3. Apply programmatic Signal & S&R Overlays
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.removeOverlay({ groupId: "auto_signal_overlay" });

    if (!signalOverlay) return;

    const addLevel = (price: number, color: string) => {
      chart.createOverlay({
        name: "priceLine",
        groupId: "auto_signal_overlay",
        lock: true,
        points: [{ value: price }],
        styles: {
          line: { color, size: 1.5, style: LineType.Dashed },
          text: { color: "#0b0f17", backgroundColor: color },
        },
      });
    };

    if (showSignalLines) {
      addLevel(signalOverlay.entryMax, "#38bdf8");
      addLevel(signalOverlay.entryMin, "#0284c7");
      addLevel(signalOverlay.stopLoss, "#f43f5e");
      if (signalOverlay.bepTriggerPrice != null && Number.isFinite(signalOverlay.bepTriggerPrice)) {
        addLevel(signalOverlay.bepTriggerPrice, "#22d3ee");
      }
      addLevel(signalOverlay.tp1, "#10b981");
      addLevel(signalOverlay.tp2, "#059669");
      addLevel(signalOverlay.tp3, "#047857");
    }

    if (showSrZones) {
      (signalOverlay.supportZones ?? []).slice(0, 2).forEach((z) => {
        addLevel(z.high, "#14b8a6");
      });
      (signalOverlay.resistanceZones ?? []).slice(0, 2).forEach((z) => {
        addLevel(z.low, "#f59e0b");
      });
    }
  }, [signalOverlay, showSignalLines, showSrZones]);

  // 4. Entry / TP / Exit arrows pinned to the exact candles
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.removeOverlay({ groupId: "trade_markers" });
    setMarkerNote("");
    if (!tradeMarkers?.length || loadedRows.length === 0 || !showMarkers) return;

    let missing = 0;
    let entryIdx = -1;
    let lastIdx = -1;
    for (const m of tradeMarkers) {
      const idx = findCandleIndex(loadedRows, m.timeMs);
      if (idx < 0) {
        missing += 1;
        continue;
      }
      const row = loadedRows[idx];
      const below = markerBelow(m);
      const price = m.price ?? row.close;
      chart.createOverlay({
        name: TRADE_MARKER_OVERLAY,
        groupId: "trade_markers",
        lock: true,
        points: [{ timestamp: row.timestamp, value: below ? row.low : row.high }],
        extendData: {
          text: `${m.label} ${formatPrice(price)}`,
          color: markerColor(m.tone),
          below,
        },
      });
      if (m.kind === "entry") entryIdx = idx;
      lastIdx = Math.max(lastIdx, idx);
    }
    if (missing > 0) {
      setMarkerNote(
        missing === tradeMarkers.length
          ? "Candle entry/exit di luar data chart TF ini — coba TF lain."
          : "Sebagian penanda di luar data chart TF ini."
      );
    }
    if (entryIdx >= 0) {
      // scrollToTimestamp pins a candle to the right edge: aim a little past the exit so the whole
      // trade (entry -> exit) is in view, but never so far that the entry scrolls off the left side.
      const span = Math.max(0, lastIdx - entryIdx);
      const target = Math.min(loadedRows.length - 1, entryIdx + Math.min(span + 15, 70));
      chart.scrollToTimestamp(loadedRows[target].timestamp, 0);
    }
  }, [tradeMarkers, loadedRows, showMarkers]);

  // 5. Shaded Order Block zones (merged HTF OB + distinct dashed LTF OB)
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.removeOverlay({ groupId: "ob_zone_boxes" });
    if (!showObBoxes || !obZones?.length || loadedRows.length === 0) return;

    const firstTs = loadedRows[0].timestamp;
    const lastTs = loadedRows[loadedRows.length - 1].timestamp;

    const resolveOriginTs = (startTsMs?: number | null): number => {
      if (!startTsMs || !Number.isFinite(startTsMs) || startTsMs <= 0) return firstTs;
      if (startTsMs <= firstTs) return firstTs;
      if (startTsMs >= lastTs) return lastTs;
      // Binary search for the candle whose open timestamp <= startTsMs (exact origin bar)
      let lo = 0;
      let hi = loadedRows.length - 1;
      while (lo < hi) {
        const mid = (lo + hi + 1) >> 1;
        if (loadedRows[mid].timestamp <= startTsMs) lo = mid;
        else hi = mid - 1;
      }
      return loadedRows[lo].timestamp;
    };

    for (const z of obZones) {
      const isLtf = z.kind === "ltf" || z.kind === "refined";
      // Single consistent color for HTF OB (blue) vs visually separated dashed amber for LTF OB
      const fillColor = isLtf
        ? "rgba(245, 158, 11, 0.18)"
        : radarMode
        ? "rgba(59, 130, 246, 0.15)"
        : z.direction === "BULLISH"
        ? "rgba(16, 185, 129, 0.16)"
        : "rgba(244, 63, 94, 0.16)";
      const borderColor = isLtf
        ? "#f59e0b"
        : radarMode
        ? "#3b82f6"
        : z.direction === "BULLISH"
        ? "#10b981"
        : "#f43f5e";
      const borderStyle = z.borderStyle ?? (isLtf ? "dashed" : "solid");
      const originTs = resolveOriginTs(z.startTsMs);
      chart.createOverlay({
        name: OB_ZONE_BOX_OVERLAY,
        groupId: "ob_zone_boxes",
        lock: true,
        points: [
          { timestamp: originTs, value: z.high },
          { timestamp: lastTs, value: z.low },
        ],
        extendData: {
          label: `${z.label} (${formatPrice(z.low)} – ${formatPrice(z.high)})`,
          fillColor,
          borderColor,
          badgeColor: borderColor,
          borderStyle,
          labelAlign: isLtf ? "bottom" : "top",
        },
      });
    }
  }, [obZones, loadedRows, showObBoxes, radarMode]);

  // 6. CHoCH close-body markers pinned to exact candles
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.removeOverlay({ groupId: "choch_markers" });
    if (!showChoch || !chochMarkers?.length || loadedRows.length === 0) return;

    for (const cm of chochMarkers) {
      const idx = findCandleIndex(loadedRows, cm.timeMs + 1);
      if (idx < 0) continue;
      const row = loadedRows[idx];
      const isBull = cm.direction === "BULLISH";
      chart.createOverlay({
        name: CHOCH_MARKER_OVERLAY,
        groupId: "choch_markers",
        lock: true,
        points: [{ timestamp: row.timestamp, value: isBull ? row.high : row.low }],
        extendData: {
          text: `${cm.label} ${formatPrice(cm.price)}`,
          color: isBull ? "#22d3ee" : "#fb7185",
          above: isBull,
        },
      });
    }
  }, [chochMarkers, loadedRows, showChoch]);

  const toggleIndicator = (name: string) => {
    const chart = chartRef.current;
    if (!chart) return;
    const isMain = name === "EMA" || name === "MA" || name === "BOLL";
    const paneId = isMain ? "candle_pane" : `pane_${name}`;
    if (activeIndicators.includes(name)) {
      chart.removeIndicator(paneId, name);
      setActiveIndicators((prev) => prev.filter((x) => x !== name));
    } else if (name === "EMA") {
      chart.createIndicator(
        {
          name: "EMA",
          calcParams: [21, 50, 200],
          styles: {
            lines: [
              { color: "#f59e0b", size: 1.5, smooth: false, style: LineType.Solid, dashedValue: [] },
              { color: "#22d3ee", size: 1.5, smooth: false, style: LineType.Solid, dashedValue: [] },
              { color: "#a855f7", size: 2, smooth: false, style: LineType.Solid, dashedValue: [] },
            ],
          },
        },
        true,
        { id: paneId }
      );
      setActiveIndicators((prev) => [...prev, name]);
    } else {
      chart.createIndicator(name, isMain, { id: paneId });
      setActiveIndicators((prev) => [...prev, name]);
    }
  };

  return (
    <div className="w-full max-w-full min-w-0 overflow-hidden rounded-xl border border-slate-800 bg-[#121826]">
      {/* TradingView-style Toolbar: scrollable single-row pills on mobile */}
      <div className="space-y-1.5 border-b border-slate-800 px-2.5 py-2 text-xs md:flex md:flex-wrap md:items-center md:justify-between md:gap-2 md:space-y-0 md:px-3">
        <div
          className="no-scrollbar flex flex-nowrap items-center gap-1 overflow-x-auto"
          role="group"
          aria-label="Pilih Timeframe"
        >
          {tfs.map((item) => (
            <button
              key={item}
              type="button"
              onClick={() => setTf(item)}
              aria-pressed={tf === item}
              className={`min-h-[40px] shrink-0 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-xs font-medium transition md:min-h-0 md:rounded md:px-2 md:py-1 ${
                tf === item
                  ? "bg-emerald-500/20 text-emerald-300"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200 active:bg-slate-800"
              }`}
            >
              {item.toUpperCase()}
              {market === "idx" && item === "5m" ? " (Beta)" : ""}
            </button>
          ))}
        </div>

        <div
          className="no-scrollbar flex flex-nowrap items-center gap-1 overflow-x-auto"
          role="group"
          aria-label="Indikator Chart"
        >
          {INDICATORS.map((ind) => (
            <button
              key={ind}
              type="button"
              onClick={() => toggleIndicator(ind)}
              aria-pressed={activeIndicators.includes(ind)}
              className={`min-h-[36px] shrink-0 whitespace-nowrap rounded-md border px-2.5 py-1 text-[11px] font-medium transition md:min-h-0 md:rounded md:px-2 md:py-0.5 ${
                activeIndicators.includes(ind)
                  ? "border-sky-500/40 bg-sky-500/15 text-sky-300"
                  : "border-slate-800 text-slate-400 hover:text-slate-200 active:bg-slate-800"
              }`}
            >
              {ind}
            </button>
          ))}
        </div>
      </div>

      {/* Drawing Tools & Overlay Toggles */}
      <div className="space-y-1.5 border-b border-slate-800/80 bg-[#0e1420] px-2.5 py-1.5 text-[11px] md:flex md:flex-wrap md:items-center md:justify-between md:gap-2 md:space-y-0 md:px-3">
        <div
          className="no-scrollbar flex flex-nowrap items-center gap-1 overflow-x-auto"
          role="group"
          aria-label="Alat Gambar Chart"
        >
          <span className="mr-0.5 shrink-0 text-slate-500">Gambar:</span>
          {DRAW_TOOLS.map((tool) => (
            <button
              key={tool.id}
              type="button"
              onClick={() => chartRef.current?.createOverlay({ name: tool.id, groupId: "user_draw" })}
              className="min-h-[36px] shrink-0 whitespace-nowrap rounded-md border border-slate-800 px-2.5 py-1 text-slate-300 hover:border-slate-600 hover:bg-slate-800 active:bg-slate-800 md:min-h-0 md:rounded md:px-2 md:py-0.5"
            >
              {tool.label}
            </button>
          ))}
          <button
            type="button"
            onClick={() => chartRef.current?.removeOverlay({ groupId: "user_draw" })}
            className="inline-flex min-h-[36px] shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-slate-800 px-2.5 py-1 text-rose-300 hover:bg-rose-500/10 active:bg-rose-500/15 md:min-h-0 md:rounded md:px-2 md:py-0.5"
            title="Hapus gambar manual"
            aria-label="Hapus semua gambar manual"
          >
            <Trash2 className="h-3.5 w-3.5 md:h-3 md:w-3" aria-hidden="true" /> Hapus
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-slate-400 md:justify-end md:gap-3">
          {radarMode ? (
            <div className="flex flex-wrap items-center gap-2.5 text-[10px] sm:text-[11px]">
              <span className="inline-flex items-center gap-1 font-mono text-amber-300">
                <span className="h-0.5 w-3 bg-amber-400" /> EMA 21
              </span>
              <span className="inline-flex items-center gap-1 font-mono text-cyan-300">
                <span className="h-0.5 w-3 bg-cyan-400" /> EMA 50
              </span>
              <span className="inline-flex items-center gap-1 font-mono text-purple-300">
                <span className="h-0.5 w-3 bg-purple-400" /> EMA 200
              </span>
              <label className="inline-flex min-h-[28px] cursor-pointer items-center gap-1">
                <input
                  type="checkbox"
                  checked={showObBoxes}
                  onChange={(e) => setShowObBoxes(e.target.checked)}
                  className="h-3.5 w-3.5 accent-blue-500"
                />
                <span>OB HTF/LTF</span>
              </label>
              <label className="inline-flex min-h-[28px] cursor-pointer items-center gap-1">
                <input
                  type="checkbox"
                  checked={showChoch}
                  onChange={(e) => setShowChoch(e.target.checked)}
                  className="h-3.5 w-3.5 accent-cyan-400"
                />
                <span>CHoCH</span>
              </label>
            </div>
          ) : (
            (signalOverlay || (tradeMarkers?.length ?? 0) > 0) && (
              <div className="flex items-center gap-3">
                {tradeMarkers?.length ? (
                  <label className="inline-flex min-h-[32px] cursor-pointer items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={showMarkers}
                      onChange={(e) => setShowMarkers(e.target.checked)}
                      className="h-4 w-4 accent-sky-500 md:h-3.5 md:w-3.5"
                    />
                    <span>Entry/Exit</span>
                  </label>
                ) : null}
                <label className="inline-flex min-h-[32px] cursor-pointer items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={showSignalLines}
                    onChange={(e) => setShowSignalLines(e.target.checked)}
                    className="h-4 w-4 accent-emerald-500 md:h-3.5 md:w-3.5"
                  />
                  <span>Entry/SL/TP</span>
                </label>
                <label className="inline-flex min-h-[32px] cursor-pointer items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={showSrZones}
                    onChange={(e) => setShowSrZones(e.target.checked)}
                    className="h-4 w-4 accent-amber-500 md:h-3.5 md:w-3.5"
                  />
                  <span>S&amp;R</span>
                </label>
              </div>
            )
          )}
          <span className="truncate text-[10px] text-slate-500 md:text-[11px]">
            {statusMsg}
            {markerNote ? ` • ${markerNote}` : ""}
          </span>
        </div>
      </div>

      <div ref={containerRef} className="h-[320px] w-full min-w-0 sm:h-[400px] lg:h-[460px]" />
    </div>
  );
}
