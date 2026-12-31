"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { init, dispose, LineType, type Chart, type KLineData } from "klinecharts";
import {
  ArrowLeft,
  Building2,
  ChevronRight,
  Eye,
  EyeOff,
  GitCommitHorizontal,
  GitCompareArrows,
  Layers,
  ListChecks,
  Minus,
  MousePointer2,
  MoveUpRight,
  PanelRightClose,
  PanelRightOpen,
  Radar,
  Redo2,
  Settings2,
  SlidersHorizontal,
  Square,
  Trash2,
  TrendingUp,
  Type,
  Undo2,
  X,
} from "lucide-react";
import {
  CHOCH_MARKER_OVERLAY,
  OB_ZONE_BOX_OVERLAY,
  STOCH_RSI_INDICATOR,
  USER_RECT_BOX_OVERLAY,
  ensureTradeMarkerOverlay,
  findCandleIndex,
  type ChochMarker,
  type ObZoneOverlay,
} from "@/components/chart/tradeMarkers";
import { getDynamicPricePrecision, type RadarChecklistState } from "@/lib/ob-radar-chart";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { Market, ObRadarTfGroup } from "@/lib/types";

const CRYPTO_TFS = ["5m", "15m", "1h", "2h", "4h", "1d", "1w"] as const;
const IDX_TFS = ["1d", "1w", "1h", "15m", "5m"] as const;

interface DrawToolDef {
  id: string;
  label: string;
  short: string;
}

const LEFT_DRAW_TOOLS: DrawToolDef[] = [
  { id: "segment", label: "Trendline", short: "Trend" },
  { id: "rayLine", label: "Ray", short: "Ray" },
  { id: "horizontalStraightLine", label: "Horizontal Line", short: "H-Line" },
  { id: "horizontalRayLine", label: "Horizontal Ray", short: "H-Ray" },
  { id: "userRectBox", label: "Rectangle / Box", short: "Box" },
  { id: "fibonacciLine", label: "Fibonacci Retracement", short: "Fib" },
  { id: "parallelStraightLine", label: "Parallel Channel", short: "Chan" },
  { id: "simpleAnnotation", label: "Text Annotation", short: "Text" },
];

export const DRAWING_COLOR_PALETTE = [
  { name: "Cyan", hex: "#22d3ee" },
  { name: "Hijau", hex: "#10b981" },
  { name: "Merah", hex: "#ef4444" },
  { name: "Kuning", hex: "#f59e0b" },
  { name: "Biru", hex: "#3b82f6" },
  { name: "Ungu", hex: "#a855f7" },
  { name: "Putih", hex: "#f8fafc" },
] as const;

export interface UserDrawingLayer {
  id: string;
  tool: string;
  label: string;
  color: string;
  visible: boolean;
  createdAt: number;
}

interface EmaLineSetting {
  enabled: boolean;
  period: number;
  color: string;
}

interface IndicatorSettingsState {
  emaEnabled: boolean;
  ema21: EmaLineSetting;
  ema50: EmaLineSetting;
  ema200: EmaLineSetting;
  htfObEnabled: boolean;
  bullishObColor: string;
  bearishObColor: string;
  contextObEnabled: boolean;
  ltfObEnabled: boolean;
  ltfBullishColor: string;
  ltfBearishColor: string;
  chochEnabled: boolean;
  stochRsiEnabled: boolean;
  stochParams: [number, number, number, number];
  volEnabled: boolean;
}

const DEFAULT_SETTINGS: IndicatorSettingsState = {
  emaEnabled: true,
  ema21: { enabled: true, period: 21, color: "#f59e0b" },
  ema50: { enabled: true, period: 50, color: "#22d3ee" },
  ema200: { enabled: true, period: 200, color: "#a855f7" },
  htfObEnabled: true,
  bullishObColor: "#10b981", // HTF Bullish OB: Hijau
  bearishObColor: "#ef4444", // HTF Bearish OB: Merah
  contextObEnabled: false,
  ltfObEnabled: true,
  ltfBullishColor: "#3b82f6", // LTF Bullish OB: Biru
  ltfBearishColor: "#f97316", // LTF Bearish OB: Oranye
  chochEnabled: true,
  stochRsiEnabled: false,
  stochParams: [14, 14, 3, 3],
  volEnabled: true,
};

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace("#", "");
  if (clean.length !== 6) return `rgba(59, 130, 246, ${alpha})`;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function fmtPrice(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(Number(v))) return "—";
  const n = Number(v);
  const digits = getDynamicPricePrecision(n, "crypto");
  return n.toLocaleString("en-US", { maximumFractionDigits: digits });
}

const SOURCE_NAMES: Record<string, string> = {
  OB_BREAKER: "Order Blocks & Breaker Blocks",
  OB_DETECTOR: "Order Block Detector (Vol)",
  SMC_LUXALGO: "SMC LuxAlgo",
};

function renderToolIcon(id: string) {
  switch (id) {
    case "segment":
      return <TrendingUp className="h-4 w-4" aria-hidden="true" />;
    case "rayLine":
      return <MoveUpRight className="h-4 w-4" aria-hidden="true" />;
    case "horizontalStraightLine":
      return <Minus className="h-4 w-4" aria-hidden="true" />;
    case "horizontalRayLine":
      return <GitCommitHorizontal className="h-4 w-4" aria-hidden="true" />;
    case "userRectBox":
      return <Square className="h-4 w-4" aria-hidden="true" />;
    case "fibonacciLine":
      return <SlidersHorizontal className="h-4 w-4" aria-hidden="true" />;
    case "parallelStraightLine":
      return <Layers className="h-4 w-4" aria-hidden="true" />;
    default:
      return <Type className="h-4 w-4" aria-hidden="true" />;
  }
}

export function VelaChartWorkspace({
  market,
  symbol,
  displayName,
  returnHref,
  returnLabel,
  defaultTimeframe,
  availableGroups,
  activeGroup,
  onSelectGroup,
  htfBoxes,
  contextBoxes,
  ltfBoxes = [],
  ltfBox,
  chochMarkers,
  checklist,
  onCandlesLoaded,
}: {
  market: Market;
  symbol: string;
  displayName?: string;
  returnHref: string;
  returnLabel?: string;
  defaultTimeframe?: string;
  availableGroups: ObRadarTfGroup[];
  activeGroup: ObRadarTfGroup;
  onSelectGroup: (g: ObRadarTfGroup) => void;
  htfBoxes: ObZoneOverlay[];
  contextBoxes: ObZoneOverlay[];
  ltfBoxes?: ObZoneOverlay[];
  ltfBox: ObZoneOverlay | null;
  chochMarkers: ChochMarker[];
  checklist: RadarChecklistState | null;
  onCandlesLoaded?: (candles: KLineData[], tf: string) => void;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<Chart | null>(null);
  const isIdx = market === "idx";
  const cleanIdxTicker = useMemo(
    () => symbol.trim().toUpperCase().replace(/\.JK$/i, ""),
    [symbol]
  );

  const tfs = market === "crypto" ? CRYPTO_TFS : IDX_TFS;
  const [tf, setTf] = useState<string>(
    defaultTimeframe && (tfs as readonly string[]).includes(defaultTimeframe)
      ? defaultTimeframe
      : market === "crypto"
      ? "4h"
      : "1d"
  );
  const [livePrice, setLivePrice] = useState<number | null>(null);
  const [statusMsg, setStatusMsg] = useState<string>("Memuat...");
  const [loadedRows, setLoadedRows] = useState<KLineData[]>([]);
  const [idxAnalysis, setIdxAnalysis] = useState<{
    loading: boolean;
    error: string | null;
    data: Record<string, unknown> | null;
  }>({ loading: false, error: null, data: null });

  // Vela UI controls
  const [indicatorsMenuOpen, setIndicatorsMenuOpen] = useState(false);
  const [settingsModal, setSettingsModal] = useState<
    null | "ema" | "htfOb" | "ltfOb" | "stochRsi"
  >(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerTab, setDrawerTab] = useState<"checklist" | "objects">("checklist");
  const [settings, setSettings] = useState<IndicatorSettingsState>(DEFAULT_SETTINGS);

  // Lazy-load IDX stock analysis (technicals, valuation, broksum) when IDX drawer opens
  useEffect(() => {
    if (!isIdx || !drawerOpen || drawerTab !== "checklist") return;
    if (idxAnalysis.data || idxAnalysis.loading) return;
    let cancelled = false;
    const loadIdxSnapshot = async () => {
      setIdxAnalysis({ loading: true, error: null, data: null });
      try {
        const supabase = getSupabaseBrowserClient();
        const token = supabase
          ? (await supabase.auth.getSession()).data.session?.access_token
          : null;
        const resp = await fetch(
          `/api/idx/fundamentals?ticker=${encodeURIComponent(cleanIdxTicker)}&broksum=1`,
          token ? { headers: { Authorization: `Bearer ${token}` } } : undefined
        );
        const body = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
        if (!cancelled) {
          if (!resp.ok) {
            setIdxAnalysis({
              loading: false,
              error: String(body.message ?? `HTTP ${resp.status}`),
              data: null,
            });
          } else {
            setIdxAnalysis({ loading: false, error: null, data: body });
          }
        }
      } catch (err) {
        if (!cancelled) {
          setIdxAnalysis({
            loading: false,
            error: err instanceof Error ? err.message : "Gagal memuat analisa IDX.",
            data: null,
          });
        }
      }
    };
    void loadIdxSnapshot();
    return () => {
      cancelled = true;
    };
  }, [isIdx, drawerOpen, drawerTab, cleanIdxTicker, idxAnalysis.data, idxAnalysis.loading]);

  // Ephemeral in-memory user drawing layers (session-only, zero DB/storage writes)
  const [activeTool, setActiveTool] = useState<string | null>(null);
  const [drawColor, setDrawColor] = useState<string>(DRAWING_COLOR_PALETTE[0].hex);
  const [drawings, setDrawings] = useState<UserDrawingLayer[]>([]);
  const [selectedDrawingId, setSelectedDrawingId] = useState<string | null>(null);
  const [redoStack, setRedoStack] = useState<UserDrawingLayer[]>([]);
  const drawSeqRef = useRef(0);

  const effectiveLtfBoxes = useMemo<ObZoneOverlay[]>(() => {
    if (ltfBoxes.length > 0) return ltfBoxes;
    return ltfBox ? [ltfBox] : [];
  }, [ltfBoxes, ltfBox]);

  // Sync TF when user switches radar group (2H -> 2h, H4 -> 4h, D1 -> 1d)
  const handleGroupClick = (g: ObRadarTfGroup) => {
    onSelectGroup(g);
    const nextTf = g === "2H" ? "2h" : g === "H4" ? "4h" : "1d";
    setTf(nextTf);
  };

  // 1. Initialize KLineChart instance (Full-bleed dark Vela theme)
  useEffect(() => {
    if (!containerRef.current) return;
    ensureTradeMarkerOverlay();
    const chart = init(containerRef.current, {
      styles: {
        grid: {
          horizontal: { color: "#151c2c" },
          vertical: { color: "#151c2c" },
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

  // Resize chart smoothly when right drawer opens/closes
  useEffect(() => {
    const id = window.requestAnimationFrame(() => chartRef.current?.resize());
    return () => window.cancelAnimationFrame(id);
  }, [drawerOpen]);

  // 2. Load OHLCV data + live crypto WebSocket
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !symbol) return;
    let ws: WebSocket | null = null;
    let cancelled = false;

    const loadData = async () => {
      setStatusMsg("Memuat...");
      try {
        let rows: KLineData[] = [];
        if (market === "crypto") {
          const res = await fetch(
            `https://data-api.binance.vision/api/v3/klines?symbol=${encodeURIComponent(symbol)}&interval=${tf}&limit=300`
          );
          if (!res.ok) throw new Error("Binance Vision klines gagal");
          const raw = (await res.json()) as Array<Array<string | number>>;
          rows = raw.map((c) => ({
            timestamp: Number(c[0]),
            open: Number(c[1]),
            high: Number(c[2]),
            low: Number(c[3]),
            close: Number(c[4]),
            volume: Number(c[5]),
          }));
        } else {
          const idxTicker = symbol.trim().toUpperCase().replace(/\.JK$/i, "");
          const supabase = getSupabaseBrowserClient();
          const token = supabase
            ? (await supabase.auth.getSession()).data.session?.access_token
            : null;
          const res = await fetch(
            `/api/idx/history?ticker=${encodeURIComponent(idxTicker)}&tf=${encodeURIComponent(tf)}`,
            token ? { headers: { Authorization: `Bearer ${token}` } } : undefined
          );
          const payload = (await res.json().catch(() => ({}))) as {
            candles?: KLineData[];
            source_provider?: string;
            timeframe?: string;
            fallback_used?: boolean;
            stale?: boolean;
            warnings?: string[];
            message?: string;
          };
          if (!res.ok && (!payload.candles || payload.candles.length === 0)) {
            throw new Error(payload.message || payload.warnings?.[0] || "Gagal memuat candle saham IDX");
          }
          rows = payload.candles ?? [];
          if (!cancelled) {
            const srcLabel = payload.source_provider?.includes("sidecar")
              ? "IDX Sidecar"
              : "Yahoo Finance";
            const fbNote = payload.fallback_used
              ? ` • Fallback ${(payload.timeframe ?? "1d").toUpperCase()}`
              : "";
            const staleNote = payload.stale ? " • Cache" : "";
            setStatusMsg(
              rows.length > 0
                ? `IDX • ${srcLabel}${fbNote}${staleNote}`
                : payload.warnings?.[0] || `Candle ${idxTicker} (${tf.toUpperCase()}) tidak tersedia`
            );
          }
        }

        if (cancelled) return;
        if (rows.length > 0) {
          const lastClose = rows[rows.length - 1].close;
          const precision = getDynamicPricePrecision(lastClose, market);
          chart.setPriceVolumePrecision(precision, market === "idx" ? 0 : 2);
          chart.applyNewData(rows);
          setLoadedRows(rows);
          setLivePrice(lastClose);
          onCandlesLoaded?.(rows, tf);
        } else {
          chart.applyNewData(rows);
          setLoadedRows(rows);
        }
        if (market === "crypto") {
          setStatusMsg("Live • Binance Vision");
        }

        if (market === "crypto") {
          const streamName = `${symbol.toLowerCase()}@kline_${tf}`;
          ws = new WebSocket(`wss://data-stream.binance.vision/ws/${streamName}`);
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
              setLivePrice(bar.close);
            } catch {
              // ignore malformed tick
            }
          };
        }
      } catch (err) {
        if (!cancelled) {
          const msg = err instanceof Error ? err.message : "Gagal memuat data";
          setStatusMsg(market === "idx" ? msg : "Gagal memuat data");
        }
      }
    };

    void loadData();
    return () => {
      cancelled = true;
      if (ws) ws.close();
    };
  }, [market, symbol, tf, onCandlesLoaded]);

  // 3. Sync Independent Technical Indicators (EMA 21/50/200, VOL, Stoch RSI)
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;

    // EMA
    chart.removeIndicator("candle_pane", "EMA");
    if (settings.emaEnabled) {
      const activeEmas = [settings.ema21, settings.ema50, settings.ema200].filter((e) => e.enabled && e.period > 0);
      if (activeEmas.length > 0) {
        chart.createIndicator(
          {
            name: "EMA",
            calcParams: activeEmas.map((e) => e.period),
            styles: {
              lines: activeEmas.map((e, idx) => ({
                color: e.color,
                size: idx === activeEmas.length - 1 && e.period >= 150 ? 2 : 1.5,
                smooth: false,
                style: LineType.Solid,
                dashedValue: [],
              })),
            },
          },
          true,
          { id: "candle_pane" }
        );
      }
    }

    // VOL
    chart.removeIndicator("pane_VOL", "VOL");
    if (settings.volEnabled) {
      chart.createIndicator("VOL", false, { id: "pane_VOL", height: 70 });
    }

    // Stoch RSI
    chart.removeIndicator("pane_STOCH_RSI", STOCH_RSI_INDICATOR);
    if (settings.stochRsiEnabled) {
      chart.createIndicator(
        {
          name: STOCH_RSI_INDICATOR,
          calcParams: settings.stochParams,
        },
        false,
        { id: "pane_STOCH_RSI", height: 95 }
      );
    }
  }, [
    settings.emaEnabled,
    settings.ema21,
    settings.ema50,
    settings.ema200,
    settings.volEnabled,
    settings.stochRsiEnabled,
    settings.stochParams,
  ]);

  // 4. Sync Active-Hit HTF OB, Context OB, and LTF OB overlays independently
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.removeOverlay({ groupId: "ob_zone_boxes" });
    if (loadedRows.length === 0) return;

    const firstTs = loadedRows[0].timestamp;
    const lastTs = loadedRows[loadedRows.length - 1].timestamp;

    const resolveOriginTs = (startTsMs?: number | null): number => {
      if (!startTsMs || !Number.isFinite(startTsMs) || startTsMs <= 0) return firstTs;
      if (startTsMs <= firstTs) return firstTs;
      if (startTsMs >= lastTs) return lastTs;
      let lo = 0;
      let hi = loadedRows.length - 1;
      while (lo < hi) {
        const mid = (lo + hi + 1) >> 1;
        if (loadedRows[mid].timestamp <= startTsMs) lo = mid;
        else hi = mid - 1;
      }
      return loadedRows[lo].timestamp;
    };

    const drawZone = (
      z: ObZoneOverlay,
      fillColor: string,
      borderColor: string,
      borderStyle: "solid" | "dashed",
      labelAlign: "top" | "bottom",
      borderSize = 1.5
    ) => {
      chart.createOverlay({
        name: OB_ZONE_BOX_OVERLAY,
        groupId: "ob_zone_boxes",
        lock: true,
        points: [
          { timestamp: resolveOriginTs(z.startTsMs), value: z.high },
          { timestamp: lastTs, value: z.low },
        ],
        extendData: {
          label: `${z.label} (${fmtPrice(z.low)} – ${fmtPrice(z.high)})`,
          fillColor,
          borderColor,
          badgeColor: borderColor,
          borderStyle,
          borderSize,
          labelAlign,
        },
      });
    };

    // Context / Non-Hit OBs first (muted semantic green/red background layer, non-merged)
    if (settings.contextObEnabled) {
      for (const z of contextBoxes) {
        const baseColor = z.direction === "BULLISH" ? settings.bullishObColor : settings.bearishObColor;
        drawZone(z, hexToRgba(baseColor, 0.08), hexToRgba(baseColor, 0.65), "dashed", "top", 1.2);
      }
    }

    // Active / First-Hit Locked HTF OB boxes (semantic Bullish=Hijau, Bearish=Merah, non-merged)
    if (settings.htfObEnabled) {
      for (const z of htfBoxes) {
        const baseColor = z.direction === "BULLISH" ? settings.bullishObColor : settings.bearishObColor;
        const alpha = z.isLockedFirstHit ? 0.2 : 0.13;
        const bSize = z.isLockedFirstHit ? 2.2 : 1.4;
        drawZone(z, hexToRgba(baseColor, alpha), baseColor, "solid", "top", bSize);
      }
    }

    // Distinct non-merged LTF OB boxes formed during CHoCH (dashed semantic accent)
    if (settings.ltfObEnabled && effectiveLtfBoxes.length > 0) {
      for (const z of effectiveLtfBoxes) {
        const ltfColor = z.direction === "BULLISH" ? settings.ltfBullishColor : settings.ltfBearishColor;
        drawZone(z, hexToRgba(ltfColor, 0.16), ltfColor, "dashed", "bottom", 1.5);
      }
    }
  }, [
    htfBoxes,
    contextBoxes,
    effectiveLtfBoxes,
    loadedRows,
    settings.htfObEnabled,
    settings.bullishObColor,
    settings.bearishObColor,
    settings.contextObEnabled,
    settings.ltfObEnabled,
    settings.ltfBullishColor,
    settings.ltfBearishColor,
  ]);

  // 5. Sync CHoCH Close-Body Markers (Active + Archived First CHoCH after BOS-in-range)
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.removeOverlay({ groupId: "choch_markers" });
    if (!settings.chochEnabled || !chochMarkers.length || loadedRows.length === 0) return;

    for (const cm of chochMarkers) {
      const idx = findCandleIndex(loadedRows, cm.timeMs + 1);
      if (idx < 0) continue;
      const row = loadedRows[idx];
      const isBull = cm.direction === "BULLISH";
      const markerColor = cm.archived
        ? "#94a3b8"
        : isBull
        ? "#22d3ee"
        : "#fb7185";
      chart.createOverlay({
        name: CHOCH_MARKER_OVERLAY,
        groupId: "choch_markers",
        lock: true,
        points: [{ timestamp: row.timestamp, value: isBull ? row.high : row.low }],
        extendData: {
          text: `${cm.label} ${fmtPrice(cm.price)}`,
          color: markerColor,
          above: isBull,
        },
      });
    }
  }, [chochMarkers, loadedRows, settings.chochEnabled]);

  // 5b. Smooth Chart Scroll & Zoom Animation (Vela / TradingView-style rAF easing)
  // Root-cause fix: klinecharts.zoomAtCoordinate(scale) multiplies barSpace * scale,
  // so `scale` MUST be a strictly positive multiplier centered at 1.0 (Math.exp(dz)),
  // NOT a small delta centered at 0.0 (which collapsed bars or passed negative values).
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    let pendingPanX = 0;
    let pendingZoom = 0;
    let zoomAnchorX = 0;
    let zoomAnchorY = 0;
    let rafId: number | null = null;

    const cancelMomentum = () => {
      pendingPanX = 0;
      pendingZoom = 0;
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId);
        rafId = null;
      }
    };

    const step = () => {
      const chart = chartRef.current;
      if (!chart) {
        cancelMomentum();
        return;
      }

      let active = false;
      if (Math.abs(pendingPanX) > 0.35) {
        const dx = pendingPanX * 0.25;
        pendingPanX -= dx;
        chart.scrollByDistance(dx, 0);
        active = true;
      } else {
        pendingPanX = 0;
      }

      if (Math.abs(pendingZoom) > 0.002) {
        const dz = pendingZoom * 0.28;
        pendingZoom -= dz;
        const scale = Math.exp(Math.max(-0.45, Math.min(0.45, dz)));
        chart.zoomAtCoordinate(scale, { x: zoomAnchorX, y: zoomAnchorY }, 0);
        active = true;
      } else {
        pendingZoom = 0;
      }

      if (active) {
        rafId = window.requestAnimationFrame(step);
      } else {
        rafId = null;
      }
    };

    const onWheel = (e: WheelEvent) => {
      const chart = chartRef.current;
      if (!chart) return;
      // Only intercept wheel events targeting the chart container; never swallow when chart isn't ready
      const target = e.target as HTMLElement | null;
      if (target && !el.contains(target)) return;

      e.preventDefault();
      e.stopPropagation();

      const rect = el.getBoundingClientRect();
      zoomAnchorX = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
      zoomAnchorY = Math.max(0, Math.min(rect.height, e.clientY - rect.top));

      // Normalize wheel delta across pixel (0), line (1), and page (2) modes
      const unitScale = e.deltaMode === 1 ? 24 : e.deltaMode === 2 ? 240 : 1;
      const normX = e.deltaX * unitScale;
      const normY = e.deltaY * unitScale;

      // Trackpad horizontal swipe OR Shift+Wheel -> smooth horizontal pan
      if (Math.abs(normX) > Math.abs(normY) || e.shiftKey) {
        const delta = Math.abs(normX) > Math.abs(normY) ? normX : normY;
        pendingPanX = Math.max(-1200, Math.min(1200, pendingPanX - delta * 0.85));
      } else if (Math.abs(normY) > 0) {
        // Vertical wheel -> smooth zoom in (scroll up, deltaY < 0) / zoom out (scroll down, deltaY > 0)
        const zoomStep = Math.max(-0.22, Math.min(0.22, -normY * 0.0018));
        pendingZoom = Math.max(-0.65, Math.min(0.65, pendingZoom + zoomStep));
      }

      if (rafId === null && (pendingPanX !== 0 || pendingZoom !== 0)) {
        rafId = window.requestAnimationFrame(step);
      }
    };

    el.addEventListener("wheel", onWheel, { passive: false, capture: true });
    el.addEventListener("pointerdown", cancelMomentum, { passive: true });
    el.addEventListener("touchstart", cancelMomentum, { passive: true });
    return () => {
      el.removeEventListener("wheel", onWheel, { capture: true });
      el.removeEventListener("pointerdown", cancelMomentum);
      el.removeEventListener("touchstart", cancelMomentum);
      cancelMomentum();
    };
  }, []);

  // 6. Ephemeral Per-Layer User Drawing Actions (In-Memory Only, 7-Color Palette)
  const startDrawing = (tool: DrawToolDef, colorOverride?: string) => {
    const chart = chartRef.current;
    if (!chart) return;
    drawSeqRef.current += 1;
    const id = `usr_draw_${drawSeqRef.current}`;
    const chosenColor = colorOverride ?? drawColor;
    setActiveTool(tool.id);
    setRedoStack([]);

    chart.createOverlay({
      id,
      name: tool.id,
      groupId: "user_draw",
      extendData: {
        color: chosenColor,
        fillColor: hexToRgba(chosenColor, 0.14),
      },
      styles: {
        line: { color: chosenColor, size: 1.6 },
        polygon: { color: hexToRgba(chosenColor, 0.14), borderColor: chosenColor, borderSize: 1.5 },
        rect: { color: hexToRgba(chosenColor, 0.14), borderColor: chosenColor, borderSize: 1.5 },
        text: { color: chosenColor },
        point: { color: chosenColor, borderColor: chosenColor, activeColor: chosenColor, activeBorderColor: chosenColor },
      },
      onDrawEnd: () => {
        setActiveTool(null);
        return false;
      },
      onSelected: () => {
        setSelectedDrawingId(id);
        return false;
      },
    });

    const newLayer: UserDrawingLayer = {
      id,
      tool: tool.id,
      label: `${tool.label} #${drawSeqRef.current}`,
      color: chosenColor,
      visible: true,
      createdAt: Date.now(),
    };
    setDrawings((prev) => [newLayer, ...prev]);
    setSelectedDrawingId(id);
  };

  const toggleDrawingVisibility = (id: string) => {
    const chart = chartRef.current;
    if (!chart) return;
    setDrawings((prev) =>
      prev.map((d) => {
        if (d.id !== id) return d;
        const nextVis = !d.visible;
        chart.overrideOverlay({ id, visible: nextVis });
        return { ...d, visible: nextVis };
      })
    );
  };

  const deleteSingleDrawing = (id: string) => {
    const chart = chartRef.current;
    chart?.removeOverlay({ id });
    setDrawings((prev) => {
      const target = prev.find((d) => d.id === id);
      if (target) setRedoStack((r) => [target, ...r]);
      return prev.filter((d) => d.id !== id);
    });
    if (selectedDrawingId === id) setSelectedDrawingId(null);
  };

  const undoLastDrawing = () => {
    if (drawings.length === 0) return;
    deleteSingleDrawing(drawings[0].id);
  };

  const redoLastDrawing = () => {
    if (redoStack.length === 0) return;
    const [item, ...rest] = redoStack;
    setRedoStack(rest);
    const toolDef = LEFT_DRAW_TOOLS.find((t) => t.id === item.tool);
    if (toolDef) startDrawing(toolDef);
  };

  const clearAllDrawings = () => {
    chartRef.current?.removeOverlay({ groupId: "user_draw" });
    setDrawings([]);
    setRedoStack([]);
    setSelectedDrawingId(null);
    setActiveTool(null);
  };

  const activeIndicatorCount = useMemo(() => {
    let n = 0;
    if (settings.emaEnabled) n += 1;
    if (!isIdx && settings.htfObEnabled) n += 1;
    if (!isIdx && settings.contextObEnabled) n += 1;
    if (!isIdx && settings.ltfObEnabled) n += 1;
    if (!isIdx && settings.chochEnabled) n += 1;
    if (settings.stochRsiEnabled) n += 1;
    if (isIdx && settings.volEnabled) n += 1;
    return n;
  }, [settings, isIdx]);

  return (
    <div className="flex h-[calc(100dvh-56px)] w-full flex-col overflow-hidden bg-[#0b0f17] text-slate-200">
      {/* 1. Vela-Style Clean Single-Row Top Toolbar */}
      <div className="relative z-20 flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/90 bg-[#0e1420] px-2.5 py-1.5 text-xs">
        {/* Left: Back (filter persisted) + Symbol + Price + Timeframes */}
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <Link
            href={returnHref}
            className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-slate-200 transition hover:border-slate-700 hover:bg-slate-800"
          >
            <ArrowLeft className={`h-3.5 w-3.5 ${isIdx ? "text-sky-400" : "text-emerald-400"}`} aria-hidden="true" />
            <span>{isIdx ? returnLabel ?? "Saham IDX" : "OB Radar"}</span>
          </Link>

          <div className="flex items-center gap-1.5 border-r border-slate-800 pr-2">
            {isIdx ? (
              <Building2 className="h-4 w-4 shrink-0 text-sky-400" aria-hidden="true" />
            ) : (
              <Radar className="h-4 w-4 shrink-0 text-emerald-400" aria-hidden="true" />
            )}
            <span className="font-mono text-sm font-bold text-slate-100">{displayName ?? symbol}</span>
            {livePrice !== null && (
              <span className="font-mono text-xs font-semibold tabular-nums text-sky-300">
                {isIdx ? `Rp ${Math.round(livePrice).toLocaleString("id-ID")}` : fmtPrice(livePrice)}
              </span>
            )}
            {!isIdx && checklist && (
              <span className="hidden rounded border border-blue-500/40 bg-blue-500/15 px-1.5 py-0.5 font-mono text-[10px] font-bold text-blue-200 sm:inline-block">
                OB {checklist.obScore}/3
              </span>
            )}
          </div>

          {isIdx && (
            <div className="flex items-center gap-1">
              <Link
                href={`/idx/broksum?mode=ticker&ticker=${encodeURIComponent(cleanIdxTicker)}`}
                className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg border border-sky-500/35 bg-sky-500/15 px-2.5 py-1 text-[11px] font-semibold text-sky-200 transition hover:bg-sky-500/25"
              >
                Broksum
              </Link>
              <Link
                href={`/idx/compare?tickers=${encodeURIComponent(
                  cleanIdxTicker === "BBCA" ? "BBCA,BBRI,BMRI,DSSA" : `${cleanIdxTicker},BBCA,BBRI,BMRI`
                )}`}
                className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-slate-200 transition hover:border-sky-500/40 hover:text-sky-200"
              >
                <GitCompareArrows className="h-3 w-3 text-sky-400" aria-hidden="true" />
                Compare
              </Link>
            </div>
          )}

          {/* Timeframe Switcher */}
          <div className="no-scrollbar flex items-center gap-0.5 overflow-x-auto" role="group" aria-label="Timeframe">
            {tfs.map((item) => (
              <button
                key={item}
                type="button"
                onClick={() => setTf(item)}
                className={`shrink-0 rounded px-2 py-1 font-mono text-[11px] font-medium transition ${
                  tf === item
                    ? isIdx
                      ? "bg-sky-500/20 text-sky-300"
                      : "bg-emerald-500/20 text-emerald-300"
                    : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                }`}
              >
                {item.toUpperCase()}
              </button>
            ))}
          </div>

          {/* Radar Group Quick Context (Crypto 2H / H4 / D1 only) */}
          {!isIdx && availableGroups.length > 0 && (
            <div className="hidden items-center gap-0.5 border-l border-slate-800 pl-2 md:flex">
              {availableGroups.map((g) => (
                <button
                  key={g}
                  type="button"
                  onClick={() => handleGroupClick(g)}
                  className={`rounded px-2 py-1 font-mono text-[10px] font-semibold transition ${
                    activeGroup === g
                      ? "bg-blue-500/20 text-blue-200 ring-1 ring-blue-500/40"
                      : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                  }`}
                >
                  {g}
                </button>
              ))}
            </div>
          )}
        </div>

        {/* Right: Indicators Menu + Collapsible Drawer Toggles */}
        <div className="flex shrink-0 items-center gap-1.5">
          <div className="relative">
            <button
              type="button"
              onClick={() => setIndicatorsMenuOpen((v) => !v)}
              className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                indicatorsMenuOpen
                  ? "border-sky-500/50 bg-sky-500/15 text-sky-200"
                  : "border-slate-800 bg-slate-900 text-slate-200 hover:bg-slate-800"
              }`}
            >
              <SlidersHorizontal className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              <span>Indicators</span>
              <span className="rounded bg-slate-800 px-1 font-mono text-[10px] tabular-nums text-slate-300">
                {activeIndicatorCount}
              </span>
            </button>

            {indicatorsMenuOpen && (
              <div className="absolute right-0 mt-1.5 w-80 rounded-xl border border-slate-700 bg-[#101726] p-3 shadow-2xl">
                <div className="mb-2 flex items-center justify-between border-b border-slate-800 pb-2">
                  <span className="text-xs font-semibold text-slate-100">
                    {isIdx ? "Indikator Saham IDX" : "Indikator & Overlay (Independen)"}
                  </span>
                  <button
                    type="button"
                    onClick={() => setIndicatorsMenuOpen(false)}
                    className="rounded p-0.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                    aria-label="Tutup Menu Indikator"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>

                <div className="space-y-1.5 text-[11px]">
                  {/* EMA 21/50/200 */}
                  <div className="flex items-center justify-between rounded-lg bg-slate-900/70 px-2.5 py-1.5">
                    <label className="flex cursor-pointer items-center gap-2">
                      <input
                        type="checkbox"
                        checked={settings.emaEnabled}
                        onChange={(e) => setSettings((s) => ({ ...s, emaEnabled: e.target.checked }))}
                        className="accent-amber-400"
                      />
                      <span className="font-medium text-slate-200">
                        EMA ({settings.ema21.period}/{settings.ema50.period}/{settings.ema200.period})
                      </span>
                    </label>
                    <button
                      type="button"
                      onClick={() => setSettingsModal("ema")}
                      className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                      title="Pengaturan EMA"
                    >
                      <Settings2 className="h-3.5 w-3.5" />
                    </button>
                  </div>

                  {/* Crypto-only Order Block & CHoCH Overlays */}
                  {!isIdx && (
                    <>
                      {/* HTF OB (Non-Merged, First-Hit Lock) */}
                      <div className="flex items-center justify-between rounded-lg bg-slate-900/70 px-2.5 py-1.5">
                        <label className="flex cursor-pointer items-center gap-2">
                          <input
                            type="checkbox"
                            checked={settings.htfObEnabled}
                            onChange={(e) => setSettings((s) => ({ ...s, htfObEnabled: e.target.checked }))}
                            className="accent-emerald-500"
                          />
                          <span className="font-medium text-slate-200">
                            HTF OB{" "}
                            <span className="text-[10px] text-emerald-400">Hijau</span>
                            {" / "}
                            <span className="text-[10px] text-rose-400">Merah</span>
                          </span>
                        </label>
                        <button
                          type="button"
                          onClick={() => setSettingsModal("htfOb")}
                          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                          title="Warna HTF OB (Bullish Hijau / Bearish Merah)"
                        >
                          <Settings2 className="h-3.5 w-3.5" />
                        </button>
                      </div>

                      {/* Context / Non-Hit OB Zones */}
                      <div className="flex items-center justify-between rounded-lg bg-slate-900/70 px-2.5 py-1.5">
                        <label className="flex cursor-pointer items-center gap-2">
                          <input
                            type="checkbox"
                            checked={settings.contextObEnabled}
                            onChange={(e) => setSettings((s) => ({ ...s, contextObEnabled: e.target.checked }))}
                            className="accent-slate-400"
                          />
                          <span className="font-medium text-slate-300">
                            Context / Non-Hit OB ({contextBoxes.length})
                          </span>
                        </label>
                      </div>

                      {/* LTF Order Blocks (Blue Bullish / Orange Bearish) */}
                      <div className="flex items-center justify-between rounded-lg bg-slate-900/70 px-2.5 py-1.5">
                        <label className="flex cursor-pointer items-center gap-2">
                          <input
                            type="checkbox"
                            checked={settings.ltfObEnabled}
                            onChange={(e) => setSettings((s) => ({ ...s, ltfObEnabled: e.target.checked }))}
                            className="accent-blue-500"
                          />
                          <span className="font-medium text-slate-200">
                            LTF OB ({checklist ? checklist.ltf.toUpperCase() : "M15/H1"}){" "}
                            <span className="text-[10px] text-blue-400">Biru</span>
                            {" / "}
                            <span className="text-[10px] text-orange-400">Oranye</span>
                          </span>
                        </label>
                        <button
                          type="button"
                          onClick={() => setSettingsModal("ltfOb")}
                          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                          title="Warna LTF OB (Bullish Biru / Bearish Oranye)"
                        >
                          <Settings2 className="h-3.5 w-3.5" />
                        </button>
                      </div>

                      {/* CHoCH Markers */}
                      <div className="flex items-center justify-between rounded-lg bg-slate-900/70 px-2.5 py-1.5">
                        <label className="flex cursor-pointer items-center gap-2">
                          <input
                            type="checkbox"
                            checked={settings.chochEnabled}
                            onChange={(e) => setSettings((s) => ({ ...s, chochEnabled: e.target.checked }))}
                            className="accent-cyan-400"
                          />
                          <span className="font-medium text-slate-200">CHoCH Markers (Close Body)</span>
                        </label>
                      </div>
                    </>
                  )}

                  {/* Stoch RSI Bottom Pane */}
                  <div className="flex items-center justify-between rounded-lg bg-slate-900/70 px-2.5 py-1.5">
                    <label className="flex cursor-pointer items-center gap-2">
                      <input
                        type="checkbox"
                        checked={settings.stochRsiEnabled}
                        onChange={(e) => setSettings((s) => ({ ...s, stochRsiEnabled: e.target.checked }))}
                        className="accent-blue-500"
                      />
                      <span className="font-medium text-slate-200">
                        Stoch RSI ({settings.stochParams.join(",")})
                      </span>
                    </label>
                    <button
                      type="button"
                      onClick={() => setSettingsModal("stochRsi")}
                      className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                      title="Pengaturan Stoch RSI"
                    >
                      <Settings2 className="h-3.5 w-3.5" />
                    </button>
                  </div>

                  {/* Volume Pane */}
                  <div className="flex items-center justify-between rounded-lg bg-slate-900/70 px-2.5 py-1.5">
                    <label className="flex cursor-pointer items-center gap-2">
                      <input
                        type="checkbox"
                        checked={settings.volEnabled}
                        onChange={(e) => setSettings((s) => ({ ...s, volEnabled: e.target.checked }))}
                        className="accent-emerald-400"
                      />
                      <span className="font-medium text-slate-300">Volume Pane</span>
                    </label>
                  </div>
                </div>
              </div>
            )}
          </div>

          <button
            type="button"
            onClick={() => {
              setDrawerTab("checklist");
              setDrawerOpen((v) => (drawerTab === "checklist" ? !v : true));
            }}
            className={`inline-flex items-center gap-1 whitespace-nowrap rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
              drawerOpen && drawerTab === "checklist"
                ? isIdx
                  ? "border-sky-500/50 bg-sky-500/15 text-sky-200"
                  : "border-emerald-500/50 bg-emerald-500/15 text-emerald-200"
                : "border-slate-800 bg-slate-900 text-slate-300 hover:bg-slate-800"
            }`}
          >
            <ListChecks className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden sm:inline">{isIdx ? "Analisa IDX" : "Checklist"}</span>
          </button>

          <button
            type="button"
            onClick={() => {
              setDrawerTab("objects");
              setDrawerOpen((v) => (drawerTab === "objects" ? !v : true));
            }}
            className={`inline-flex items-center gap-1 whitespace-nowrap rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
              drawerOpen && drawerTab === "objects"
                ? "border-violet-500/50 bg-violet-500/15 text-violet-200"
                : "border-slate-800 bg-slate-900 text-slate-300 hover:bg-slate-800"
            }`}
          >
            <Layers className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden sm:inline">Object Tree</span>
            {drawings.length > 0 && (
              <span className="rounded bg-slate-800 px-1 font-mono text-[10px] tabular-nums text-violet-300">
                {drawings.length}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => setDrawerOpen((v) => !v)}
            aria-label={drawerOpen ? "Tutup Panel Kanan" : "Buka Panel Kanan"}
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-800 bg-slate-900 text-slate-300 hover:bg-slate-800"
          >
            {drawerOpen ? <PanelRightClose className="h-4 w-4" /> : <PanelRightOpen className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {/* 2. Main Vela Body: Left Drawing Rail + Full-Bleed Canvas + Collapsible Right Drawer */}
      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        {/* Left Vertical Drawing Rail */}
        <aside
          aria-label="Alat Gambar Chart"
          className="flex w-11 shrink-0 flex-col items-center gap-1 border-r border-slate-800/90 bg-[#0d1320] py-2"
        >
          <button
            type="button"
            onClick={() => setActiveTool(null)}
            title="Cursor / Select"
            aria-label="Cursor"
            className={`flex h-8 w-8 items-center justify-center rounded-lg transition ${
              activeTool === null
                ? "bg-slate-800 text-emerald-300"
                : "text-slate-400 hover:bg-slate-800/70 hover:text-slate-100"
            }`}
          >
            <MousePointer2 className="h-4 w-4" />
          </button>

          <div className="my-0.5 h-px w-6 bg-slate-800" />

          {LEFT_DRAW_TOOLS.map((tool) => (
            <button
              key={tool.id}
              type="button"
              onClick={() => startDrawing(tool)}
              title={tool.label}
              aria-label={tool.label}
              className={`flex h-8 w-8 items-center justify-center rounded-lg transition ${
                activeTool === tool.id
                  ? "bg-sky-500/20 text-sky-300 ring-1 ring-sky-500/50"
                  : "text-slate-400 hover:bg-slate-800/70 hover:text-slate-100"
              }`}
            >
              {renderToolIcon(tool.id)}
            </button>
          ))}

          <div className="my-0.5 h-px w-6 bg-slate-800" />

          {/* 7-Color Ephemeral Drawing Palette */}
          <div
            className="flex flex-col items-center gap-1 py-0.5"
            role="radiogroup"
            aria-label="Warna Gambar (7 Pilihan)"
          >
            {DRAWING_COLOR_PALETTE.map((swatch) => {
              const active = drawColor === swatch.hex;
              return (
                <button
                  key={swatch.hex}
                  type="button"
                  onClick={() => setDrawColor(swatch.hex)}
                  title={`Warna Gambar: ${swatch.name}`}
                  aria-label={`Warna ${swatch.name}`}
                  aria-checked={active}
                  role="radio"
                  className={`h-4 w-4 rounded-full border transition ${
                    active
                      ? "scale-110 border-white ring-2 ring-white/40"
                      : "border-slate-700 opacity-80 hover:scale-105 hover:opacity-100"
                  }`}
                  style={{ backgroundColor: swatch.hex }}
                />
              );
            })}
          </div>

          <div className="my-0.5 h-px w-6 bg-slate-800" />

          <button
            type="button"
            onClick={undoLastDrawing}
            disabled={drawings.length === 0}
            title="Undo Gambar Terakhir"
            aria-label="Undo"
            className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-800/70 hover:text-slate-100 disabled:opacity-30"
          >
            <Undo2 className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={redoLastDrawing}
            disabled={redoStack.length === 0}
            title="Redo"
            aria-label="Redo"
            className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-800/70 hover:text-slate-100 disabled:opacity-30"
          >
            <Redo2 className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={clearAllDrawings}
            disabled={drawings.length === 0}
            title="Hapus Semua Gambar Sesi Ini"
            aria-label="Clear Drawings"
            className="flex h-8 w-8 items-center justify-center rounded-lg text-rose-400 transition hover:bg-rose-500/15 disabled:opacity-30"
          >
            <Trash2 className="h-4 w-4" />
          </button>
        </aside>

        {/* Full-Bleed Chart Canvas (80-95%+ width) */}
        <div className="relative flex min-w-0 flex-1 flex-col bg-[#0b0f17]">
          {/* Subtle Floating Overlay Legend (Non-Call) */}
          <div className="pointer-events-none absolute left-3 top-2 z-10 flex flex-wrap items-center gap-2 text-[10px]">
            {settings.emaEnabled && (
              <span className="inline-flex items-center gap-2 rounded bg-[#0b0f17]/80 px-2 py-0.5 font-mono backdrop-blur-xs">
                {settings.ema21.enabled && (
                  <span style={{ color: settings.ema21.color }}>EMA{settings.ema21.period}</span>
                )}
                {settings.ema50.enabled && (
                  <span style={{ color: settings.ema50.color }}>EMA{settings.ema50.period}</span>
                )}
                {settings.ema200.enabled && (
                  <span style={{ color: settings.ema200.color }}>EMA{settings.ema200.period}</span>
                )}
              </span>
            )}
            {!isIdx && settings.htfObEnabled && (
              <span className="inline-flex items-center gap-2 rounded bg-[#0b0f17]/80 px-2 py-0.5 font-mono text-slate-300 backdrop-blur-xs">
                <span className="inline-flex items-center gap-1">
                  <span
                    className="h-2 w-2.5 rounded-xs border"
                    style={{
                      backgroundColor: hexToRgba(settings.bullishObColor, 0.35),
                      borderColor: settings.bullishObColor,
                    }}
                  />
                  HTF Bull
                </span>
                <span className="inline-flex items-center gap-1">
                  <span
                    className="h-2 w-2.5 rounded-xs border"
                    style={{
                      backgroundColor: hexToRgba(settings.bearishObColor, 0.35),
                      borderColor: settings.bearishObColor,
                    }}
                  />
                  HTF Bear
                </span>
              </span>
            )}
            {!isIdx && settings.ltfObEnabled && (
              <span className="inline-flex items-center gap-2 rounded bg-[#0b0f17]/80 px-2 py-0.5 font-mono text-slate-300 backdrop-blur-xs">
                <span className="inline-flex items-center gap-1">
                  <span
                    className="h-2 w-2.5 rounded-xs border border-dashed"
                    style={{
                      backgroundColor: hexToRgba(settings.ltfBullishColor, 0.3),
                      borderColor: settings.ltfBullishColor,
                    }}
                  />
                  LTF Bull
                </span>
                <span className="inline-flex items-center gap-1">
                  <span
                    className="h-2 w-2.5 rounded-xs border border-dashed"
                    style={{
                      backgroundColor: hexToRgba(settings.ltfBearishColor, 0.3),
                      borderColor: settings.ltfBearishColor,
                    }}
                  />
                  LTF Bear
                </span>
              </span>
            )}
            <span className="rounded bg-[#0b0f17]/80 px-2 py-0.5 font-mono text-slate-400 backdrop-blur-xs">
              {statusMsg}{isIdx ? "" : " • Non-Call"}
            </span>
          </div>

          <div ref={containerRef} className="h-full w-full min-w-0" />
        </div>

        {/* Collapsible Right Drawer: Checklist / Analisa IDX & Object Tree */}
        {drawerOpen && (
          <aside className="flex w-72 shrink-0 flex-col border-l border-slate-800/90 bg-[#0e1420] text-xs sm:w-80">
            <div className="flex items-center justify-between border-b border-slate-800 px-3 py-2">
              <div className="inline-flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => setDrawerTab("checklist")}
                  className={`rounded-md px-2.5 py-1 font-medium transition ${
                    drawerTab === "checklist"
                      ? "bg-slate-800 text-slate-100"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {isIdx ? "Analisa IDX" : "Checklist"}
                </button>
                <button
                  type="button"
                  onClick={() => setDrawerTab("objects")}
                  className={`rounded-md px-2.5 py-1 font-medium transition ${
                    drawerTab === "objects"
                      ? "bg-slate-800 text-slate-100"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Object Tree ({drawings.length})
                </button>
              </div>
              <button
                type="button"
                onClick={() => setDrawerOpen(false)}
                className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                aria-label="Tutup Drawer"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>

            <div className="flex-1 space-y-3 overflow-y-auto p-3">
              {drawerTab === "checklist" ? (
                isIdx ? (
                  <div className="space-y-3 text-[11px]">
                    {idxAnalysis.loading ? (
                      <div className="rounded-lg bg-slate-900/70 p-3 text-slate-400">
                        Memuat analisa fundamental, teknikal &amp; broksum {cleanIdxTicker}...
                      </div>
                    ) : idxAnalysis.error ? (
                      <div className="rounded-lg border border-amber-500/35 bg-amber-500/10 p-3 text-amber-200">
                        <div className="font-semibold">Snapshot IDX belum termuat</div>
                        <div className="mt-1 text-[10px] opacity-90">{idxAnalysis.error}</div>
                      </div>
                    ) : idxAnalysis.data ? (() => {
                      const d = idxAnalysis.data;
                      const tech = (d.technical as Record<string, unknown> | null) ?? null;
                      const fund = (d.fundamentals as Record<string, unknown> | null) ?? null;
                      const acc = (d.accumulation_score as Record<string, unknown> | null) ?? null;
                      const brok = (d.broksum as Record<string, unknown> | null) ?? null;
                      return (
                        <>
                          <div className="grid grid-cols-2 gap-2 font-mono tabular-nums">
                            <div className="rounded-lg bg-slate-900/70 p-2">
                              <div className="text-[10px] text-slate-500">Tren Teknikal</div>
                              <div className="font-bold text-slate-100">{String(tech?.trend ?? "—")}</div>
                              <div className="text-[10px] text-slate-400">
                                RSI {typeof tech?.rsi_14 === "number" ? tech.rsi_14.toFixed(1) : "—"}
                              </div>
                            </div>
                            <div className="rounded-lg bg-slate-900/70 p-2">
                              <div className="text-[10px] text-slate-500">Risiko Drawdown</div>
                              <div className="font-bold text-amber-300">{String(tech?.drawdown_risk ?? "—")}</div>
                              <div className="text-[10px] text-slate-400">
                                {typeof tech?.drawdown_52w_pct === "number"
                                  ? `${tech.drawdown_52w_pct.toFixed(1)}% dr 52W High`
                                  : "—"}
                              </div>
                            </div>
                            <div className="rounded-lg bg-slate-900/70 p-2">
                              <div className="text-[10px] text-slate-500">Valuasi (PER / PBV)</div>
                              <div className="font-semibold text-slate-100">
                                {typeof fund?.pe_trailing === "number" ? `${fund.pe_trailing.toFixed(1)}x` : "—"} /{" "}
                                {typeof fund?.price_to_book === "number" ? `${fund.price_to_book.toFixed(2)}x` : "—"}
                              </div>
                              <div className="text-[10px] text-sky-300">
                                Div {typeof fund?.dividend_yield_pct === "number" ? `${fund.dividend_yield_pct.toFixed(2)}%` : "—"}
                              </div>
                            </div>
                            <div className="rounded-lg bg-slate-900/70 p-2">
                              <div className="text-[10px] text-slate-500">Aliran Broker (1W)</div>
                              <div className="font-semibold text-emerald-300">
                                {String(acc?.signal ?? "netral").replace(/_/g, " ")}
                              </div>
                              <div className="text-[10px] text-slate-400">
                                Skor {typeof acc?.score === "number" ? `${acc.score}/100` : "—"}
                              </div>
                            </div>
                          </div>

                          {typeof tech?.summary_id === "string" && (
                            <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-2.5 leading-relaxed text-slate-300">
                              <div className="mb-1 text-[10px] font-semibold uppercase text-sky-300">
                                Ringkasan Analisa Saham
                              </div>
                              {tech.summary_id}
                            </div>
                          )}

                          {typeof brok?.foreign_net_value === "number" && (
                            <div className="rounded-lg bg-slate-900/60 px-2.5 py-2 font-mono text-[11px]">
                              <span className="text-slate-400">Asing Net (1W): </span>
                              <span className={brok.foreign_net_value >= 0 ? "text-emerald-300" : "text-rose-300"}>
                                {brok.foreign_net_value >= 0 ? "+" : "-"}Rp{" "}
                                {(Math.abs(brok.foreign_net_value) / 1e9).toFixed(2)} M
                              </span>
                            </div>
                          )}

                          <div className="flex flex-wrap gap-1.5 pt-1">
                            <Link
                              href={`/idx/broksum?mode=ticker&ticker=${encodeURIComponent(cleanIdxTicker)}`}
                              className="inline-flex flex-1 items-center justify-center gap-1 rounded-lg border border-sky-500/35 bg-sky-500/15 px-2.5 py-1.5 font-semibold text-sky-200 hover:bg-sky-500/25"
                            >
                              Buka Broksum
                            </Link>
                            <Link
                              href={`/idx/compare?tickers=${encodeURIComponent(
                                cleanIdxTicker === "BBCA" ? "BBCA,BBRI,BMRI,DSSA" : `${cleanIdxTicker},BBCA,BBRI,BMRI`
                              )}`}
                              className="inline-flex flex-1 items-center justify-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-medium text-slate-200 hover:border-sky-500/40"
                            >
                              Compare Saham
                            </Link>
                          </div>

                          <p className="text-[10px] leading-relaxed text-slate-500">
                            Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan &amp; risiko sepenuhnya milik pengguna.
                          </p>
                        </>
                      );
                    })() : (
                      <p className="text-slate-400">
                        Klik panel ini untuk memuat ringkasan analisa saham {cleanIdxTicker}.
                      </p>
                    )}
                  </div>
                ) : !checklist ? (
                  <p className="text-[11px] text-slate-400">
                    Belum ada snapshot OB Radar tersimpan untuk {symbol}.
                  </p>
                ) : (
                  <>
                    <div className="grid grid-cols-2 gap-2 font-mono text-[11px] tabular-nums">
                      <div className="rounded-lg bg-slate-900/70 p-2">
                        <div className="text-[10px] text-slate-500">Group / TF</div>
                        <div className="font-semibold text-slate-100">{checklist.tfGroup}</div>
                        <div className="text-[10px] text-slate-400">{checklist.tfPair}</div>
                      </div>
                      <div className="rounded-lg bg-slate-900/70 p-2">
                        <div className="text-[10px] text-slate-500">Active-Hit OB</div>
                        <div className="font-bold text-blue-300">{checklist.obScore}/3</div>
                        <div className="text-[10px] text-slate-400">{htfBoxes.length} hit box</div>
                      </div>
                      <div className="rounded-lg bg-slate-900/70 p-2">
                        <div className="text-[10px] text-slate-500">State</div>
                        <div className="font-semibold text-slate-100">{checklist.reactionState}</div>
                        {checklist.chochBadge && (
                          <div
                            className={`text-[10px] font-bold ${
                              checklist.chochBadge === "2/2" ? "text-emerald-300" : "text-cyan-300"
                            }`}
                          >
                            CHoCH {checklist.chochBadge}
                            {checklist.chochSources.length > 0
                              ? ` (${checklist.chochSources
                                  .map((s) => (s === "HTF_SMC" ? "HTF" : s === "LTF_ATR" ? "LTF" : s))
                                  .join("+")})`
                              : ""}
                          </div>
                        )}
                        {checklist.isBreaker && (
                          <div className="text-[10px] font-semibold text-orange-300">BREAKER</div>
                        )}
                      </div>
                      <div className="rounded-lg bg-slate-900/70 p-2">
                        <div className="text-[10px] text-slate-500">Trend</div>
                        <div className="font-semibold text-slate-100">{checklist.trendLabel}</div>
                        <div className="text-[10px] text-slate-400">{checklist.emaAlignment ?? "—"}</div>
                      </div>
                      <div className="rounded-lg bg-slate-900/70 p-2">
                        <div className="text-[10px] text-slate-500">Stoch RSI</div>
                        <div className="text-slate-100">
                          K {checklist.stochRsiK?.toFixed(1) ?? "—"} / D {checklist.stochRsiD?.toFixed(1) ?? "—"}
                        </div>
                        <div className="text-[10px] text-sky-300">{checklist.stochRsiLabel}</div>
                      </div>
                      <div className="rounded-lg bg-slate-900/70 p-2">
                        <div className="text-[10px] text-slate-500">ADX (+DI / -DI)</div>
                        <div className="text-slate-100">{checklist.adx?.toFixed(1) ?? "—"}</div>
                        <div className="text-[10px] text-slate-400">
                          +{checklist.plusDi?.toFixed(0) ?? "—"} / -{checklist.minusDi?.toFixed(0) ?? "—"}
                        </div>
                      </div>
                    </div>

                    <div className="space-y-1.5 rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-[11px] tabular-nums">
                      <div className="font-semibold text-slate-200">Active-Hit OB Zones</div>
                      {htfBoxes.map((b, i) => (
                        <div key={i} className="flex items-center justify-between gap-2 font-mono">
                          <span className="text-blue-300">HTF {b.score ?? 1}/3</span>
                          <span className="text-slate-200">
                            {fmtPrice(b.low)} – {fmtPrice(b.high)}
                          </span>
                        </div>
                      ))}
                      {ltfBox && (
                        <div className="flex items-center justify-between gap-2 font-mono">
                          <span className="text-amber-300">LTF ({checklist.ltf.toUpperCase()})</span>
                          <span className="text-slate-200">
                            {fmtPrice(ltfBox.low)} – {fmtPrice(ltfBox.high)}
                          </span>
                        </div>
                      )}
                      {contextBoxes.length > 0 && (
                        <div className="pt-1 text-[10px] text-slate-400">
                          + {contextBoxes.length} Context/Non-Hit OB terpisah (toggle di Indicators)
                        </div>
                      )}
                    </div>

                    <div className="space-y-1">
                      <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                        Active-Hit Sources
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {checklist.sourcesHit.map((s) => (
                          <span
                            key={s}
                            className="rounded border border-blue-500/35 bg-blue-500/10 px-1.5 py-0.5 text-[10px] text-blue-200"
                          >
                            ✓ {SOURCE_NAMES[s] ?? s}
                          </span>
                        ))}
                      </div>
                    </div>

                    {checklist.ichimokuContext && (
                      <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-2.5 text-[11px] text-slate-300">
                        <span className="font-semibold text-sky-300">Ichimoku:</span> {checklist.ichimokuContext}
                      </div>
                    )}
                    <p className="rounded-lg border border-slate-800 bg-slate-900/40 p-2.5 text-[11px] leading-relaxed text-slate-400">
                      {checklist.contextHint}
                    </p>
                  </>
                )
              ) : (
                /* Vela Object Tree: Indicators + Ephemeral Per-Layer User Drawings */
                <div className="space-y-4">
                  <div className="space-y-1">
                    <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                      Main Chart Layers
                    </div>
                    {[
                      {
                        label: `EMA (${settings.ema21.period}/${settings.ema50.period}/${settings.ema200.period})`,
                        on: settings.emaEnabled,
                        toggle: () => setSettings((s) => ({ ...s, emaEnabled: !s.emaEnabled })),
                        gear: () => setSettingsModal("ema"),
                      },
                      {
                        label: `HTF Order Blocks (${htfBoxes.length})`,
                        on: settings.htfObEnabled,
                        toggle: () => setSettings((s) => ({ ...s, htfObEnabled: !s.htfObEnabled })),
                        gear: () => setSettingsModal("htfOb"),
                      },
                      {
                        label: `Context / Non-Hit OB (${contextBoxes.length})`,
                        on: settings.contextObEnabled,
                        toggle: () => setSettings((s) => ({ ...s, contextObEnabled: !s.contextObEnabled })),
                        gear: null,
                      },
                      {
                        label: `LTF Order Blocks (${effectiveLtfBoxes.length})`,
                        on: settings.ltfObEnabled,
                        toggle: () => setSettings((s) => ({ ...s, ltfObEnabled: !s.ltfObEnabled })),
                        gear: () => setSettingsModal("ltfOb"),
                      },
                      {
                        label: `CHoCH Markers (${chochMarkers.length})`,
                        on: settings.chochEnabled,
                        toggle: () => setSettings((s) => ({ ...s, chochEnabled: !s.chochEnabled })),
                        gear: null,
                      },
                      {
                        label: `Stoch RSI (${settings.stochParams.join(",")})`,
                        on: settings.stochRsiEnabled,
                        toggle: () => setSettings((s) => ({ ...s, stochRsiEnabled: !s.stochRsiEnabled })),
                        gear: () => setSettingsModal("stochRsi"),
                      },
                    ].map((layer) => (
                      <div
                        key={layer.label}
                        className="flex items-center justify-between rounded-lg bg-slate-900/60 px-2.5 py-1.5 text-[11px]"
                      >
                        <span className={layer.on ? "text-slate-200" : "text-slate-500 line-through"}>
                          {layer.label}
                        </span>
                        <div className="flex items-center gap-1">
                          {layer.gear && (
                            <button
                              type="button"
                              onClick={layer.gear}
                              className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                              title="Pengaturan"
                            >
                              <Settings2 className="h-3.5 w-3.5" />
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={layer.toggle}
                            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                            title={layer.on ? "Sembunyikan" : "Tampilkan"}
                          >
                            {layer.on ? <Eye className="h-3.5 w-3.5 text-emerald-400" /> : <EyeOff className="h-3.5 w-3.5" />}
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>

                  {/* Per-Layer User Drawings (Session-Only / In-Memory) */}
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                      <span>User Drawings (Sesi Ini)</span>
                      {drawings.length > 0 && (
                        <button
                          type="button"
                          onClick={clearAllDrawings}
                          className="text-rose-400 hover:underline"
                        >
                          Clear All
                        </button>
                      )}
                    </div>
                    {drawings.length === 0 ? (
                      <p className="rounded-lg border border-dashed border-slate-800 p-2.5 text-[11px] text-slate-500">
                        Belum ada gambar manual. Pilih tool di rail kiri; setiap gambar dapat disembunyikan atau dihapus satu per satu (tidak disimpan ke DB).
                      </p>
                    ) : (
                      drawings.map((d) => (
                        <div
                          key={d.id}
                          onClick={() => setSelectedDrawingId(d.id)}
                          className={`flex cursor-pointer items-center justify-between rounded-lg border px-2.5 py-1.5 text-[11px] transition ${
                            selectedDrawingId === d.id
                              ? "border-sky-500/50 bg-sky-500/10 text-slate-100"
                              : "border-slate-800 bg-slate-900/60 text-slate-300 hover:border-slate-700"
                          }`}
                        >
                          <span className="flex min-w-0 items-center gap-1.5">
                            <span
                              className="h-2.5 w-2.5 shrink-0 rounded-full border border-slate-700"
                              style={{ backgroundColor: d.color }}
                            />
                            <span className={d.visible ? "truncate" : "truncate text-slate-500 line-through"}>
                              {d.label}
                            </span>
                          </span>
                          <div className="flex shrink-0 items-center gap-1">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                toggleDrawingVisibility(d.id);
                              }}
                              className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                              title={d.visible ? "Sembunyikan layer" : "Tampilkan layer"}
                              aria-label={d.visible ? `Hide ${d.label}` : `Show ${d.label}`}
                            >
                              {d.visible ? <Eye className="h-3.5 w-3.5 text-sky-400" /> : <EyeOff className="h-3.5 w-3.5" />}
                            </button>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                deleteSingleDrawing(d.id);
                              }}
                              className="rounded p-1 text-rose-400 hover:bg-rose-500/15"
                              title="Hapus 1 layer ini"
                              aria-label={`Delete ${d.label}`}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>
          </aside>
        )}
      </div>

      {/* 3. Independent Indicator Settings Modal */}
      {settingsModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
        >
          <div className="w-full max-w-sm space-y-3 rounded-xl border border-slate-700 bg-[#101726] p-4 text-xs shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 pb-2">
              <h3 className="font-semibold text-slate-100">
                {settingsModal === "ema"
                  ? "Pengaturan EMA 21 / 50 / 200"
                  : settingsModal === "htfOb"
                  ? "Pengaturan HTF Order Block (Semantik)"
                  : settingsModal === "ltfOb"
                  ? "Pengaturan LTF Order Block (Dashed)"
                  : "Pengaturan Stoch RSI"}
              </h3>
              <button
                type="button"
                onClick={() => setSettingsModal(null)}
                className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {settingsModal === "ema" && (
              <div className="space-y-2.5">
                {(["ema21", "ema50", "ema200"] as const).map((k) => {
                  const row = settings[k];
                  return (
                    <div key={k} className="flex items-center justify-between gap-2 rounded-lg bg-slate-900/70 p-2">
                      <label className="inline-flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={row.enabled}
                          onChange={(e) =>
                            setSettings((s) => ({ ...s, [k]: { ...s[k], enabled: e.target.checked } }))
                          }
                        />
                        <span className="font-mono uppercase">{k}</span>
                      </label>
                      <div className="flex items-center gap-2">
                        <input
                          type="number"
                          min={2}
                          max={500}
                          value={row.period}
                          onChange={(e) =>
                            setSettings((s) => ({
                              ...s,
                              [k]: { ...s[k], period: Math.max(2, Number(e.target.value) || 21) },
                            }))
                          }
                          className="w-16 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-slate-100"
                        />
                        <input
                          type="color"
                          value={row.color}
                          onChange={(e) =>
                            setSettings((s) => ({ ...s, [k]: { ...s[k], color: e.target.value } }))
                          }
                          className="h-7 w-7 cursor-pointer rounded border border-slate-700 bg-transparent"
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {settingsModal === "htfOb" && (
              <div className="space-y-2">
                <div className="flex items-center justify-between rounded-lg bg-slate-900/70 p-2.5">
                  <span className="text-emerald-300">Bullish OB (Hijau)</span>
                  <input
                    type="color"
                    value={settings.bullishObColor}
                    onChange={(e) => setSettings((s) => ({ ...s, bullishObColor: e.target.value }))}
                    className="h-7 w-10 cursor-pointer rounded border border-slate-700 bg-transparent"
                  />
                </div>
                <div className="flex items-center justify-between rounded-lg bg-slate-900/70 p-2.5">
                  <span className="text-rose-300">Bearish OB (Merah)</span>
                  <input
                    type="color"
                    value={settings.bearishObColor}
                    onChange={(e) => setSettings((s) => ({ ...s, bearishObColor: e.target.value }))}
                    className="h-7 w-10 cursor-pointer rounded border border-slate-700 bg-transparent"
                  />
                </div>
              </div>
            )}

            {settingsModal === "ltfOb" && (
              <div className="space-y-2">
                <div className="flex items-center justify-between rounded-lg bg-slate-900/70 p-2.5">
                  <span className="text-blue-300">LTF Bullish OB (Biru • Dashed)</span>
                  <input
                    type="color"
                    value={settings.ltfBullishColor}
                    onChange={(e) => setSettings((s) => ({ ...s, ltfBullishColor: e.target.value }))}
                    className="h-7 w-10 cursor-pointer rounded border border-slate-700 bg-transparent"
                  />
                </div>
                <div className="flex items-center justify-between rounded-lg bg-slate-900/70 p-2.5">
                  <span className="text-orange-300">LTF Bearish OB (Oranye • Dashed)</span>
                  <input
                    type="color"
                    value={settings.ltfBearishColor}
                    onChange={(e) => setSettings((s) => ({ ...s, ltfBearishColor: e.target.value }))}
                    className="h-7 w-10 cursor-pointer rounded border border-slate-700 bg-transparent"
                  />
                </div>
              </div>
            )}

            {settingsModal === "stochRsi" && (
              <div className="grid grid-cols-2 gap-2">
                {["RSI Len", "Stoch Len", "Smooth K", "Smooth D"].map((lbl, idx) => (
                  <label key={lbl} className="space-y-1">
                    <span className="text-[10px] text-slate-400">{lbl}</span>
                    <input
                      type="number"
                      min={1}
                      max={100}
                      value={settings.stochParams[idx]}
                      onChange={(e) => {
                        const val = Math.max(1, Number(e.target.value) || 1);
                        setSettings((s) => {
                          const next = [...s.stochParams] as [number, number, number, number];
                          next[idx] = val;
                          return { ...s, stochParams: next };
                        });
                      }}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-slate-100"
                    />
                  </label>
                ))}
              </div>
            )}

            <div className="flex justify-end pt-1">
              <button
                type="button"
                onClick={() => setSettingsModal(null)}
                className="rounded-lg bg-emerald-500 px-3 py-1.5 font-semibold text-slate-950 hover:bg-emerald-400"
              >
                Selesai
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
