"use client";

import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import type { KLineData } from "klinecharts";
import { TopBar } from "@/components/TopBar";
import { VelaChartWorkspace } from "@/components/chart/VelaChartWorkspace";
import type { ObZoneOverlay } from "@/components/chart/tradeMarkers";
import { buildRadarReturnHref } from "@/lib/ob-radar-filters";
import { buildRadarChartState, detectFallbackLtfOb } from "@/lib/ob-radar-chart";
import { getSupabaseBrowserClient } from "@/lib/supabase";
import type { AssetRow, Market, ObRadarRow, ObRadarTfGroup } from "@/lib/types";

function inferGroupFromTfParam(tfParam: string | null, obTfParam: string | null): ObRadarTfGroup | null {
  const combined = `${obTfParam ?? ""} ${tfParam ?? ""}`.toUpperCase();
  if (combined.includes("2H")) return "2H";
  if (combined.includes("H4") || combined.includes("4H")) return "H4";
  if (combined.includes("D1") || combined.includes("1D")) return "D1";
  return null;
}

function AssetChartContent() {
  const params = useParams<{ symbol: string }>();
  const search = useSearchParams();
  const rawSymbol = decodeURIComponent(params?.symbol ?? "BTCUSDT").trim();
  const market = (search.get("market") === "idx" ? "idx" : "crypto") as Market;
  const normalizedIdxTicker =
    market === "idx" ? rawSymbol.toUpperCase().replace(/\.JK$/i, "") : rawSymbol;
  const symbol = market === "idx" ? normalizedIdxTicker : rawSymbol;
  const requestedTf = search.get("tf") || undefined;
  const requestedGroup = inferGroupFromTfParam(search.get("tf"), search.get("obTf"));

  // Minimal non-call fallback OB info from URL query (when opened directly from a radar link)
  const urlObFallback = useMemo<ObZoneOverlay | null>(() => {
    const low = Number(search.get("obLow"));
    const high = Number(search.get("obHigh"));
    if (!Number.isFinite(low) || !Number.isFinite(high) || low <= 0 || high <= 0) return null;
    const rawTs = Number(search.get("obTs"));
    const direction = (search.get("obDir") === "BEARISH" ? "BEARISH" : "BULLISH") as "BULLISH" | "BEARISH";
    return {
      low: Math.min(low, high),
      high: Math.max(low, high),
      direction,
      label: `HTF OB (${direction === "BULLISH" ? "Bull" : "Bear"})`,
      kind: "htf",
      startTsMs: Number.isFinite(rawTs) && rawTs > 0 ? rawTs : null,
      borderStyle: "solid",
    };
  }, [search]);

  const [loadedCandles, setLoadedCandles] = useState<KLineData[]>([]);
  const [asset, setAsset] = useState<AssetRow | null>(null);
  const [radarRows, setRadarRows] = useState<ObRadarRow[]>([]);
  const [selectedGroup, setSelectedGroup] = useState<ObRadarTfGroup | null>(requestedGroup);
  const [returnHref, setReturnHref] = useState<string>(market === "idx" ? "/idx-plan" : "/");

  useEffect(() => {
    setReturnHref(market === "idx" ? "/idx-plan" : buildRadarReturnHref());
  }, [market]);

  const handleCandlesLoaded = useCallback((candles: KLineData[]) => {
    setLoadedCandles(candles);
  }, []);

  useEffect(() => {
    const supabase = getSupabaseBrowserClient();
    if (!supabase) return;
    let cancelled = false;

    const load = async () => {
      const assetQuery =
        market === "idx"
          ? supabase
              .from("assets")
              .select("*")
              .eq("market", "idx")
              .or(`symbol.eq.${symbol}.JK,symbol.eq.${symbol},base_code.eq.${symbol}`)
              .limit(1)
              .maybeSingle()
          : supabase
              .from("assets")
              .select("*")
              .eq("market", market)
              .eq("symbol", symbol)
              .maybeSingle();

      const radarQuery =
        market === "crypto"
          ? supabase
              .from("ob_radar_items")
              .select("*")
              .eq("symbol", symbol)
              .in("tf_group", ["2H", "H4", "D1"])
              .order("ob_score", { ascending: false })
              .order("updated_at", { ascending: false })
              .limit(20)
          : Promise.resolve({ data: [], error: null });

      const [{ data: assetData }, radarResp] = await Promise.all([assetQuery, radarQuery]);

      if (cancelled) return;
      setAsset((assetData as AssetRow) ?? null);
      if (!radarResp.error && Array.isArray(radarResp.data)) {
        const rows = radarResp.data as ObRadarRow[];
        setRadarRows(rows);
        if (!selectedGroup && rows.length > 0) {
          setSelectedGroup(rows[0].tf_group);
        }
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [market, symbol, selectedGroup]);

  const availableGroups = useMemo(() => {
    const set = new Set<ObRadarTfGroup>();
    for (const r of radarRows) set.add(r.tf_group);
    return (["2H", "H4", "D1"] as ObRadarTfGroup[]).filter((g) => set.has(g));
  }, [radarRows]);

  const activeGroup = selectedGroup ?? availableGroups[0] ?? requestedGroup ?? "H4";

  const activeRadarRow = useMemo(() => {
    const inGroup = radarRows.filter((r) => r.tf_group === activeGroup);
    if (inGroup.length > 0) return inGroup[0];
    return radarRows[0] ?? null;
  }, [radarRows, activeGroup]);

  // Build strictly NON-CALL radar chart state (hit-merged HTF OB + separate context OB + LTF OB + CHoCH + checklist)
  const radarState = useMemo(() => {
    if (!activeRadarRow) return null;
    return buildRadarChartState(activeRadarRow, radarRows);
  }, [activeRadarRow, radarRows]);

  const htfBoxes: ObZoneOverlay[] = useMemo(() => {
    if (radarState) return radarState.htfBoxes;
    return urlObFallback ? [urlObFallback] : [];
  }, [radarState, urlObFallback]);

  const contextBoxes: ObZoneOverlay[] = useMemo(() => {
    return radarState?.contextBoxes ?? [];
  }, [radarState]);

  const ltfBoxes: ObZoneOverlay[] = useMemo(() => {
    if (radarState?.ltfBoxes && radarState.ltfBoxes.length > 0) return radarState.ltfBoxes;
    if (radarState?.ltfBox) return [radarState.ltfBox];
    if (radarState && loadedCandles.length >= 15) {
      const fb = detectFallbackLtfOb(loadedCandles, activeRadarRow?.direction ?? "BULLISH");
      if (fb) {
        return [
          {
            low: fb.low,
            high: fb.high,
            direction: activeRadarRow?.direction ?? "BULLISH",
            label: `LTF OB (${(activeRadarRow?.ltf ?? "15m").toUpperCase()})`,
            kind: "ltf",
            startTsMs: fb.originTsMs,
            borderStyle: "dashed",
          },
        ];
      }
    }
    return [];
  }, [radarState, loadedCandles, activeRadarRow]);

  return (
    <VelaChartWorkspace
      market={market}
      symbol={symbol}
      displayName={asset?.display_name}
      returnHref={returnHref}
      defaultTimeframe={requestedTf ?? activeRadarRow?.htf}
      availableGroups={availableGroups}
      activeGroup={activeGroup}
      onSelectGroup={setSelectedGroup}
      htfBoxes={htfBoxes}
      contextBoxes={contextBoxes}
      ltfBoxes={ltfBoxes}
      ltfBox={ltfBoxes[0] ?? null}
      chochMarkers={radarState?.chochMarkers ?? []}
      checklist={radarState?.checklist ?? null}
      onCandlesLoaded={handleCandlesLoaded}
    />
  );
}

export default function AssetChartPage() {
  return (
    <div className="flex min-h-screen flex-col bg-[#090d16]">
      <TopBar />
      <Suspense fallback={<div className="p-6 text-xs text-slate-400">Memuat chart...</div>}>
        <AssetChartContent />
      </Suspense>
    </div>
  );
}
