/**
 * Deterministic Trade Journaling math, Call Template formatter, and Monthly aggregator.
 * 100% pure TypeScript — zero paid APIs, zero coupling with Crypto/IDX engines or `active_trades`.
 */

export type JournalMarket = "Crypto" | "IDX" | "Lainnya";
export type JournalDirection = "LONG" | "SHORT";
export type JournalStatus =
  | "watchlist"
  | "limit"
  | "running"
  | "risk_free"
  | "closed"
  | "cancelled";

export interface JournalScreenshot {
  path: string;
  label: string;
  uploaded_at: string;
}

export interface JournalEntryRow {
  id: string;
  user_id: string;
  pair: string;
  market: JournalMarket | null;
  direction: JournalDirection;
  status: JournalStatus;
  trade_date: string; // YYYY-MM-DD
  entry_price: number | null;
  second_entry: number | null;
  second_entry_filled: boolean;
  full_tp: number | null;
  sl_price: number | null;
  exit_price: number | null;
  result_r: number | null;
  pnl_amount: number | null;
  entry_reason: string | null;
  reference: string | null;
  trade_notes: string | null;
  screenshots: JournalScreenshot[];
  closed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface JournalComputedMetrics {
  effectiveEntry: number | null;
  risk1R: number | null;
  tp1: number | null; // 1R Notif (1:1)
  tp2: number | null; // TP1 (1:3)
  tp3: number | null; // Full TP (user input)
  fullTpR: number | null;
  isValidSl: boolean;
}

export interface MonthlySummaryRow {
  month: string; // YYYY-MM
  totalClosed: number;
  wins: number;
  losses: number;
  breakevens: number;
  winratePct: number | null; // wins / (wins + losses) * 100
  totalR: number;
  avgR: number;
}

export interface JournalMonthlyReport {
  allTime: {
    totalClosed: number;
    wins: number;
    losses: number;
    breakevens: number;
    winratePct: number | null;
    totalR: number;
    avgR: number;
  };
  months: MonthlySummaryRow[];
}

export const ACTIVE_KANBAN_STATUSES: readonly JournalStatus[] = [
  "watchlist",
  "limit",
  "running",
  "risk_free",
] as const;

export const ALL_JOURNAL_STATUSES: readonly JournalStatus[] = [
  "watchlist",
  "limit",
  "running",
  "risk_free",
  "closed",
  "cancelled",
] as const;

export const JOURNAL_STATUS_META: Record<
  JournalStatus,
  { label: string; shortLabel: string; badgeCls: string; colAccent: string; dotCls: string }
> = {
  watchlist: {
    label: "Watchlist",
    shortLabel: "Watchlist",
    badgeCls: "border-stone-500/40 bg-stone-500/15 text-stone-300",
    colAccent: "border-stone-500/35",
    dotCls: "bg-stone-400",
  },
  limit: {
    label: "Limit",
    shortLabel: "Limit",
    badgeCls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
    colAccent: "border-amber-500/35",
    dotCls: "bg-amber-400",
  },
  running: {
    label: "Running",
    shortLabel: "Running",
    badgeCls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
    colAccent: "border-emerald-500/35",
    dotCls: "bg-emerald-400",
  },
  risk_free: {
    label: "Risk Free",
    shortLabel: "Risk Free",
    badgeCls: "border-sky-500/40 bg-sky-500/15 text-sky-300",
    colAccent: "border-sky-500/35",
    dotCls: "bg-sky-400",
  },
  closed: {
    label: "Closed",
    shortLabel: "Closed",
    badgeCls: "border-violet-500/40 bg-violet-500/15 text-violet-300",
    colAccent: "border-violet-500/35",
    dotCls: "bg-violet-400",
  },
  cancelled: {
    label: "Cancelled",
    shortLabel: "Cancelled",
    badgeCls: "border-slate-700 bg-slate-800/80 text-slate-400",
    colAccent: "border-slate-700",
    dotCls: "bg-slate-500",
  },
};

export function parseOptionalNum(raw: string | number | null | undefined): number | null {
  if (raw === null || raw === undefined) return null;
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
  const cleaned = raw.trim().replace(/,/g, "");
  if (!cleaned) return null;
  const n = Number(cleaned);
  return Number.isFinite(n) ? n : null;
}

export function normalizePair(raw: string): string {
  return raw.trim().toUpperCase().replace(/\s+/g, "");
}

/**
 * Auto-detects LONG vs SHORT when both `entryPrice` and `fullTp` are present:
 * - `fullTp > entryPrice` -> `LONG`
 * - `fullTp < entryPrice` -> `SHORT`
 */
export function detectDirection(
  entryPrice: number | null,
  fullTp: number | null,
  fallback: JournalDirection = "LONG"
): JournalDirection {
  if (entryPrice != null && fullTp != null && Number.isFinite(entryPrice) && Number.isFinite(fullTp)) {
    if (fullTp > entryPrice) return "LONG";
    if (fullTp < entryPrice) return "SHORT";
  }
  return fallback;
}

/**
 * Effective Entry (`E_eff`):
 * - `(entry_price + second_entry) / 2` when `secondEntryFilled && secondEntry != null`
 * - otherwise `entry_price`
 */
export function computeEffectiveEntry(
  entryPrice: number | null,
  secondEntry: number | null,
  secondEntryFilled: boolean
): number | null {
  if (entryPrice == null || !Number.isFinite(entryPrice)) return null;
  if (secondEntryFilled && secondEntry != null && Number.isFinite(secondEntry)) {
    return (entryPrice + secondEntry) / 2;
  }
  return entryPrice;
}

/**
 * Counts meaningful decimal places in a numeric value or raw string so calculated
 * TP 1 / TP 2 match the user's input precision cleanly.
 */
export function countDecimals(val: string | number | null | undefined): number {
  if (val === null || val === undefined) return 0;
  const s =
    typeof val === "string"
      ? val.trim().replace(/,/g, "")
      : Number.isFinite(val)
      ? val.toFixed(10).replace(/\.?0+$/, "")
      : "";
  const dot = s.indexOf(".");
  if (dot < 0) return 0;
  return Math.min(8, s.length - dot - 1);
}

export function formatJournalPrice(
  value: number | null | undefined,
  referenceValues: Array<string | number | null | undefined> = []
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const maxRefDec = referenceValues.reduce<number>(
    (acc, v) => Math.max(acc, countDecimals(v)),
    0
  );
  const abs = Math.abs(value);
  let decimals = maxRefDec;
  if (decimals === 0) {
    if (abs > 0 && abs < 0.001) decimals = 7;
    else if (abs > 0 && abs < 0.01) decimals = 6;
    else if (abs > 0 && abs < 1) decimals = 5;
    else if (abs > 0 && abs < 100) decimals = 4;
    else if (Number.isInteger(value)) decimals = 0;
    else decimals = 2;
  }
  const fixed = value.toFixed(Math.min(8, Math.max(0, decimals)));
  // Trim trailing zeros only if fractional part exists and reference had fewer decimals
  return fixed.includes(".") ? fixed.replace(/\.?0+$/, "") : fixed;
}

/**
 * Computes `E_eff`, `1R`, `TP 1 (1:1)`, `TP 2 (1:3)`, and `TP 3 (Full TP)`.
 */
export function computeJournalMetrics(input: {
  direction: JournalDirection;
  entry_price: number | null;
  second_entry?: number | null;
  second_entry_filled?: boolean;
  sl_price: number | null;
  full_tp: number | null;
}): JournalComputedMetrics {
  const effectiveEntry = computeEffectiveEntry(
    input.entry_price,
    input.second_entry ?? null,
    Boolean(input.second_entry_filled)
  );
  const sl = input.sl_price;
  const fullTp = input.full_tp;

  if (effectiveEntry == null || sl == null || !Number.isFinite(sl)) {
    return {
      effectiveEntry,
      risk1R: null,
      tp1: null,
      tp2: null,
      tp3: fullTp ?? null,
      fullTpR: null,
      isValidSl: false,
    };
  }

  const isValidSl =
    input.direction === "LONG" ? effectiveEntry > sl : effectiveEntry < sl;
  const risk1R = Math.abs(effectiveEntry - sl);

  if (!isValidSl || risk1R <= 0) {
    return {
      effectiveEntry,
      risk1R: risk1R > 0 ? risk1R : null,
      tp1: null,
      tp2: null,
      tp3: fullTp ?? null,
      fullTpR: null,
      isValidSl: false,
    };
  }

  const sign = input.direction === "LONG" ? 1 : -1;
  const tp1 = effectiveEntry + sign * risk1R;
  const tp2 = effectiveEntry + sign * 3 * risk1R;
  const fullTpR =
    fullTp != null && Number.isFinite(fullTp)
      ? Math.round((((fullTp - effectiveEntry) * sign) / risk1R) * 100) / 100
      : null;

  return {
    effectiveEntry,
    risk1R,
    tp1,
    tp2,
    tp3: fullTp ?? null,
    fullTpR,
    isValidSl: true,
  };
}

/**
 * Computes realized R from `exit_price`, `E_eff`, and `SL`.
 */
export function computeResultR(input: {
  direction: JournalDirection;
  entry_price: number | null;
  second_entry?: number | null;
  second_entry_filled?: boolean;
  sl_price: number | null;
  exit_price: number | null;
}): number | null {
  const effectiveEntry = computeEffectiveEntry(
    input.entry_price,
    input.second_entry ?? null,
    Boolean(input.second_entry_filled)
  );
  const sl = input.sl_price;
  const exit = input.exit_price;
  if (effectiveEntry == null || sl == null || exit == null) return null;
  const risk1R = Math.abs(effectiveEntry - sl);
  if (!Number.isFinite(risk1R) || risk1R <= 0) return null;
  const raw =
    input.direction === "LONG"
      ? (exit - effectiveEntry) / risk1R
      : (effectiveEntry - exit) / risk1R;
  return Math.round(raw * 100) / 100;
}

/**
 * Formats the exact 1-click Copy Call Template (PRD Section 3.5) ready for Discord/Telegram.
 * `Entry 15m` line is automatically omitted when `second_entry` is empty/null.
 */
export function formatCallTemplate(
  input: {
    pair: string;
    direction: JournalDirection;
    entry_price: number | null;
    second_entry?: number | null;
    second_entry_filled?: boolean;
    sl_price: number | null;
    full_tp: number | null;
    exchange?: string;
  },
  rawStrings?: {
    entry_price?: string;
    second_entry?: string;
    sl_price?: string;
    full_tp?: string;
  }
): string {
  const pair = normalizePair(input.pair || "PAIR");
  const dirTitle = input.direction === "SHORT" ? "Short" : "Long";
  const exchange = (input.exchange ?? "Bybit").trim() || "Bybit";

  const metrics = computeJournalMetrics(input);
  const refPrices = [
    rawStrings?.entry_price ?? input.entry_price,
    rawStrings?.second_entry ?? input.second_entry,
    rawStrings?.sl_price ?? input.sl_price,
    rawStrings?.full_tp ?? input.full_tp,
  ];

  const entryStr =
    rawStrings?.entry_price?.trim() ||
    (input.entry_price != null ? formatJournalPrice(input.entry_price, refPrices) : "—");
  const secondStr =
    rawStrings?.second_entry?.trim() ||
    (input.second_entry != null ? formatJournalPrice(input.second_entry, refPrices) : "");
  const slStr =
    rawStrings?.sl_price?.trim() ||
    (input.sl_price != null ? formatJournalPrice(input.sl_price, refPrices) : "—");
  const tp1Str = metrics.tp1 != null ? formatJournalPrice(metrics.tp1, refPrices) : "—";
  const tp2Str = metrics.tp2 != null ? formatJournalPrice(metrics.tp2, refPrices) : "—";
  const tp3Str =
    rawStrings?.full_tp?.trim() ||
    (metrics.tp3 != null ? formatJournalPrice(metrics.tp3, refPrices) : "—");

  const lines: string[] = [
    `**#${pair} - ${dirTitle}**`,
    `__Exchange: ${exchange}__`,
    "",
    `Entry Limit: \`${entryStr}\``,
  ];
  if (secondStr) {
    lines.push(`Entry 15m: \`${secondStr}\``);
  }
  lines.push(
    `SL: \`${slStr}\``,
    "",
    `TP 1: \`${tp1Str}\``,
    `TP 2: \`${tp2Str}\``,
    `TP 3: \`${tp3Str}\``,
    "__(Profit 3R: saya mengamankan profit 35% (±1R) dan set SL ke BEP)__",
    "",
    "⚠️HIGH RISK⚠️",
    "Risk 1%",
    "#DYOR #NFA"
  );
  return lines.join("\n");
}

/**
 * Aggregates Monthly & All-Time statistics strictly for `status === "closed"` entries
 * (`cancelled` and active statuses are excluded).
 * Winrate = Win / (Win + Loss) * 100% (Breakeven excluded from denominator).
 */
export function computeMonthlySummary(entries: readonly JournalEntryRow[]): JournalMonthlyReport {
  const closed = entries.filter((e) => e.status === "closed");
  const byMonth = new Map<string, JournalEntryRow[]>();

  for (const row of closed) {
    const monthKey = (row.trade_date || row.closed_at || row.created_at || "").slice(0, 7) || "Unknown";
    const list = byMonth.get(monthKey) ?? [];
    list.push(row);
    byMonth.set(monthKey, list);
  }

  const summarize = (rows: JournalEntryRow[]) => {
    let wins = 0;
    let losses = 0;
    let breakevens = 0;
    let totalR = 0;
    for (const r of rows) {
      const val = r.result_r != null && Number.isFinite(Number(r.result_r)) ? Number(r.result_r) : 0;
      totalR += val;
      if (val > 0) wins += 1;
      else if (val < 0) losses += 1;
      else breakevens += 1;
    }
    const decided = wins + losses;
    const winratePct = decided > 0 ? Math.round((wins / decided) * 10_000) / 100 : null;
    const roundedTotalR = Math.round(totalR * 100) / 100;
    const avgR = rows.length > 0 ? Math.round((totalR / rows.length) * 100) / 100 : 0;
    return {
      totalClosed: rows.length,
      wins,
      losses,
      breakevens,
      winratePct,
      totalR: roundedTotalR,
      avgR,
    };
  };

  const months: MonthlySummaryRow[] = Array.from(byMonth.entries())
    .sort(([a], [b]) => b.localeCompare(a))
    .map(([month, rows]) => ({
      month,
      ...summarize(rows),
    }));

  return {
    allTime: summarize(closed),
    months,
  };
}

export function formatResultR(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(Number(val))) return "N/A";
  const n = Math.round(Number(val) * 100) / 100;
  if (n === 0) return "0R (BE)";
  return `${n > 0 ? "+" : ""}${n}R`;
}

export function todayLocalIso(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}
