import assert from "node:assert/strict";
import test from "node:test";
import {
  DEFAULT_RADAR_FILTERS,
  RADAR_FILTERS_STORAGE_KEY,
  buildRadarReturnHref,
  clearPersistedRadarFilters,
  computeFacetCounts,
  consumeRadarScrollY,
  filterObRadarRows,
  loadPersistedRadarFilters,
  parseRadarFiltersFromQuery,
  partitionPinnedRadarRows,
  savePersistedRadarFilters,
  saveRadarScrollY,
  serializeRadarFiltersToQuery,
  type PersistedRadarFilters,
  type StorageLike,
} from "./ob-radar-filters.ts";
import type { ObRadarRow } from "./types.ts";

function makeMemoryStorage(): StorageLike {
  const map = new Map<string, string>();
  return {
    getItem: (k) => (map.has(k) ? map.get(k)! : null),
    setItem: (k, v) => {
      map.set(k, v);
    },
    removeItem: (k) => {
      map.delete(k);
    },
  };
}

function mkRow(
  symbol: string,
  tf_group: "2H" | "H4" | "D1",
  reaction_state: "IN_RANGE" | "BOUNCE" | "BOUNCE_WITH_CHOCH" | "BROKEN",
  ob_score: 1 | 2 | 3,
  direction: "BULLISH" | "BEARISH",
  trend_label: "UP" | "DOWN" | "SIDEWAYS"
): ObRadarRow {
  return {
    radar_key: `${symbol}:${tf_group}:${direction}`,
    ob_id: `ob-${symbol}-${tf_group}`,
    symbol,
    tf_group,
    htf: tf_group === "2H" ? "2h" : tf_group === "H4" ? "4h" : "1d",
    ltf: tf_group === "D1" ? "1h" : "15m",
    direction,
    ob_score,
    sources_hit: ["OB_BREAKER", "OB_DETECTOR", "SMC_LUXALGO"].slice(0, ob_score),
    reaction_state,
    is_breaker: reaction_state === "BROKEN",
    ob_low: 100,
    ob_high: 102,
    origin_ts_ms: 1_700_000_000_000,
    last_price: 101,
    htf_atr: 1,
    ltf_atr: 0.5,
    bounce_atr_dist: 0.4,
    choch_level: null,
    choch_ts_ms: null,
    choch_atr_dist: null,
    trend_label,
    ema_21: 102,
    ema_50: 101,
    ema_200: 99,
    ema_alignment: "BULL_FULL",
    adx: 28,
    plus_di: 30,
    minus_di: 12,
    adx_regime: "STRONG_TREND",
    ichimoku_json: null,
    stoch_rsi_k: 45,
    stoch_rsi_d: 42,
    stoch_rsi_label: "NEUTRAL",
    context_hint: "non-call",
    updated_at: new Date().toISOString(),
  };
}

test("persists filter across chart navigation -> browser Back & UI Back (2/3 + Bullish + Uptrend + search)", () => {
  const storage = makeMemoryStorage();
  const rows: ObRadarRow[] = [
    mkRow("BTCUSDT", "H4", "BOUNCE_WITH_CHOCH", 2, "BULLISH", "UP"),
    mkRow("BTCUSDT_SW", "H4", "BOUNCE_WITH_CHOCH", 2, "BULLISH", "SIDEWAYS"),
    mkRow("BTCUSDT_3", "H4", "IN_RANGE", 3, "BULLISH", "UP"),
    mkRow("ETHUSDT", "H4", "BOUNCE", 2, "BULLISH", "UP"),
    mkRow("SOLUSDT", "H4", "BROKEN", 2, "BULLISH", "UP"),
  ];

  // 1) User sets multi-faceted filter on homepage
  const active: PersistedRadarFilters = {
    tfGroup: "H4",
    selectedScores: [2],
    obDirection: "BULLISH",
    trendDirection: "UP",
    search: "BTC",
    showBroken: false,
  };
  const qs = serializeRadarFiltersToQuery(active);
  assert.equal(qs, "group=H4&ratio=2&obDir=bullish&trend=uptrend&q=BTC");

  const beforeFiltered = filterObRadarRows(rows, active);
  const beforePart = partitionPinnedRadarRows(beforeFiltered);
  const beforeCounts = computeFacetCounts(rows, active, { includeBroken: active.showBroken });
  assert.deepEqual(
    beforePart.pinnedChoch.map((r) => r.symbol),
    ["BTCUSDT"]
  );

  // 2) User clicks Chart -> state & scrollY are persisted
  savePersistedRadarFilters(active, storage);
  saveRadarScrollY(640, storage);

  // 3a) UI Back button builds exact return href with query string
  const uiBackHref = buildRadarReturnHref(storage);
  assert.equal(uiBackHref, "/?group=H4&ratio=2&obDir=bullish&trend=uptrend&q=BTC");

  // 3b) Browser Back restores from URL query string
  const restoredFromUrl = loadPersistedRadarFilters(`?${qs}`, storage);
  assert.deepEqual(restoredFromUrl, active);

  // 3c) Full reload / bare `/` link falls back to sessionStorage
  const restoredFromStorage = loadPersistedRadarFilters("", storage);
  assert.deepEqual(restoredFromStorage, active);

  // 4) Restored results, counters, and scroll position match exactly
  const afterFiltered = filterObRadarRows(rows, restoredFromStorage);
  const afterPart = partitionPinnedRadarRows(afterFiltered);
  const afterCounts = computeFacetCounts(rows, restoredFromStorage, {
    includeBroken: restoredFromStorage.showBroken,
  });
  assert.deepEqual(afterPart.pinnedChoch.map((r) => r.symbol), ["BTCUSDT"]);
  assert.deepEqual(afterCounts, beforeCounts);
  assert.equal(consumeRadarScrollY(storage), 640);
  assert.equal(consumeRadarScrollY(storage), null);
});

test("empty match after Back keeps active filters intact (never silently resets)", () => {
  const storage = makeMemoryStorage();
  const active: PersistedRadarFilters = {
    tfGroup: "2H",
    selectedScores: [2, 3],
    obDirection: "BEARISH",
    trendDirection: "DOWN",
    search: "DOGE",
    showBroken: true,
  };
  savePersistedRadarFilters(active, storage);

  // Snapshot refreshes and now has 0 matching rows
  const refreshedRows: ObRadarRow[] = [
    mkRow("BTCUSDT", "2H", "IN_RANGE", 1, "BULLISH", "SIDEWAYS"),
  ];
  const restored = loadPersistedRadarFilters("", storage);
  assert.deepEqual(restored, active);
  assert.equal(filterObRadarRows(refreshedRows, restored).length, 0);
  // Persisted storage still holds the user's filter until explicit Reset
  assert.deepEqual(loadPersistedRadarFilters("", storage), active);
});

test("explicit Reset clears sessionStorage and returns default query, corrupt storage falls back safely", () => {
  const storage = makeMemoryStorage();
  savePersistedRadarFilters(
    {
      tfGroup: "D1",
      selectedScores: [1],
      obDirection: "BULLISH",
      trendDirection: "UP",
      search: "ETH",
      showBroken: true,
    },
    storage
  );
  clearPersistedRadarFilters(storage);
  assert.deepEqual(loadPersistedRadarFilters("", storage), DEFAULT_RADAR_FILTERS);
  assert.equal(serializeRadarFiltersToQuery(DEFAULT_RADAR_FILTERS), "");

  // Corrupt or outdated version schema falls back safely
  storage.setItem(RADAR_FILTERS_STORAGE_KEY, JSON.stringify({ version: 99, tfGroup: "2H" }));
  assert.deepEqual(loadPersistedRadarFilters("", storage), DEFAULT_RADAR_FILTERS);

  const parsed = parseRadarFiltersFromQuery("?group=2H&ratio=1,3&obDir=bearish&trend=downtrend&broken=1");
  assert.equal(parsed.hasAnyParam, true);
  assert.deepEqual(parsed.filters, {
    tfGroup: "2H",
    selectedScores: [1, 3],
    obDirection: "BEARISH",
    trendDirection: "DOWN",
    search: "",
    showBroken: true,
  });
});
