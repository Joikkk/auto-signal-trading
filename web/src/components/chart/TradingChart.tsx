"use client";

import { useEffect, useRef, useState } from "react";
import { init, dispose, LineType, type Chart, type KLineData } from "klinecharts";
import { Trash2 } from "lucide-react";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { ChartZoneOverlay, Market } from "@/lib/types";

export interface SignalOverlayProps {
  entryMin: number;
  entryMax: number;
  stopLoss: number;
  tp1: number;
  tp2: number;
  tp3: number;
  supportZones?: ChartZoneOverlay[];
  resistanceZones?: ChartZoneOverlay[];
}

const CRYPTO_TFS = ["5m", "15m", "1h", "4h", "1d", "1w"];
const IDX_TFS = ["1d", "1w", "1h", "15m", "5m"];
const INDICATORS = ["EMA", "MA", "BOLL", "VOL", "RSI", "MACD", "KDJ"] as const;
const DRAW_TOOLS = [
  { id: "segment", label: "Trendline" },
  { id: "rayLine", label: "Ray" },
  { id: "horizontalStraightLine", label: "Horizontal" },
  { id: "fibonacciLine", label: "Fib" },
  { id: "parallelStraightLine", label: "Channel" },
] as const;

export function TradingChart({
  market,
  symbol,
  defaultTimeframe,
  signalOverlay,
  onLivePrice,
  onCandlesLoaded,
}: {
  market: Market;
  symbol: string;
  defaultTimeframe?: string;
  signalOverlay?: SignalOverlayProps;
  onLivePrice?: (price: number) => void;
  onCandlesLoaded?: (candles: KLineData[], timeframe: string) => void;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<Chart | null>(null);
  const tfs = market === "crypto" ? CRYPTO_TFS : IDX_TFS;
  const [tf, setTf] = useState(
    defaultTimeframe && tfs.includes(defaultTimeframe) ? defaultTimeframe : market === "crypto" ? "1h" : "1d"
  );
  const [activeIndicators, setActiveIndicators] = useState<string[]>(["EMA", "VOL"]);
  const [showSignalLines, setShowSignalLines] = useState(true);
  const [showSrZones, setShowSrZones] = useState(true);
  const [statusMsg, setStatusMsg] = useState<string>("Memuat chart...");

  // 1. Initialize KLineChart instance
  useEffect(() => {
    if (!containerRef.current) return;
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
      chart.createIndicator("EMA", false, { id: "candle_pane" });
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
        if (market === "crypto") {
          const resp = await fetch(
            `https://data-api.binance.vision/api/v3/klines?symbol=${encodeURIComponent(symbol)}&interval=${tf}&limit=300`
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
          rows = await loadFromStorage(tf);
          if (rows.length === 0 && tf !== "1d") {
            rows = await loadFromStorage("1d");
          }
        }

        if (cancelled) return;
        if (rows.length === 0) {
          setStatusMsg(`Snapshot OHLCV untuk ${symbol} (${tf}) belum tersedia di Storage.`);
          chart.applyNewData([]);
          return;
        }

        const lastClose = rows[rows.length - 1].close;
        const pricePrecision =
          market === "idx"
            ? 0
            : lastClose >= 10
            ? 2
            : lastClose >= 1
            ? 4
            : lastClose >= 0.01
            ? 5
            : lastClose >= 0.0001
            ? 6
            : 8;
        chart.setPriceVolumePrecision(pricePrecision, market === "idx" ? 0 : 2);
        chart.applyNewData(rows);
        onLivePrice?.(lastClose);
        onCandlesLoaded?.(rows, tf);
        setStatusMsg(market === "crypto" ? "Live WebSocket (Binance Vision)" : `Snapshot IDX (${tf})`);

        // Connect live WebSocket for Crypto
        if (market === "crypto") {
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
  }, [market, symbol, tf, onLivePrice]);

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

  const toggleIndicator = (name: string) => {
    const chart = chartRef.current;
    if (!chart) return;
    const isMain = name === "EMA" || name === "MA" || name === "BOLL";
    const paneId = isMain ? "candle_pane" : `pane_${name}`;
    if (activeIndicators.includes(name)) {
      chart.removeIndicator(paneId, name);
      setActiveIndicators((prev) => prev.filter((x) => x !== name));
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
          {signalOverlay && (
            <div className="flex items-center gap-3">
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
          )}
          <span className="truncate text-[10px] text-slate-500 md:text-[11px]">{statusMsg}</span>
        </div>
      </div>

      <div ref={containerRef} className="h-[320px] w-full min-w-0 sm:h-[400px] lg:h-[460px]" />
    </div>
  );
}
