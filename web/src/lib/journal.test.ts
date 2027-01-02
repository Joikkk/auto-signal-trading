import assert from "node:assert/strict";
import test from "node:test";
import {
  computeJournalMetrics,
  computeMonthlySummary,
  computeResultR,
  detectDirection,
  formatCallTemplate,
  type JournalEntryRow,
} from "./journal.ts";

test("detectDirection auto-detects LONG and SHORT from Entry vs Full TP", () => {
  assert.equal(detectDirection(1.0, 1.5), "LONG");
  assert.equal(detectDirection(1.0, 0.7), "SHORT");
  assert.equal(detectDirection(1.0, null, "SHORT"), "SHORT");
});

test("computeJournalMetrics calculates TP 1 (1R), TP 2 (3R), TP 3 (Full TP), and Second Entry average", () => {
  // Standard LONG without second entry filled
  const m1 = computeJournalMetrics({
    direction: "LONG",
    entry_price: 100,
    second_entry: 95,
    second_entry_filled: false,
    sl_price: 90,
    full_tp: 150,
  });
  assert.equal(m1.effectiveEntry, 100);
  assert.equal(m1.risk1R, 10);
  assert.equal(m1.tp1, 110);
  assert.equal(m1.tp2, 130);
  assert.equal(m1.tp3, 150);
  assert.equal(m1.fullTpR, 5);
  assert.equal(m1.isValidSl, true);

  // LONG with second entry filled -> avg entry = (100 + 96) / 2 = 98, 1R = 8
  const m2 = computeJournalMetrics({
    direction: "LONG",
    entry_price: 100,
    second_entry: 96,
    second_entry_filled: true,
    sl_price: 90,
    full_tp: 138,
  });
  assert.equal(m2.effectiveEntry, 98);
  assert.equal(m2.risk1R, 8);
  assert.equal(m2.tp1, 106);
  assert.equal(m2.tp2, 122);
  assert.equal(m2.fullTpR, 5);

  // SHORT
  const m3 = computeJournalMetrics({
    direction: "SHORT",
    entry_price: 2.0,
    sl_price: 2.2,
    full_tp: 1.2,
  });
  assert.equal(m3.risk1R?.toFixed(2), "0.20");
  assert.equal(m3.tp1?.toFixed(2), "1.80");
  assert.equal(m3.tp2?.toFixed(2), "1.40");
  assert.equal(m3.tp3, 1.2);
  assert.equal(m3.fullTpR, 4);
});

test("computeResultR calculates realized R for LONG, SHORT, and Breakeven", () => {
  assert.equal(
    computeResultR({ direction: "LONG", entry_price: 100, sl_price: 90, exit_price: 131.5 }),
    3.15
  );
  assert.equal(
    computeResultR({ direction: "SHORT", entry_price: 100, sl_price: 110, exit_price: 110 }),
    -1
  );
  assert.equal(
    computeResultR({ direction: "LONG", entry_price: 100, sl_price: 90, exit_price: 100 }),
    0
  );
});

test("formatCallTemplate outputs exact Discord/Telegram copy template and omits Entry 15m when empty", () => {
  const withSecond = formatCallTemplate(
    {
      pair: " xpl ",
      direction: "LONG",
      entry_price: 0.45,
      second_entry: 0.435,
      sl_price: 0.42,
      full_tp: 0.6,
    },
    { entry_price: "0.45", second_entry: "0.435", sl_price: "0.42", full_tp: "0.60" }
  );
  assert.equal(
    withSecond,
    [
      "**#XPL - Long**",
      "__Exchange: Bybit__",
      "",
      "Entry Limit: `0.45`",
      "Entry 15m: `0.435`",
      "SL: `0.42`",
      "",
      "TP 1: `0.48`",
      "TP 2: `0.54`",
      "TP 3: `0.60`",
      "__(Profit 3R: saya mengamankan profit 35% (±1R) dan set SL ke BEP)__",
      "",
      "⚠️HIGH RISK⚠️",
      "Risk 1%",
      "#DYOR #NFA",
    ].join("\n")
  );

  const withoutSecond = formatCallTemplate({
    pair: "PENDLE",
    direction: "SHORT",
    entry_price: 5.0,
    second_entry: null,
    sl_price: 5.5,
    full_tp: 3.0,
  });
  assert.ok(withoutSecond.includes("**#PENDLE - Short**"));
  assert.ok(!withoutSecond.includes("Entry 15m:"));
  assert.ok(withoutSecond.includes("TP 1: `4.5`"));
  assert.ok(withoutSecond.includes("TP 2: `3.5`"));
  assert.ok(withoutSecond.includes("TP 3: `3`"));
});

test("computeMonthlySummary counts only closed trades and excludes Breakeven from Winrate denominator", () => {
  const mk = (overrides: Partial<JournalEntryRow>): JournalEntryRow => ({
    id: "id",
    user_id: "u1",
    pair: "BTC",
    market: "Crypto",
    direction: "LONG",
    status: "closed",
    trade_date: "2027-01-02",
    entry_price: 100,
    second_entry: null,
    second_entry_filled: false,
    full_tp: 150,
    sl_price: 90,
    exit_price: 130,
    result_r: 3,
    pnl_amount: null,
    entry_reason: null,
    reference: null,
    trade_notes: null,
    screenshots: [],
    closed_at: "2027-01-02T10:00:00Z",
    created_at: "2027-01-02T09:00:00Z",
    updated_at: "2027-01-02T10:00:00Z",
    ...overrides,
  });

  const report = computeMonthlySummary([
    mk({ id: "1", trade_date: "2027-01-02", status: "closed", result_r: 3.15 }),
    mk({ id: "2", trade_date: "2027-01-03", status: "closed", result_r: -1 }),
    mk({ id: "3", trade_date: "2027-01-04", status: "closed", result_r: 0 }), // BE
    mk({ id: "4", trade_date: "2027-01-05", status: "cancelled", result_r: -1 }), // excluded
    mk({ id: "5", trade_date: "2027-01-06", status: "running", result_r: null }), // excluded
    mk({ id: "6", trade_date: "2026-12-20", status: "closed", result_r: 4.28 }),
  ]);

  assert.equal(report.allTime.totalClosed, 4);
  assert.equal(report.allTime.wins, 2);
  assert.equal(report.allTime.losses, 1);
  assert.equal(report.allTime.breakevens, 1);
  // Winrate = 2 / (2 + 1) * 100 = 66.67% (BE excluded)
  assert.equal(report.allTime.winratePct, 66.67);
  assert.equal(report.allTime.totalR, 6.43);

  assert.equal(report.months.length, 2);
  assert.equal(report.months[0].month, "2027-01");
  assert.equal(report.months[0].winratePct, 50); // 1W, 1L, 1BE -> 1/2 = 50%
  assert.equal(report.months[1].month, "2026-12");
  assert.equal(report.months[1].winratePct, 100);
});
