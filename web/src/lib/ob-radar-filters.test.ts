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
    chochFilter: "ALL",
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
    chochFilter: "2/2",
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
      chochFilter: "1/2",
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

  const parsed = parseRadarFiltersFromQuery("?group=2H&ratio=1,3&obDir=bearish&trend=downtrend&choch=1&broken=1");
  assert.equal(parsed.hasAnyParam, true);
  assert.deepEqual(parsed.filters, {
    tfGroup: "2H",
    selectedScores: [1, 3],
    obDirection: "BEARISH",
    trendDirection: "DOWN",
    chochFilter: "1/2",
    search: "",
    showBroken: true,
  });
});

test("CHoCH filter (Menunggu 0/2, 1/2, 2/2) with legacy fallback, AND intersect, and Back persistence", () => {
  const storage = makeMemoryStorage();

  const rowWaitBounce = mkRow("AAAUSDT", "2H", "BOUNCE", 2, "BULLISH", "UP");
  const rowWaitInRange = mkRow("BBBUSDT", "2H", "IN_RANGE", 2, "BULLISH", "UP");
  const rowOneBelt: ObRadarRow = {
    ...mkRow("CCCUSDT", "2H", "BOUNCE_WITH_CHOCH", 2, "BULLISH", "UP"),
    checklist_json: { choch_score: 1, choch_badge: "1/2", choch_sources: ["HTF_SMC"] },
  };
  const rowLegacyChoch: ObRadarRow = {
    // Legacy row without choch_score / choch_badge -> must safely fall back to 1/2
    ...mkRow("DDDUSDT", "2H", "BOUNCE_WITH_CHOCH", 2, "BULLISH", "UP"),
    checklist_json: null,
  };
  const rowTwoBelts: ObRadarRow = {
    ...mkRow("EEEUSDT", "2H", "BOUNCE_WITH_CHOCH", 3, "BULLISH", "UP"),
    checklist_json: { choch_score: 2, choch_badge: "2/2", choch_sources: ["HTF_SMC", "LTF_ATR"] },
  };
  const rowTwoBeltsBear: ObRadarRow = {
    ...mkRow("FFFUSDT", "2H", "BOUNCE_WITH_CHOCH", 3, "BEARISH", "DOWN"),
    checklist_json: { choch_score: 2, choch_badge: "2/2", choch_sources: ["HTF_SMC", "LTF_ATR"] },
  };

  const rows = [rowWaitBounce, rowWaitInRange, rowOneBelt, rowLegacyChoch, rowTwoBelts, rowTwoBeltsBear];

  // WAIT (0/2)
  const waitRes = filterObRadarRows(rows, {
    tfGroup: "2H",
    selectedScores: [],
    obDirection: "ALL",
    trendDirection: "ALL",
    chochFilter: "WAIT",
    search: "",
  });
  assert.deepEqual(waitRes.map((r) => r.symbol), ["AAAUSDT", "BBBUSDT"]);

  // 1/2 (includes legacy BOUNCE_WITH_CHOCH row safely)
  const oneRes = filterObRadarRows(rows, {
    tfGroup: "2H",
    selectedScores: [],
    obDirection: "ALL",
    trendDirection: "ALL",
    chochFilter: "1/2",
    search: "",
  });
  assert.deepEqual(oneRes.map((r) => r.symbol), ["CCCUSDT", "DDDUSDT"]);

  // 2/2 + AND intersect with Bullish + Uptrend + 3/3
  const twoBullRes = filterObRadarRows(rows, {
    tfGroup: "2H",
    selectedScores: [3],
    obDirection: "BULLISH",
    trendDirection: "UP",
    chochFilter: "2/2",
    search: "",
  });
  assert.deepEqual(twoBullRes.map((r) => r.symbol), ["EEEUSDT"]);

  // Facet counts for CHoCH
  const counts = computeFacetCounts(rows, {
    tfGroup: "2H",
    selectedScores: [],
    obDirection: "ALL",
    trendDirection: "ALL",
    chochFilter: "ALL",
    search: "",
  });
  assert.deepEqual(counts.choch, { ALL: 6, WAIT: 2, "1/2": 2, "2/2": 2 });

  // Persistence round-trip across chart navigation -> Back
  const persisted: PersistedRadarFilters = {
    tfGroup: "2H",
    selectedScores: [3],
    obDirection: "BULLISH",
    trendDirection: "UP",
    chochFilter: "2/2",
    search: "",
    showBroken: false,
  };
  const qs = serializeRadarFiltersToQuery(persisted);
  assert.equal(qs, "group=2H&ratio=3&obDir=bullish&trend=uptrend&choch=2");
  savePersistedRadarFilters(persisted, storage);
  assert.deepEqual(loadPersistedRadarFilters(`?${qs}`, storage), persisted);
  assert.deepEqual(loadPersistedRadarFilters("", storage), persisted);
  assert.equal(buildRadarReturnHref(storage), "/?group=2H&ratio=3&obDir=bullish&trend=uptrend&choch=2");
});
