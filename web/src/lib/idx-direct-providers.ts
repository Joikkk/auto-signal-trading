/**
 * Server-side Tier-2 Direct Free IDX Providers (Next.js App Router ONLY).
 *
 * Strictly isolated to Indonesian equities (BEI / IDX). Never imported by client components.
 * Zero paid APIs, zero credentials required, zero impact on Crypto modules.
 *
 * Mirrors `fzn0x/idx` (`ipot.js`, `bandar.js`, `yahoo.js`, `brokers.json`) so `/api/idx/*`
 * continues returning real, timestamped IDX data even on Vercel where local Docker
 * `http://idx-sidecar:8787` is unreachable.
 */

export const IDX_BROKER_NAMES: Record<string, string> = {
  AD: "SUKADANA PRIMA SEKURITAS",
  AF: "HARITA KENCANA SEKURITAS",
  AG: "KIWOOM SEKURITAS INDONESIA",
  AH: "SHINHAN SEKURITAS INDONESIA",
  AI: "KAY HIAN SEKURITAS",
  AK: "UBS SEKURITAS INDONESIA",
  AO: "ERDIKHA ELIT SEKURITAS",
  AP: "PACIFIC SEKURITAS INDONESIA",
  AR: "BINAARTHA SEKURITAS",
  AT: "PHINTRACO SEKURITAS",
  AZ: "SUCOR SEKURITAS",
  BB: "VERDHANA SEKURITAS INDONESIA",
  BF: "INTI FIKASA SEKURITAS",
  BK: "J.P. MORGAN SEKURITAS INDONESIA",
  BQ: "KOREA INVESTMENT AND SEKURITAS INDONESIA",
  BR: "TRUST SEKURITAS",
  BS: "EQUITY SEKURITAS INDONESIA",
  CC: "MANDIRI SEKURITAS",
  CD: "MEGA CAPITAL SEKURITAS",
  CP: "KB VALBURY SEKURITAS",
  DD: "MAKINDO SEKURITAS",
  DH: "SINARMAS SEKURITAS",
  DP: "DBS VICKERS SEKURITAS INDONESIA",
  DR: "RHB SEKURITAS INDONESIA",
  DU: "KAF SEKURITAS INDONESIA",
  DX: "BAHANA SEKURITAS",
  EL: "EVERGREEN SEKURITAS INDONESIA",
  EP: "MNC SEKURITAS",
  ES: "EKOKAPITAL SEKURITAS",
  FO: "FORTE GLOBAL SEKURITAS",
  FS: "YUANTA SEKURITAS INDONESIA",
  FZ: "WATERFRONT SEKURITAS INDONESIA",
  GA: "BNC SEKURITAS INDONESIA",
  GI: "WEBULL SEKURITAS INDONESIA",
  GR: "PANIN SEKURITAS TBK.",
  HD: "KGI SEKURITAS INDONESIA",
  HP: "HENAN PUTIHRAI SEKURITAS",
  IC: "INTEGRITY CAPITAL SEKURITAS",
  ID: "ANUGERAH SEKURITAS INDONESIA",
  IF: "SAMUEL SEKURITAS INDONESIA",
  IH: "INDO HARVEST SEKURITAS",
  II: "DANATAMA MAKMUR SEKURITAS",
  IN: "INVESTINDO NUSANTARA SEKURITAS",
  IT: "INTI TELADAN SEKURITAS",
  IU: "INDO CAPITAL SEKURITAS",
  KI: "CIPTADANA SEKURITAS ASIA",
  KK: "PHILLIP SEKURITAS INDONESIA",
  KZ: "CLSA SEKURITAS INDONESIA",
  LG: "TRIMEGAH SEKURITAS INDONESIA TBK.",
  LS: "RELIANCE SEKURITAS INDONESIA TBK.",
  MG: "SEMESTA INDOVEST SEKURITAS",
  MI: "VICTORIA SEKURITAS INDONESIA",
  MU: "MINNA PADI INVESTAMA SEKURITAS TBK",
  NI: "BNI SEKURITAS",
  OD: "BRI DANAREKSA SEKURITAS",
  OK: "NET SEKURITAS",
  PC: "FAC SEKURITAS INDONESIA",
  PD: "INDO PREMIER SEKURITAS",
  PF: "DANASAKTI SEKURITAS INDONESIA",
  PG: "PANCA GLOBAL SEKURITAS",
  PI: "MAGENTA KAPITAL SEKURITAS INDONESIA",
  PO: "PILARMAS INVESTINDO SEKURITAS",
  PP: "ALDIRACITA SEKURITAS INDONESIA",
  PS: "PARAMITRA ALFA SEKURITAS",
  QA: "TUNTUN SEKURITAS INDONESIA",
  RB: "INA SEKURITAS INDONESIA",
  RF: "BUANA CAPITAL SEKURITAS",
  RG: "PROFINDO SEKURITAS INDONESIA",
  RO: "PLUANG MAJU SEKURITAS",
  RS: "YULIE SEKURITAS INDONESIA TBK.",
  RX: "MACQUARIE SEKURITAS INDONESIA",
  SA: "ELIT SUKSES SEKURITAS",
  SF: "SURYA FAJAR SEKURITAS",
  SH: "ARTHA SEKURITAS INDONESIA",
  SQ: "BCA SEKURITAS",
  SS: "SUPRA SEKURITAS INDONESIA",
  TF: "LABA SEKURITAS INDONESIA",
  TP: "OCBC SEKURITAS INDONESIA",
  TS: "DWIDANA SAKTI SEKURITAS",
  XA: "NH KORINDO SEKURITAS INDONESIA",
  XC: "AJAIB SEKURITAS ASIA",
  XL: "STOCKBIT SEKURITAS DIGITAL",
  YB: "YAKIN BERTUMBUH SEKURITAS",
  YJ: "LOTUS ANDALAN SEKURITAS",
  YO: "AMANTARA SEKURITAS INDONESIA",
  YP: "MIRAE ASSET SEKURITAS INDONESIA",
  YU: "CGS INTERNATIONAL SEKURITAS INDONESIA",
  ZP: "MAYBANK SEKURITAS INDONESIA",
  ZR: "BUMIPUTERA SEKURITAS",
};

/** Liquid IDX basket scanned during serverless `mode=broker` / screener fallback. */
export const LIQUID_IDX_UNIVERSE = [
  "BBCA",
  "BBRI",
  "BMRI",
  "BBNI",
  "TLKM",
  "ASII",
  "AMMN",
  "DSSA",
  "BREN",
  "TPIA",
  "ADRO",
  "ANTM",
  "INCO",
  "UNTR",
  "ICBP",
  "INDF",
  "KLBF",
  "GOTO",
  "BRPT",
  "PGAS",
  "PTBA",
  "MDKA",
  "MEDC",
  "KETR",
  "CUAN",
  "BRIS",
  "CPIN",
  "MAPI",
] as const;

const IPOT_BROKSUM_ENDPOINT =
  "https://www.indopremier.com/module/saham/include/data-brokersummary.php";
const IPOT_TOP_BROKER_ENDPOINT =
  "https://www.indopremier.com/module/saham/include/ma-topbroker.php";
const IPOT_ACTIONS_ENDPOINT =
  "https://www.indopremier.com/module/saham/include/corporateaction.php";
const BROWSER_UA =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36";

const FD_MAP: Record<string, string> = { all: "all", foreign: "F", domestic: "D" };
const BOARD_MAP: Record<string, string> = {
  all: "all",
  regular: "RG",
  cash: "TN",
  negotiated: "NG",
};
const KIND_MAP: Record<string, string> = {
  local: "local",
  foreign: "foreign",
  bumn: "state_owned",
};

export interface IpotBrokerSideRow {
  rank: number;
  code: string;
  name: string | null;
  kind: string | null;
  lots: number;
  value: number;
  average_price: number | null;
}

export interface ParsedIpotBroksum {
  invalid?: boolean;
  from: string | null;
  to: string | null;
  buyers: IpotBrokerSideRow[];
  sellers: IpotBrokerSideRow[];
  total_value: number | null;
  total_lots: number | null;
  foreign_net_value: number | null;
  average_price: number | null;
  rounded: boolean;
}

export interface BrokerNetRow {
  code: string;
  name: string | null;
  kind: string | null;
  buy_lots: number;
  buy_value: number;
  buy_avg: number | null;
  sell_lots: number;
  sell_value: number;
  sell_avg: number | null;
  net_lots: number;
  net_value: number;
  avg_price: number | null;
  status: "AKUMULASI" | "DISTRIBUSI" | "NETRAL";
}

function toMdy(iso: string): string {
  const [y, m, d] = iso.split("-");
  return `${m}/${d}/${y}`;
}

function fromMdy(m: string, d: string, y: string): string {
  return `${y}-${m}-${d}`;
}

function addDaysIso(iso: string, delta: number): string {
  return new Date(Date.parse(`${iso}T00:00:00Z`) + delta * 86_400_000).toISOString().slice(0, 10);
}

function isWeekendIso(iso: string): boolean {
  const dow = new Date(`${iso}T00:00:00Z`).getUTCDay();
  return dow === 0 || dow === 6;
}

// IDX trading holidays transcribed from `fzn0x/idx/data/holidays.csv` (2026–2027)
export const IDX_TRADING_HOLIDAYS = new Set<string>([
  "2026-01-01", "2026-01-16", "2026-02-16", "2026-02-17", "2026-03-18",
  "2026-03-19", "2026-03-20", "2026-03-23", "2026-03-24", "2026-04-03",
  "2026-05-01", "2026-05-14", "2026-05-15", "2026-05-27", "2026-05-28",
  "2026-06-01", "2026-06-16", "2026-08-17", "2026-08-25", "2026-12-24",
  "2026-12-25", "2026-12-31",
  "2027-01-01", "2027-01-05", "2027-02-05", "2027-03-08", "2027-03-09",
  "2027-03-10", "2027-03-11", "2027-03-12", "2027-03-15", "2027-03-25",
  "2027-03-26", "2027-05-06", "2027-05-17", "2027-05-18", "2027-05-19",
  "2027-05-20", "2027-06-01", "2027-08-17", "2027-12-24", "2027-12-31",
]);

function isIdxClosedIso(iso: string): boolean {
  return isWeekendIso(iso) || IDX_TRADING_HOLIDAYS.has(iso);
}

export function todayWibIso(now = new Date()): string {
  return new Date(now.getTime() + 7 * 3_600_000).toISOString().slice(0, 10);
}

export function latestWeekdayWibIso(now = new Date()): string {
  let d = todayWibIso(now);
  while (isWeekendIso(d)) d = addDaysIso(d, -1);
  return d;
}

export function latestIdxTradingDayWibIso(now = new Date()): string {
  let d = todayWibIso(now);
  while (isIdxClosedIso(d)) d = addDaysIso(d, -1);
  return d;
}

export function periodStartIso(period: string, endIso: string): string {
  const p = (period || "1w").toLowerCase();
  let start = endIso;
  if (p === "1w") start = addDaysIso(endIso, -6);
  else if (p === "1m") start = addDaysIso(endIso, -30);
  else if (p === "3m") start = addDaysIso(endIso, -90);
  while (start < endIso && isWeekendIso(start)) {
    start = addDaysIso(start, 1);
  }
  return start;
}

/** Parses IPOT abbreviated numbers ("1.6 M", "841.2 B", "687,067"). */
export function parseIpotNumber(text: string | null | undefined): { v: number; rounded: boolean } | null {
  const t = String(text ?? "")
    .trim()
    .replace(/,/g, "");
  if (!t) return null;
  const suffix = t.slice(-1).toUpperCase();
  const multMap: Record<string, number> = { K: 1e3, M: 1e6, B: 1e9, T: 1e12 };
  const mult = multMap[suffix];
  const rawNum = (mult ? t.slice(0, -1) : t).trim();
  const v = Number(rawNum);
  if (!Number.isFinite(v)) return null;
  return { v: Math.round(v * (mult || 1)), rounded: Boolean(mult) };
}

function stripHtml(s: string): string {
  return s
    .replace(/<[^>]*>/g, "")
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&")
    .trim();
}

/** Parses IPOT `data-brokersummary.php` HTML fragment identically to `fzn0x/idx`. */
export function parseIpotBrokerSummaryHtml(html: string): ParsedIpotBroksum {
  const raw = String(html ?? "");
  if (/invalid stock code/i.test(raw.trim())) {
    return {
      invalid: true,
      from: null,
      to: null,
      buyers: [],
      sellers: [],
      total_value: null,
      total_lots: null,
      foreign_net_value: null,
      average_price: null,
      rounded: false,
    };
  }
  const startIdx = raw.indexOf("<tbody>");
  const endIdx = raw.indexOf("</tbody>");
  if (startIdx < 0 || endIdx < 0) {
    throw new Error("Format halaman IPOT broker summary tidak dikenali (tabel tidak ditemukan).");
  }

  let rounded = false;
  const parseNum = (text: string): number | null => {
    const n = parseIpotNumber(text);
    if (!n) return null;
    if (n.rounded) rounded = true;
    return n.v;
  };
  const extractDate = (id: string): string | null => {
    const m = raw.match(new RegExp(`id="${id}"[^>]*?value="(\\d{2})/(\\d{2})/(\\d{4})"`));
    return m ? fromMdy(m[1], m[2], m[3]) : null;
  };

  const buyers: IpotBrokerSideRow[] = [];
  const sellers: IpotBrokerSideRow[] = [];

  raw
    .slice(startIdx, endIdx)
    .split("</tr>")
    .forEach((row, idx) => {
      const cells = Array.from(row.matchAll(/<td[^>]*>([\s\S]*?)<\/td>/g)).map((m) => ({
        cls: (m[1].match(/class="([^"]*)"/) || [])[1] || null,
        text: stripHtml(m[1]),
      }));
      if (cells.length < 9) return;
      const rank = Number.parseInt(cells[4].text, 10) || idx + 1;

      const sides: Array<[IpotBrokerSideRow[], number]> = [
        [buyers, 0],
        [sellers, 5],
      ];
      for (const [side, at] of sides) {
        const code = cells[at].text.toUpperCase();
        if (!code || !/^[A-Z0-9]{2,4}$/.test(code)) continue;
        const kindKey = (cells[at].cls || "").replace(/^text-/, "");
        side.push({
          rank,
          code,
          name: IDX_BROKER_NAMES[code] ?? null,
          kind: KIND_MAP[kindKey] ?? null,
          lots: parseNum(cells[at + 1].text) ?? 0,
          value: parseNum(cells[at + 2].text) ?? 0,
          average_price: parseNum(cells[at + 3].text),
        });
      }
    });

  const footerVal = (label: string): number | null => {
    const pos = raw.indexOf(label);
    if (pos < 0) return null;
    const rest = raw.slice(pos + label.length);
    const lt = rest.indexOf("<");
    return parseNum(lt >= 0 ? rest.slice(0, lt) : rest);
  };

  const totalValue = footerVal("T. Val :");
  const foreignNetValue = footerVal("F. NVal :");
  const totalLots = footerVal("T.Lot :");
  const avg = footerVal("Avg :");

  return {
    from: extractDate("startDateBrokerSummary"),
    to: extractDate("endDateBrokerSummary"),
    buyers,
    sellers,
    total_value: totalValue,
    total_lots: totalLots,
    foreign_net_value: foreignNetValue,
    average_price: totalLots && totalLots > 0 ? avg : null,
    rounded,
  };
}

/** Computes Top 1/3/5 concentration and unified per-broker net flow (matches `normalizer.py`). */
export function computeBroksumBreakdown(
  buyers: IpotBrokerSideRow[],
  sellers: IpotBrokerSideRow[],
  totalValue: number | null
): {
  concentration: {
    top1_buy_pct: number | null;
    top3_buy_pct: number | null;
    top5_buy_pct: number | null;
    top1_sell_pct: number | null;
    top3_sell_pct: number | null;
    top5_sell_pct: number | null;
  };
  brokers_net: BrokerNetRow[];
} {
  let denom = typeof totalValue === "number" && totalValue > 0 ? totalValue : 0;
  if (denom <= 0) {
    const buySum = buyers.reduce((s, r) => s + (r.value || 0), 0);
    const sellSum = sellers.reduce((s, r) => s + (r.value || 0), 0);
    denom = Math.max(buySum, sellSum);
  }
  const topPct = (rows: IpotBrokerSideRow[], n: number): number | null => {
    if (denom <= 0 || rows.length === 0) return null;
    const sum = rows.slice(0, n).reduce((s, r) => s + (r.value || 0), 0);
    return Math.round((sum / denom) * 10_000) / 100;
  };

  const byCode = new Map<string, BrokerNetRow>();
  for (const b of buyers) {
    byCode.set(b.code, {
      code: b.code,
      name: b.name ?? IDX_BROKER_NAMES[b.code] ?? null,
      kind: b.kind,
      buy_lots: b.lots,
      buy_value: b.value,
      buy_avg: b.average_price,
      sell_lots: 0,
      sell_value: 0,
      sell_avg: null,
      net_lots: b.lots,
      net_value: b.value,
      avg_price: b.average_price,
      status: "AKUMULASI",
    });
  }
  for (const s of sellers) {
    const prev = byCode.get(s.code);
    if (prev) {
      prev.sell_lots += s.lots;
      prev.sell_value += s.value;
      prev.sell_avg = s.average_price;
      if (!prev.kind && s.kind) prev.kind = s.kind;
      if (!prev.name && s.name) prev.name = s.name;
    } else {
      byCode.set(s.code, {
        code: s.code,
        name: s.name ?? IDX_BROKER_NAMES[s.code] ?? null,
        kind: s.kind,
        buy_lots: 0,
        buy_value: 0,
        buy_avg: null,
        sell_lots: s.lots,
        sell_value: s.value,
        sell_avg: s.average_price,
        net_lots: -s.lots,
        net_value: -s.value,
        avg_price: s.average_price,
        status: "DISTRIBUSI",
      });
    }
  }

  const brokersNet: BrokerNetRow[] = [];
  for (const row of byCode.values()) {
    const netVal = row.buy_value - row.sell_value;
    const netLots = row.buy_lots - row.sell_lots;
    const gross = row.buy_value + row.sell_value;
    const ratio = gross > 0 ? netVal / gross : 0;
    const status: BrokerNetRow["status"] =
      ratio >= 0.05 ? "AKUMULASI" : ratio <= -0.05 ? "DISTRIBUSI" : "NETRAL";
    brokersNet.push({
      ...row,
      net_lots: Math.round(netLots * 100) / 100,
      net_value: Math.round(netVal * 100) / 100,
      avg_price: netVal >= 0 ? row.buy_avg : row.sell_avg,
      status,
    });
  }
  brokersNet.sort((a, b) => Math.abs(b.net_value) - Math.abs(a.net_value));

  return {
    concentration: {
      top1_buy_pct: topPct(buyers, 1),
      top3_buy_pct: topPct(buyers, 3),
      top5_buy_pct: topPct(buyers, 5),
      top1_sell_pct: topPct(sellers, 1),
      top3_sell_pct: topPct(sellers, 3),
      top5_sell_pct: topPct(sellers, 5),
    },
    brokers_net: brokersNet,
  };
}

function bandarVwap(rows: IpotBrokerSideRow[]): number | null {
  let value = 0;
  let shares = 0;
  for (const r of rows) {
    if (r.value > 0 && r.average_price && r.average_price > 0) {
      value += r.value;
      shares += r.value / r.average_price;
    }
  }
  return shares > 0 ? value / shares : null;
}

function bandarSignalFromPct(netPct: number | null): string {
  if (netPct == null) return "neutral";
  if (netPct >= 15) return "big_accumulation";
  if (netPct >= 5) return "accumulation";
  if (netPct <= -15) return "big_distribution";
  if (netPct <= -5) return "distribution";
  return "neutral";
}

function bandarPhase(sig: string, chgPct: number | null): string | null {
  if (sig === "neutral") return "neutral";
  if (chgPct == null) return null;
  if (sig === "big_accumulation" || sig === "accumulation") {
    return chgPct > 2 ? "markup" : "quiet_accumulation";
  }
  return chgPct < -2 ? "markdown" : "quiet_distribution";
}

export function computeAccumulationScoreFromIpot(
  parsed: ParsedIpotBroksum,
  period: string,
  topN = 5,
  lastPrice: number | null = null,
  priceChangePct: number | null = null
): Record<string, unknown> {
  const topBuy = parsed.buyers.slice(0, topN);
  const topSell = parsed.sellers.slice(0, topN);
  const buyVal = topBuy.reduce((s, r) => s + r.value, 0);
  const sellVal = topSell.reduce((s, r) => s + r.value, 0);
  const buyLots = topBuy.reduce((s, r) => s + r.lots, 0);
  const sellLots = topSell.reduce((s, r) => s + r.lots, 0);
  const netVal = buyVal - sellVal;
  const netLots = buyLots - sellLots;
  const totalVal = parsed.total_value;
  const netPct = totalVal && totalVal > 0 ? (netVal / totalVal) * 100 : null;
  const foreignNetPct =
    parsed.foreign_net_value != null && totalVal && totalVal > 0
      ? (parsed.foreign_net_value / totalVal) * 100
      : null;

  const signal = bandarSignalFromPct(netPct);
  const phase = totalVal && totalVal > 0 ? bandarPhase(signal, priceChangePct) : "neutral";
  const bandarAvg = bandarVwap(topBuy);
  const bandarGainPct =
    bandarAvg && lastPrice && bandarAvg > 0 ? ((lastPrice / bandarAvg) - 1) * 100 : null;

  let score = 50;
  if (netPct != null) {
    let raw = 50 + netPct * 2;
    if (foreignNetPct != null) {
      raw += Math.max(-8, Math.min(8, foreignNetPct * 0.4));
    }
    score = Math.max(0, Math.min(100, Math.round(raw)));
  }

  const reasons: string[] = [];
  if (!totalVal || totalVal <= 0) {
    reasons.push(`Belum ada transaksi tercatat pada rentang ${parsed.from ?? "—"} s/d ${parsed.to ?? "—"}.`);
  } else {
    reasons.push(
      `Top ${topN} pembeli mencatat net ${netPct != null ? `${netPct >= 0 ? "+" : ""}${netPct.toFixed(1)}%` : "—"} dari total transaksi (${signal.replace(/_/g, " ")}).`
    );
    if (parsed.foreign_net_value != null) {
      reasons.push(
        parsed.foreign_net_value >= 0
          ? `Aliran dana asing bersih positif (${foreignNetPct != null ? `+${foreignNetPct.toFixed(1)}%` : "net buy"}).`
          : `Aliran dana asing bersih negatif (${foreignNetPct != null ? `${foreignNetPct.toFixed(1)}%` : "net sell"}).`
      );
    }
    if (bandarAvg != null && bandarGainPct != null) {
      reasons.push(
        `Rata-rata beli Top ${topN} di Rp ${Math.round(bandarAvg).toLocaleString("id-ID")} (${bandarGainPct >= 0 ? `+${bandarGainPct.toFixed(1)}% profit` : `${bandarGainPct.toFixed(1)}% di bawah modal`}).`
      );
    }
  }

  return {
    score,
    signal,
    phase,
    period,
    top_n: topN,
    net_pct: netPct != null ? Math.round(netPct * 100) / 100 : null,
    net_value: netVal,
    net_lots: netLots,
    bandar_average: bandarAvg != null ? Math.round(bandarAvg) : null,
    bandar_gain_pct: bandarGainPct != null ? Math.round(bandarGainPct * 100) / 100 : null,
    foreign_net_value: parsed.foreign_net_value,
    foreign_net_pct: foreignNetPct != null ? Math.round(foreignNetPct * 100) / 100 : null,
    reasons,
    rounded: parsed.rounded,
  };
}

async function fetchIpotPage(
  url: string,
  fetchFn: typeof fetch,
  timeoutMs = 7000
): Promise<string> {
  let lastStatus = 0;
  for (let attempt = 0; attempt < 3; attempt++) {
    if (attempt > 0) {
      await new Promise((r) => setTimeout(r, 200 * attempt));
    }
    const resp = await fetchFn(url, {
      method: "GET",
      headers: {
        "User-Agent": BROWSER_UA,
        Accept: "text/html,application/xhtml+xml",
        Referer: "https://www.indopremier.com/ipotnews/newsSmartSearch.php",
      },
      signal: AbortSignal.timeout(timeoutMs),
    });
    lastStatus = resp.status;
    if (resp.status === 404) {
      // IPOT nginx intermittently emits spurious 404 — retry like fzn0x/idx
      continue;
    }
    if (!resp.ok) {
      const err = new Error(`IPOT HTTP ${resp.status}`);
      (err as Error & { httpStatus?: number }).httpStatus = resp.status;
      throw err;
    }
    return resp.text();
  }
  const err = new Error(`IPOT HTTP ${lastStatus || 404}`);
  (err as Error & { httpStatus?: number }).httpStatus = lastStatus || 404;
  throw err;
}

export async function fetchDirectTickerBroksum(opts: {
  ticker: string;
  period?: string | null;
  date?: string | null;
  from?: string | null;
  to?: string | null;
  investor?: string | null;
  board?: string | null;
  includeBandar?: boolean;
  fetchFn?: typeof fetch;
}): Promise<Record<string, unknown>> {
  const fetchFn = opts.fetchFn ?? fetch;
  const ticker = opts.ticker.trim().toUpperCase().replace(/\.JK$/i, "");
  const investor = (opts.investor ?? "all").toLowerCase();
  const board = (opts.board ?? "all").toLowerCase();
  const period = (opts.period ?? "1w").toLowerCase();

  let toDate = opts.date ?? opts.to ?? latestWeekdayWibIso();
  let fromDate = opts.date ?? opts.from ?? periodStartIso(period, toDate);

  const buildUrl = (f: string, t: string) =>
    `${IPOT_BROKSUM_ENDPOINT}?code=${encodeURIComponent(ticker)}&start=${encodeURIComponent(
      toMdy(f)
    )}&end=${encodeURIComponent(toMdy(t))}&fd=${FD_MAP[investor] ?? "all"}&board=${
      BOARD_MAP[board] ?? "all"
    }`;

  let parsed = parseIpotBrokerSummaryHtml(await fetchIpotPage(buildUrl(fromDate, toDate), fetchFn));
  if (parsed.invalid) {
    const err = new Error(`Kode saham IDX '${ticker}' tidak ditemukan di IPOT.`);
    (err as Error & { httpStatus?: number }).httpStatus = 404;
    throw err;
  }

  // If latest single day has no trades yet (e.g. holiday / before market open), walk back up to 4 weekdays
  if (!opts.date && !opts.from && !opts.to && parsed.buyers.length === 0 && parsed.sellers.length === 0) {
    let cursor = toDate;
    for (let step = 0; step < 4; step++) {
      cursor = addDaysIso(cursor, -1);
      while (isWeekendIso(cursor)) cursor = addDaysIso(cursor, -1);
      const tryFrom = period === "1d" ? cursor : periodStartIso(period, cursor);
      const candidate = parseIpotBrokerSummaryHtml(
        await fetchIpotPage(buildUrl(tryFrom, cursor), fetchFn)
      );
      if (candidate.buyers.length > 0 || candidate.sellers.length > 0) {
        parsed = candidate;
        fromDate = tryFrom;
        toDate = cursor;
        break;
      }
    }
  }

  // Optional fast quote snapshot from Yahoo Finance v8 chart (non-blocking if it fails)
  let quote: Record<string, unknown> | null = null;
  let lastPrice: number | null = parsed.average_price;
  let changePct: number | null = null;
  try {
    const q = await fetchYahooQuickQuote(ticker, fetchFn);
    if (q) {
      quote = q;
      if (typeof q.price === "number") lastPrice = q.price;
      if (typeof q.change_pct === "number") changePct = q.change_pct;
    }
  } catch {
    // non-fatal
  }

  const { concentration, brokers_net } = computeBroksumBreakdown(
    parsed.buyers,
    parsed.sellers,
    parsed.total_value
  );

  const sellVal =
    investor === "all"
      ? parsed.total_value
      : parsed.total_value != null && parsed.foreign_net_value != null
      ? investor === "foreign"
        ? parsed.total_value - parsed.foreign_net_value
        : parsed.total_value + parsed.foreign_net_value
      : null;

  const warnings: string[] = [
    "Data diambil langsung dari provider publik IPOT (mode serverless tanpa sidecar lokal).",
  ];
  if (parsed.rounded) {
    warnings.push("Angka bernilai jutaan ke atas dibulatkan 1 desimal oleh IPOT.");
  }

  return {
    mode: "ticker",
    ticker,
    as_of: new Date().toISOString(),
    quote,
    technical: null,
    broksum: {
      name: (quote?.name as string | null) ?? null,
      from: parsed.from ?? fromDate,
      to: parsed.to ?? toDate,
      investor,
      board,
      total_value: investor === "all" ? parsed.total_value : null,
      total_lots: investor === "all" ? parsed.total_lots : null,
      average_price: investor === "all" ? parsed.average_price : null,
      buy_value: parsed.total_value,
      sell_value: sellVal,
      foreign_net_value: board === "all" ? parsed.foreign_net_value : null,
      buyer_count: parsed.buyers.length,
      seller_count: parsed.sellers.length,
      buyers_complete: false,
      sellers_complete: false,
      rounded: parsed.rounded,
      source: "ipot:direct",
      concentration,
      brokers_net,
      buyers: parsed.buyers,
      sellers: parsed.sellers,
    },
    accumulation_score:
      opts.includeBandar !== false
        ? computeAccumulationScoreFromIpot(parsed, period, 5, lastPrice, changePct)
        : null,
    fundamentals: null,
    corporate_actions: null,
    ownership: null,
    news: null,
    source_provider: quote ? "ipot+yahoo" : "ipot",
    cached: false,
    stale: false,
    warnings,
  };
}

export interface DirectTopBrokerRow {
  rank: number;
  code: string;
  name: string | null;
  kind: string | null;
  total_value: number;
  net_value: number;
  buy_value: number;
  sell_value: number;
  total_lots: number;
  buy_lots: number;
  sell_lots: number;
  net_lots: number;
  frequency: number | null;
  active_stocks: number | null;
  top_buy_tickers: string[];
  top_sell_tickers: string[];
  status: "AKUMULASI" | "DISTRIBUSI" | "NETRAL";
}

/**
 * Parses IPOT's single-page `ma-topbroker.php` HTML fragment (matching `fzn0x/idx/src/providers/ipot/topbroker.rs`).
 * Strips HTML comments first because IPOT appends commented-out placeholder ("Lorem Ipsum") rows.
 */
export function parseIpotTopBrokersHtml(html: string): {
  brokers: DirectTopBrokerRow[];
  rounded: boolean;
} {
  const clean = String(html ?? "").replace(/<!--[\s\S]*?-->/g, "");
  const startIdx = clean.indexOf("<tbody>");
  const endIdx = clean.indexOf("</tbody>");
  if (startIdx < 0 || endIdx < 0) {
    throw new Error("Format halaman IPOT top broker tidak dikenali (tabel tidak ditemukan).");
  }

  let rounded = false;
  const parseNum = (text: string): number | null => {
    const n = parseIpotNumber(text);
    if (!n) return null;
    if (n.rounded) rounded = true;
    return n.v;
  };

  const brokers: DirectTopBrokerRow[] = [];
  clean
    .slice(startIdx, endIdx)
    .split("</tr>")
    .forEach((row) => {
      const cells = Array.from(row.matchAll(/<td[^>]*>([\s\S]*?)<\/td>/g)).map((m) => ({
        cls: (m[1].match(/class="([^"]*)"/) || [])[1] || null,
        text: stripHtml(m[1]),
      }));
      if (cells.length < 9) return;
      const code = cells[1].text.toUpperCase();
      if (!code || !/^[A-Z0-9]{2,4}$/.test(code)) return;
      const rank = Number.parseInt(cells[0].text, 10) || brokers.length + 1;
      const kindKey = (cells[1].cls || "").replace(/^text-/, "");
      const totalVal = parseNum(cells[3].text) ?? 0;
      const netVal = parseNum(cells[4].text) ?? 0;
      const buyVal = parseNum(cells[5].text) ?? 0;
      const sellVal = parseNum(cells[6].text) ?? 0;
      const volumeShares = parseNum(cells[7].text) ?? 0;
      const freq = parseNum(cells[8].text);

      // Skip zero-activity rows
      if (totalVal <= 0 && volumeShares <= 0 && (freq ?? 0) <= 0) return;

      const totalLots = Math.round(volumeShares / 100);
      const gross = buyVal + sellVal || totalVal;
      const ratio = gross > 0 ? netVal / gross : 0;
      const status: DirectTopBrokerRow["status"] =
        ratio >= 0.05 ? "AKUMULASI" : ratio <= -0.05 ? "DISTRIBUSI" : "NETRAL";

      brokers.push({
        rank,
        code,
        name: cells[2].text || IDX_BROKER_NAMES[code] || null,
        kind: KIND_MAP[kindKey] ?? null,
        total_value: totalVal,
        net_value: netVal,
        buy_value: buyVal,
        sell_value: sellVal,
        total_lots: totalLots,
        buy_lots: 0,
        sell_lots: 0,
        net_lots: 0,
        frequency: freq,
        active_stocks: null,
        top_buy_tickers: [],
        top_sell_tickers: [],
        status,
      });
    });

  return { brokers, rounded };
}

/**
 * Single-request market-wide broker activity leaderboard (`ma-topbroker.php`).
 * Zero multi-stock fan-out — only 1 HTTP GET to IPOT.
 */
export async function fetchDirectBrokersLeaderboard(opts: {
  period?: string | null;
  investor?: string | null;
  flow?: string | null;
  limit?: number;
  fetchFn?: typeof fetch;
}): Promise<Record<string, unknown>> {
  const fetchFn = opts.fetchFn ?? fetch;
  const period = (opts.period ?? "1w").toLowerCase();
  const investor = (opts.investor ?? "all").toLowerCase();
  const flow = (opts.flow ?? "all").toLowerCase();
  const limit = Math.max(1, Math.min(100, opts.limit ?? 50));

  const html = await fetchIpotPage(IPOT_TOP_BROKER_ENDPOINT, fetchFn, 7000);
  const parsed = parseIpotTopBrokersHtml(html);
  const filtered = parsed.brokers
    .filter((b) => {
      if (investor === "foreign") return b.kind === "foreign";
      if (investor === "domestic") return b.kind !== "foreign";
      return true;
    })
    .filter((b) => {
      if (flow === "accumulation") return b.status === "AKUMULASI";
      if (flow === "distribution") return b.status === "DISTRIBUSI";
      return true;
    })
    .map((b, idx) => ({ ...b, rank: idx + 1 }));

  const sessionDate = period === "1d" ? latestIdxTradingDayWibIso() : latestWeekdayWibIso();
  const warnings = [
    "Leaderboard broker diambil langsung dari 1 halaman publik IPOT (ma-topbroker, sesi bursa terakhir).",
  ];
  if (parsed.rounded) {
    warnings.push("Angka bernilai jutaan ke atas dibulatkan oleh IPOT.");
  }

  return {
    endpoint: "broksum",
    mode: "brokers",
    as_of: new Date().toISOString(),
    source_provider: "ipot:topbroker",
    cached: false,
    stale: false,
    warnings,
    meta: {
      period,
      investor,
      flow,
      from: sessionDate,
      to: sessionDate,
      scanned_stocks: null,
      total_brokers: filtered.length,
    },
    brokers: filtered.slice(0, limit),
  };
}

export async function fetchDirectBrokerStocks(opts: {
  broker: string;
  period?: string | null;
  from?: string | null;
  to?: string | null;
  limit?: number;
  scan?: number;
  fetchFn?: typeof fetch;
}): Promise<Record<string, unknown>> {
  const fetchFn = opts.fetchFn ?? fetch;
  const broker = opts.broker.trim().toUpperCase();
  const period = (opts.period ?? "1w").toLowerCase();
  const toDate = opts.to ?? (period === "1d" ? latestIdxTradingDayWibIso() : latestWeekdayWibIso());
  const fromDate = opts.from ?? periodStartIso(period, toDate);
  const limit = Math.max(1, Math.min(100, opts.limit ?? 30));
  const scanCap = Math.max(10, Math.min(LIQUID_IDX_UNIVERSE.length, opts.scan ?? 18));

  const universe = Array.from(LIQUID_IDX_UNIVERSE).slice(0, scanCap);
  const stocks: Array<Record<string, unknown>> = [];
  let checked = 0;
  let totalBought = 0;
  let totalSold = 0;
  let lastHttpStatus: number | undefined;

  // Probe in bounded chunks of 6 with early abort if the entire first chunk returns 502/503
  const chunkSize = 6;
  for (let i = 0; i < universe.length; i += chunkSize) {
    const chunk = universe.slice(i, i + chunkSize);
    const results = await Promise.all(
      chunk.map(async (ticker) => {
        const url = `${IPOT_BROKSUM_ENDPOINT}?code=${encodeURIComponent(
          ticker
        )}&start=${encodeURIComponent(toMdy(fromDate))}&end=${encodeURIComponent(
          toMdy(toDate)
        )}&fd=all&board=all`;
        try {
          const html = await fetchIpotPage(url, fetchFn, 5000);
          const parsed = parseIpotBrokerSummaryHtml(html);
          if (parsed.invalid) return null;
          return { ticker, parsed };
        } catch (err) {
          const st = (err as Error & { httpStatus?: number })?.httpStatus;
          if (st) lastHttpStatus = st;
          return null;
        }
      })
    );

    let chunkSuccess = 0;
    for (const item of results) {
      if (!item) continue;
      checked += 1;
      chunkSuccess += 1;
      const buyRow = item.parsed.buyers.find((r) => r.code === broker);
      const sellRow = item.parsed.sellers.find((r) => r.code === broker);
      if (!buyRow && !sellRow) continue;

      const buyVal = buyRow?.value ?? 0;
      const sellVal = sellRow?.value ?? 0;
      const buyLots = buyRow?.lots ?? 0;
      const sellLots = sellRow?.lots ?? 0;
      const netVal = buyVal - sellVal;
      const netLots = buyLots - sellLots;
      const gross = buyVal + sellVal;
      const ratio = gross > 0 ? netVal / gross : 0;
      const status = ratio >= 0.05 ? "AKUMULASI" : ratio <= -0.05 ? "DISTRIBUSI" : "NETRAL";
      const stockTotal = item.parsed.total_value ?? 0;
      const sharePct =
        stockTotal > 0 ? Math.round(((buyVal + sellVal) / (2 * stockTotal)) * 10_000) / 100 : null;

      totalBought += buyVal;
      totalSold += sellVal;
      stocks.push({
        ticker: item.ticker,
        name: null,
        buy_lots: buyLots,
        buy_value: buyVal,
        buy_avg: buyRow?.average_price ?? null,
        buy_rank: buyRow?.rank ?? null,
        sell_lots: sellLots,
        sell_value: sellVal,
        sell_avg: sellRow?.average_price ?? null,
        sell_rank: sellRow?.rank ?? null,
        net_lots: netLots,
        net_value: netVal,
        average_price:
          netVal >= 0
            ? buyRow?.average_price ?? sellRow?.average_price ?? null
            : sellRow?.average_price ?? buyRow?.average_price ?? null,
        share_pct: sharePct,
        status,
      });
    }

    // Fail fast if the entire first batch failed with upstream 502/503 (avoid cascading timeouts)
    if (i === 0 && chunkSuccess === 0 && (lastHttpStatus === 502 || lastHttpStatus === 503)) {
      break;
    }
  }

  if (checked === 0) {
    const statusSuffix = lastHttpStatus ? ` (IPOT HTTP ${lastHttpStatus})` : "";
    const err = new Error(
      `IPOT tidak merespons saat memindai aktivitas broker${statusSuffix}.`
    ) as Error & { httpStatus?: number };
    if (lastHttpStatus) err.httpStatus = lastHttpStatus;
    throw err;
  }

  stocks.sort((a, b) => Math.abs(Number(b.net_value ?? 0)) - Math.abs(Number(a.net_value ?? 0)));

  return {
    endpoint: "broksum",
    mode: "broker",
    as_of: new Date().toISOString(),
    source_provider: "ipot:direct",
    cached: false,
    stale: false,
    warnings: [
      `Memindai ${checked} saham likuid utama IDX langsung dari IPOT (Top 10 buyer/seller per saham).`,
    ],
    broker: {
      code: broker,
      name: IDX_BROKER_NAMES[broker] ?? null,
      period,
      from: fromDate,
      to: toDate,
      scanned: universe.length,
      checked,
      bought_value: totalBought,
      sold_value: totalSold,
      net_value: totalBought - totalSold,
    },
    stocks: stocks.slice(0, limit),
  };
}

// ---------------------------------------------------------------------------
// Yahoo Finance Direct Quote + Technical Indicators + Indonesian Stock Analysis
// ---------------------------------------------------------------------------

interface YahooCandle {
  ts: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

interface YahooChartBundle {
  meta: Record<string, unknown>;
  candles: YahooCandle[];
  dividends: Array<{ date: string; amount: number }>;
}

async function fetchYahooChartBundle(
  ticker: string,
  fetchFn: typeof fetch,
  range = "1y",
  interval = "1d"
): Promise<YahooChartBundle | null> {
  const sym = `${ticker.toUpperCase().replace(/\.JK$/i, "")}.JK`;
  const hosts = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"];
  for (const host of hosts) {
    try {
      const url = `https://${host}/v8/finance/chart/${encodeURIComponent(
        sym
      )}?range=${encodeURIComponent(range)}&interval=${encodeURIComponent(
        interval
      )}&includePrePost=false&events=div%2Csplits`;
      const resp = await fetchFn(url, {
        method: "GET",
        headers: { "User-Agent": BROWSER_UA, Accept: "application/json" },
        signal: AbortSignal.timeout(7000),
      });
      if (!resp.ok) continue;
      const body = (await resp.json()) as {
        chart?: {
          result?: Array<{
            meta?: Record<string, unknown>;
            timestamp?: number[];
            events?: { dividends?: Record<string, { date?: number; amount?: number }> };
            indicators?: {
              quote?: Array<{
                open?: Array<number | null>;
                high?: Array<number | null>;
                low?: Array<number | null>;
                close?: Array<number | null>;
                volume?: Array<number | null>;
              }>;
            };
          }>;
        };
      };
      const res = body?.chart?.result?.[0];
      if (!res) continue;
      const ts = res.timestamp ?? [];
      const q = res.indicators?.quote?.[0] ?? {};
      const candles: YahooCandle[] = [];
      for (let i = 0; i < ts.length; i++) {
        const o = q.open?.[i];
        const h = q.high?.[i];
        const l = q.low?.[i];
        const c = q.close?.[i];
        if (ts[i] == null || o == null || h == null || l == null || c == null || c <= 0) continue;
        candles.push({
          ts: Number(ts[i]) * 1000,
          open: Number(o),
          high: Number(h),
          low: Number(l),
          close: Number(c),
          volume: Number(q.volume?.[i] ?? 0),
        });
      }
      const dividends = Object.values(res.events?.dividends ?? {})
        .filter((d) => typeof d.date === "number" && typeof d.amount === "number")
        .map((d) => ({
          date: new Date(Number(d.date) * 1000).toISOString().slice(0, 10),
          amount: Number(d.amount),
        }))
        .sort((a, b) => b.date.localeCompare(a.date));
      return { meta: res.meta ?? {}, candles, dividends };
    } catch {
      // try mirror host
    }
  }
  return null;
}

export async function fetchYahooQuickQuote(
  ticker: string,
  fetchFn: typeof fetch
): Promise<Record<string, unknown> | null> {
  const bundle = await fetchYahooChartBundle(ticker, fetchFn, "5d", "1d");
  if (!bundle) return null;
  const m = bundle.meta;
  const last = bundle.candles[bundle.candles.length - 1];
  const prev = bundle.candles.length >= 2 ? bundle.candles[bundle.candles.length - 2] : null;
  const price =
    typeof m.regularMarketPrice === "number" ? m.regularMarketPrice : last?.close ?? null;
  const prevClose =
    typeof m.chartPreviousClose === "number"
      ? m.chartPreviousClose
      : typeof m.previousClose === "number"
      ? m.previousClose
      : prev?.close ?? null;
  const change = price != null && prevClose != null ? price - prevClose : null;
  const changePct =
    change != null && prevClose && prevClose > 0 ? (change / prevClose) * 100 : null;

  return {
    name: (m.longName as string | null) ?? (m.shortName as string | null) ?? null,
    currency: (m.currency as string | null) ?? "IDR",
    price,
    change: change != null ? Math.round(change * 100) / 100 : null,
    change_pct: changePct != null ? Math.round(changePct * 100) / 100 : null,
    previous_close: prevClose,
    day_high: typeof m.regularMarketDayHigh === "number" ? m.regularMarketDayHigh : last?.high ?? null,
    day_low: typeof m.regularMarketDayLow === "number" ? m.regularMarketDayLow : last?.low ?? null,
    volume: typeof m.regularMarketVolume === "number" ? m.regularMarketVolume : last?.volume ?? null,
    week52_high: typeof m.fiftyTwoWeekHigh === "number" ? m.fiftyTwoWeekHigh : null,
    week52_low: typeof m.fiftyTwoWeekLow === "number" ? m.fiftyTwoWeekLow : null,
    source: "yahoo:chart",
  };
}

function calcSma(values: number[], period: number): number | null {
  if (values.length < period) return null;
  const slice = values.slice(values.length - period);
  return slice.reduce((a, b) => a + b, 0) / period;
}

function calcEmaSeries(values: number[], period: number): number[] {
  if (values.length === 0) return [];
  const k = 2 / (period + 1);
  const out: number[] = [values[0]];
  for (let i = 1; i < values.length; i++) {
    out.push(values[i] * k + out[i - 1] * (1 - k));
  }
  return out;
}

function calcRsi(closes: number[], period = 14): number | null {
  if (closes.length <= period) return null;
  let gains = 0;
  let losses = 0;
  for (let i = 1; i <= period; i++) {
    const diff = closes[i] - closes[i - 1];
    if (diff >= 0) gains += diff;
    else losses -= diff;
  }
  let avgGain = gains / period;
  let avgLoss = losses / period;
  for (let i = period + 1; i < closes.length; i++) {
    const diff = closes[i] - closes[i - 1];
    avgGain = (avgGain * (period - 1) + (diff > 0 ? diff : 0)) / period;
    avgLoss = (avgLoss * (period - 1) + (diff < 0 ? -diff : 0)) / period;
  }
  if (avgLoss === 0) return 100;
  const rs = avgGain / avgLoss;
  return Math.round((100 - 100 / (1 + rs)) * 100) / 100;
}

function calcAtr(candles: YahooCandle[], period = 14): number | null {
  if (candles.length <= period) return null;
  const trs: number[] = [];
  for (let i = 1; i < candles.length; i++) {
    const prevClose = candles[i - 1].close;
    const tr = Math.max(
      candles[i].high - candles[i].low,
      Math.abs(candles[i].high - prevClose),
      Math.abs(candles[i].low - prevClose)
    );
    trs.push(tr);
  }
  const recent = trs.slice(-period);
  return Math.round((recent.reduce((a, b) => a + b, 0) / recent.length) * 100) / 100;
}

/**
 * Computes deterministic technical & `stock-analysis` plain-language Indonesian summary
 * from daily OHLCV candles (no trade calls, no paid LLM).
 */
export function computeIdxTechnicalAnalysis(candles: YahooCandle[]): Record<string, unknown> | null {
  if (candles.length < 20) return null;
  const closes = candles.map((c) => c.close);
  const vols = candles.map((c) => c.volume);
  const last = candles[candles.length - 1];
  const price = last.close;

  const ema20Series = calcEmaSeries(closes, 20);
  const ema50Series = calcEmaSeries(closes, 50);
  const ema200Series = calcEmaSeries(closes, 200);
  const ema20 = ema20Series[ema20Series.length - 1];
  const ema50 = ema50Series[ema50Series.length - 1];
  const ema200 = closes.length >= 200 ? ema200Series[ema200Series.length - 1] : null;
  const sma20 = calcSma(closes, 20);
  const sma50 = calcSma(closes, 50);
  const sma200 = calcSma(closes, 200);

  const rsi14 = calcRsi(closes, 14);
  const atr14 = calcAtr(candles, 14);

  // MACD (12, 26, 9)
  const ema12 = calcEmaSeries(closes, 12);
  const ema26 = calcEmaSeries(closes, 26);
  const macdLine = closes.map((_, i) => ema12[i] - ema26[i]);
  const macdSig = calcEmaSeries(macdLine, 9);
  const macd = macdLine[macdLine.length - 1];
  const macdSignal = macdSig[macdSig.length - 1];
  const macdHist = macd - macdSignal;

  // Bollinger Bands (20, 2)
  const bbWindow = closes.slice(-20);
  const bbMean = sma20 ?? price;
  const variance = bbWindow.reduce((acc, v) => acc + (v - bbMean) ** 2, 0) / bbWindow.length;
  const stdDev = Math.sqrt(variance);
  const bbUpper = bbMean + 2 * stdDev;
  const bbLower = bbMean - 2 * stdDev;

  // 52W High/Low & Drawdown
  const high52w = Math.max(...candles.map((c) => c.high));
  const low52w = Math.min(...candles.map((c) => c.low));
  const drawdownFromHighPct = high52w > 0 ? ((price - high52w) / high52w) * 100 : 0;
  const pos52wPct = high52w > low52w ? ((price - low52w) / (high52w - low52w)) * 100 : 50;

  // Support / Resistance (20-day swing range)
  const last20 = candles.slice(-20);
  const support20d = Math.min(...last20.map((c) => c.low));
  const resistance20d = Math.max(...last20.map((c) => c.high));

  // Volume ratio vs 20D avg
  const avgVol20 = calcSma(vols, 20) ?? 0;
  const volRatio = avgVol20 > 0 ? last.volume / avgVol20 : null;

  // Multi-period returns
  const retDays = (n: number): number | null => {
    if (closes.length <= n) return null;
    const base = closes[closes.length - 1 - n];
    return base > 0 ? Math.round(((price / base) - 1) * 10_000) / 100 : null;
  };

  // Trend & composite technical strength (0..100, non-call informational)
  let score = 50;
  if (price > ema20) score += 8;
  else score -= 8;
  if (price > ema50) score += 10;
  else score -= 10;
  if (ema200 != null) {
    if (price > ema200) score += 12;
    else score -= 12;
  }
  if (macdHist > 0) score += 8;
  else score -= 8;
  if (rsi14 != null) {
    if (rsi14 >= 50 && rsi14 <= 70) score += 8;
    else if (rsi14 < 35) score -= 6;
    else if (rsi14 > 75) score -= 4;
  }
  if (volRatio != null && volRatio > 1.3 && price >= last.open) score += 4;
  score = Math.max(0, Math.min(100, Math.round(score)));

  let trend: "UPTREND" | "DOWNTREND" | "SIDEWAYS" = "SIDEWAYS";
  if (price > ema50 && ema20 > ema50 && (ema200 == null || price > ema200)) {
    trend = "UPTREND";
  } else if (price < ema50 && ema20 < ema50 && (ema200 == null || price < ema200)) {
    trend = "DOWNTREND";
  }

  let drawdownRisk: "RENDAH" | "SEDANG" | "TINGGI" = "RENDAH";
  if (drawdownFromHighPct <= -25) drawdownRisk = "TINGGI";
  else if (drawdownFromHighPct <= -12) drawdownRisk = "SEDANG";

  const momentumNote =
    rsi14 == null
      ? "Momentum netral"
      : rsi14 >= 70
      ? `RSI ${rsi14.toFixed(0)} (jenuh beli / rawan pullback)`
      : rsi14 <= 30
      ? `RSI ${rsi14.toFixed(0)} (jenuh jual / potensi pantulan)`
      : rsi14 >= 55
      ? `RSI ${rsi14.toFixed(0)} (momentum beli sehat)`
      : `RSI ${rsi14.toFixed(0)} (momentum cenderung lemah)`;

  const trendText =
    trend === "UPTREND"
      ? "Tren naik terjaga di atas EMA 20/50"
      : trend === "DOWNTREND"
      ? "Tren turun di bawah EMA 20/50"
      : "Pergerakan sideways / konsolidasi";

  const plainSummary = `${trendText}; ${momentumNote}; koreksi ${Math.abs(drawdownFromHighPct).toFixed(
    1
  )}% dari puncak 52 minggu (risiko drawdown ${drawdownRisk.toLowerCase()}).`;

  return {
    trend,
    score,
    rsi_14: rsi14,
    macd: Math.round(macd * 100) / 100,
    macd_signal: Math.round(macdSignal * 100) / 100,
    macd_hist: Math.round(macdHist * 100) / 100,
    ema_20: Math.round(ema20 * 100) / 100,
    ema_50: Math.round(ema50 * 100) / 100,
    ema_200: ema200 != null ? Math.round(ema200 * 100) / 100 : null,
    sma_20: sma20 != null ? Math.round(sma20 * 100) / 100 : null,
    sma_50: sma50 != null ? Math.round(sma50 * 100) / 100 : null,
    sma_200: sma200 != null ? Math.round(sma200 * 100) / 100 : null,
    bb_upper: Math.round(bbUpper * 100) / 100,
    bb_lower: Math.round(bbLower * 100) / 100,
    atr_14: atr14,
    atr_pct: atr14 != null && price > 0 ? Math.round((atr14 / price) * 10_000) / 100 : null,
    volume_ratio_20d: volRatio != null ? Math.round(volRatio * 100) / 100 : null,
    avg_volume_20d: Math.round(avgVol20),
    support_20d: support20d,
    resistance_20d: resistance20d,
    week52_high: high52w,
    week52_low: low52w,
    week52_pos_pct: Math.round(pos52wPct * 10) / 10,
    drawdown_52w_pct: Math.round(drawdownFromHighPct * 10) / 10,
    drawdown_risk: drawdownRisk,
    return_1w_pct: retDays(5),
    return_1m_pct: retDays(21),
    return_3m_pct: retDays(63),
    return_1y_pct: retDays(Math.min(240, closes.length - 1)),
    summary_id: plainSummary,
  };
}

let cachedYahooSession: { cookie: string; crumb: string; createdAt: number } | null = null;

async function getYahooCrumbSession(
  fetchFn: typeof fetch
): Promise<{ cookie: string; crumb: string } | null> {
  if (cachedYahooSession && Date.now() - cachedYahooSession.createdAt < 4 * 3_600_000) {
    return cachedYahooSession;
  }
  try {
    const r = await fetchFn("https://fc.yahoo.com", {
      headers: { "User-Agent": BROWSER_UA },
      redirect: "manual",
      signal: AbortSignal.timeout(4000),
    });
    const setCookie = r.headers.get("set-cookie") ?? "";
    const match = setCookie.match(/A3=[^;]+/);
    if (!match) return null;
    const cookie = match[0];
    const c = await fetchFn("https://query2.finance.yahoo.com/v1/test/getcrumb", {
      headers: { "User-Agent": BROWSER_UA, Cookie: cookie },
      signal: AbortSignal.timeout(4000),
    });
    const crumb = (await c.text()).trim();
    if (!c.ok || !crumb || crumb.length > 64 || crumb.includes("<")) return null;
    cachedYahooSession = { cookie, crumb, createdAt: Date.now() };
    return cachedYahooSession;
  } catch {
    return null;
  }
}

async function fetchYahooQuoteSummary(
  ticker: string,
  fetchFn: typeof fetch
): Promise<Record<string, unknown> | null> {
  const sess = await getYahooCrumbSession(fetchFn);
  if (!sess) return null;
  const sym = `${ticker.toUpperCase().replace(/\.JK$/i, "")}.JK`;
  const modules = "assetProfile,summaryDetail,defaultKeyStatistics,financialData,price";
  try {
    const url = `https://query2.finance.yahoo.com/v10/finance/quoteSummary/${encodeURIComponent(
      sym
    )}?modules=${modules}&crumb=${encodeURIComponent(sess.crumb)}`;
    const resp = await fetchFn(url, {
      headers: { "User-Agent": BROWSER_UA, Cookie: sess.cookie, Accept: "application/json" },
      signal: AbortSignal.timeout(6000),
    });
    if (!resp.ok) return null;
    const body = (await resp.json()) as {
      quoteSummary?: { result?: Array<Record<string, Record<string, unknown>>> };
    };
    const r = body?.quoteSummary?.result?.[0];
    if (!r) return null;

    const rawNum = (obj: Record<string, unknown> | undefined, k: string): number | null => {
      const v = obj?.[k];
      if (typeof v === "number" && Number.isFinite(v)) return v;
      if (v && typeof v === "object" && "raw" in v) {
        const rv = (v as { raw?: unknown }).raw;
        return typeof rv === "number" && Number.isFinite(rv) ? rv : null;
      }
      return null;
    };
    const pctNum = (obj: Record<string, unknown> | undefined, k: string): number | null => {
      const v = rawNum(obj, k);
      return v == null ? null : Math.round(v * 10_000) / 100;
    };
    const strVal = (obj: Record<string, unknown> | undefined, k: string): string | null => {
      const v = obj?.[k];
      return typeof v === "string" && v.trim() ? v.trim() : null;
    };

    const ap = r.assetProfile;
    const price = r.price;
    const sd = r.summaryDetail;
    const dks = r.defaultKeyStatistics;
    const fd = r.financialData;
    const de = rawNum(fd, "debtToEquity");

    return {
      name: strVal(price, "longName") ?? strVal(price, "shortName"),
      sector: strVal(ap, "sector"),
      industry: strVal(ap, "industry"),
      currency: strVal(price, "currency") ?? "IDR",
      financial_currency: strVal(fd, "financialCurrency"),
      market_cap: rawNum(price, "marketCap") ?? rawNum(sd, "marketCap"),
      pe_trailing: rawNum(sd, "trailingPE"),
      pe_forward: rawNum(sd, "forwardPE"),
      price_to_book: rawNum(dks, "priceToBook"),
      ev_to_ebitda: rawNum(dks, "enterpriseToEbitda"),
      roe_pct: pctNum(fd, "returnOnEquity"),
      roa_pct: pctNum(fd, "returnOnAssets"),
      net_margin_pct: pctNum(fd, "profitMargins"),
      operating_margin_pct: pctNum(fd, "operatingMargins"),
      revenue_growth_pct: pctNum(fd, "revenueGrowth"),
      earnings_growth_pct: pctNum(fd, "earningsGrowth"),
      debt_to_equity: de != null ? Math.round(de) / 100 : null,
      current_ratio: rawNum(fd, "currentRatio"),
      dividend_yield_pct: pctNum(sd, "dividendYield"),
      eps_ttm: rawNum(dks, "trailingEps"),
      book_value: rawNum(dks, "bookValue"),
      analyst_target_mean: rawNum(fd, "targetMeanPrice"),
      analyst_recommendation: strVal(fd, "recommendationKey"),
    };
  } catch {
    return null;
  }
}

async function fetchDirectCorporateActions(
  ticker: string,
  fetchFn: typeof fetch
): Promise<Array<Record<string, unknown>>> {
  const since = addDaysIso(todayWibIso(), -365);
  const url = `${IPOT_ACTIONS_ENDPOINT}?code=${encodeURIComponent(ticker)}&start=${encodeURIComponent(
    toMdy(since)
  )}`;
  try {
    const html = await fetchIpotPage(url, fetchFn, 5000);
    if (/^\s*invalid stock code/i.test(html)) return [];
    const headingIdx = html.indexOf(">Corporate Actions</h5>");
    if (headingIdx < 0) return [];
    const sec = html.slice(headingIdx);
    const bodyStart = sec.indexOf("<tbody>");
    const bodyEnd = sec.indexOf("</tbody>");
    if (bodyStart < 0 || bodyEnd < 0) return [];
    const rows = sec.slice(bodyStart + 7, bodyEnd).split("</tr>");
    const out: Array<Record<string, unknown>> = [];
    for (const row of rows) {
      const cells = Array.from(row.matchAll(/<td[^>]*>([\s\S]*?)<\/td>/g)).map((m) =>
        stripHtml(m[1])
      );
      if (cells.length < 8) continue;
      const label = cells[2];
      if (!label) continue;
      out.push({
        label,
        amount: cells[3] && cells[3] !== "-" ? Number(cells[3].replace(/,/g, "")) || null : null,
        cum_date: /^\d{4}-\d{2}-\d{2}$/.test(cells[6] ?? "") ? cells[6] : null,
        status: cells[7] || null,
        ex_date: /^\d{4}-\d{2}-\d{2}$/.test(cells[8] ?? "") ? cells[8] : null,
      });
    }
    return out.slice(0, 6);
  } catch {
    return [];
  }
}

async function fetchDirectNewsRss(
  ticker: string,
  fetchFn: typeof fetch
): Promise<Array<Record<string, unknown>>> {
  const feeds = [
    { source: "CNBC Indonesia", url: "https://www.cnbcindonesia.com/market/rss" },
    { source: "Kontan", url: "https://investasi.kontan.co.id/rss" },
  ];
  const needle = ticker.toUpperCase();
  const matched: Array<Record<string, unknown>> = [];
  const general: Array<Record<string, unknown>> = [];

  await Promise.all(
    feeds.map(async (feed) => {
      try {
        const resp = await fetchFn(feed.url, {
          headers: { "User-Agent": BROWSER_UA, Accept: "application/xml,text/xml" },
          signal: AbortSignal.timeout(4500),
        });
        if (!resp.ok) return;
        const xml = await resp.text();
        const items = xml.match(/<item>[\s\S]*?<\/item>/gi) ?? [];
        for (const item of items.slice(0, 20)) {
          const title = stripHtml(
            (item.match(/<title>(?:<!\[CDATA\[)?([\s\S]*?)(?:\]\]>)?<\/title>/i) || [])[1] ?? ""
          );
          const link = stripHtml((item.match(/<link>([\s\S]*?)<\/link>/i) || [])[1] ?? "");
          const pubDate = stripHtml((item.match(/<pubDate>([\s\S]*?)<\/pubDate>/i) || [])[1] ?? "");
          if (!title) continue;
          const entry = {
            title,
            url: link || null,
            source: feed.source,
            published_at: pubDate || null,
            company_match: title.toUpperCase().includes(needle),
          };
          if (entry.company_match) matched.push(entry);
          else general.push(entry);
        }
      } catch {
        // non-fatal
      }
    })
  );

  return [...matched, ...general.slice(0, Math.max(0, 4 - matched.length))].slice(0, 5);
}

export async function fetchDirectFundamentals(opts: {
  ticker: string;
  includeTechnical?: boolean;
  includeActions?: boolean;
  includeNews?: boolean;
  includeBroksum?: boolean;
  fetchFn?: typeof fetch;
}): Promise<Record<string, unknown>> {
  const fetchFn = opts.fetchFn ?? fetch;
  const ticker = opts.ticker.trim().toUpperCase().replace(/\.JK$/i, "");

  const [chartBundle, summary, actions, news, broksumRec] = await Promise.all([
    fetchYahooChartBundle(ticker, fetchFn, "1y", "1d"),
    fetchYahooQuoteSummary(ticker, fetchFn),
    opts.includeActions !== false ? fetchDirectCorporateActions(ticker, fetchFn) : Promise.resolve([]),
    opts.includeNews !== false ? fetchDirectNewsRss(ticker, fetchFn) : Promise.resolve([]),
    opts.includeBroksum
      ? fetchDirectTickerBroksum({ ticker, period: "1w", includeBandar: true, fetchFn }).catch(
          () => null
        )
      : Promise.resolve(null),
  ]);

  if (!chartBundle && !summary) {
    throw new Error(`Data fundamental & harga untuk ${ticker} tidak tersedia dari Yahoo Finance.`);
  }

  const candles = chartBundle?.candles ?? [];
  const last = candles[candles.length - 1];
  const prev = candles.length >= 2 ? candles[candles.length - 2] : null;
  const meta = chartBundle?.meta ?? {};
  const price =
    typeof meta.regularMarketPrice === "number" ? meta.regularMarketPrice : last?.close ?? null;
  const prevClose =
    typeof meta.chartPreviousClose === "number"
      ? meta.chartPreviousClose
      : typeof meta.previousClose === "number"
      ? meta.previousClose
      : prev?.close ?? null;
  const change = price != null && prevClose != null ? price - prevClose : null;
  const changePct =
    change != null && prevClose && prevClose > 0 ? (change / prevClose) * 100 : null;

  const technical = opts.includeTechnical !== false ? computeIdxTechnicalAnalysis(candles) : null;

  // Dividend TTM yield fallback from Yahoo chart dividend events when quoteSummary is blocked
  const oneYearAgo = addDaysIso(todayWibIso(), -365);
  const ttmDivs = (chartBundle?.dividends ?? []).filter((d) => d.date >= oneYearAgo);
  const ttmDivAmount = ttmDivs.reduce((s, d) => s + d.amount, 0);
  const computedDivYield =
    price && price > 0 && ttmDivAmount > 0
      ? Math.round((ttmDivAmount / price) * 10_000) / 100
      : null;

  const fundamentals = {
    name: (summary?.name as string | null) ?? (meta.longName as string | null) ?? (meta.shortName as string | null) ?? null,
    sector: (summary?.sector as string | null) ?? null,
    industry: (summary?.industry as string | null) ?? null,
    financial_currency: (summary?.financial_currency as string | null) ?? "IDR",
    market_cap: (summary?.market_cap as number | null) ?? null,
    pe_trailing: (summary?.pe_trailing as number | null) ?? null,
    pe_forward: (summary?.pe_forward as number | null) ?? null,
    price_to_book: (summary?.price_to_book as number | null) ?? null,
    ev_to_ebitda: (summary?.ev_to_ebitda as number | null) ?? null,
    roe_pct: (summary?.roe_pct as number | null) ?? null,
    roa_pct: (summary?.roa_pct as number | null) ?? null,
    net_margin_pct: (summary?.net_margin_pct as number | null) ?? null,
    operating_margin_pct: (summary?.operating_margin_pct as number | null) ?? null,
    revenue_growth_pct: (summary?.revenue_growth_pct as number | null) ?? null,
    earnings_growth_pct: (summary?.earnings_growth_pct as number | null) ?? null,
    debt_to_equity: (summary?.debt_to_equity as number | null) ?? null,
    current_ratio: (summary?.current_ratio as number | null) ?? null,
    dividend_yield_pct: (summary?.dividend_yield_pct as number | null) ?? computedDivYield,
    eps_ttm: (summary?.eps_ttm as number | null) ?? null,
    book_value: (summary?.book_value as number | null) ?? null,
    analyst_target_mean: (summary?.analyst_target_mean as number | null) ?? null,
    analyst_recommendation: (summary?.analyst_recommendation as string | null) ?? null,
  };

  return {
    ticker,
    as_of: new Date().toISOString(),
    quote: {
      name: fundamentals.name,
      currency: (meta.currency as string | null) ?? "IDR",
      price,
      change: change != null ? Math.round(change * 100) / 100 : null,
      change_pct: changePct != null ? Math.round(changePct * 100) / 100 : null,
      previous_close: prevClose,
      day_high: typeof meta.regularMarketDayHigh === "number" ? meta.regularMarketDayHigh : last?.high ?? null,
      day_low: typeof meta.regularMarketDayLow === "number" ? meta.regularMarketDayLow : last?.low ?? null,
      volume: typeof meta.regularMarketVolume === "number" ? meta.regularMarketVolume : last?.volume ?? null,
      market_cap: fundamentals.market_cap,
      week52_high:
        typeof meta.fiftyTwoWeekHigh === "number"
          ? meta.fiftyTwoWeekHigh
          : (technical?.week52_high as number | null) ?? null,
      week52_low:
        typeof meta.fiftyTwoWeekLow === "number"
          ? meta.fiftyTwoWeekLow
          : (technical?.week52_low as number | null) ?? null,
      source: "yahoo:direct",
    },
    technical,
    broksum: (broksumRec?.broksum as Record<string, unknown> | null) ?? null,
    accumulation_score: (broksumRec?.accumulation_score as Record<string, unknown> | null) ?? null,
    fundamentals,
    corporate_actions: actions.length > 0 ? actions : null,
    ownership: null,
    news: news.length > 0 ? news : null,
    source_provider: broksumRec ? "yahoo+ipot" : "yahoo",
    cached: false,
    stale: false,
    warnings: [
      "Analisa IDX dihitung langsung di server dari Yahoo Finance & IPOT (mode serverless).",
    ],
  };
}

export async function fetchDirectCompare(opts: {
  tickers: string[];
  includeBroksum?: boolean;
  includeActions?: boolean;
  includeNews?: boolean;
  fetchFn?: typeof fetch;
}): Promise<Record<string, unknown>> {
  const fetchFn = opts.fetchFn ?? fetch;
  const unique = Array.from(new Set(opts.tickers.map((t) => t.toUpperCase()))).slice(0, 10);
  const warnings: string[] = [];

  const items = await Promise.all(
    unique.map(async (ticker) => {
      try {
        return await fetchDirectFundamentals({
          ticker,
          includeTechnical: true,
          includeActions: opts.includeActions !== false,
          includeNews: opts.includeNews !== false,
          includeBroksum: opts.includeBroksum !== false,
          fetchFn,
        });
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        warnings.push(`${ticker}: ${msg}`);
        return {
          ticker,
          as_of: new Date().toISOString(),
          quote: null,
          technical: null,
          broksum: null,
          accumulation_score: null,
          fundamentals: null,
          corporate_actions: null,
          ownership: null,
          news: null,
          source_provider: "unavailable",
          cached: false,
          stale: false,
          warnings: [msg],
        };
      }
    })
  );

  const okCount = items.filter((it) => it.quote !== null).length;
  if (okCount === 0) {
    throw new Error("Gagal memuat data perbandingan saham IDX dari Yahoo Finance & IPOT.");
  }

  return {
    endpoint: "compare",
    as_of: new Date().toISOString(),
    source_provider: "yahoo+ipot",
    cached: false,
    stale: false,
    warnings,
    meta: {
      tickers: unique,
      loaded: okCount,
      total: unique.length,
    },
    items,
  };
}

export async function fetchDirectScreener(opts: {
  preset?: string | null;
  limit?: number;
  fetchFn?: typeof fetch;
}): Promise<Record<string, unknown>> {
  const fetchFn = opts.fetchFn ?? fetch;
  const limit = Math.max(1, Math.min(28, opts.limit ?? 15));
  const universe = Array.from(LIQUID_IDX_UNIVERSE).slice(0, Math.max(limit, 16));
  const items: Array<Record<string, unknown>> = [];

  for (let i = 0; i < universe.length; i += 6) {
    const chunk = universe.slice(i, i + 6);
    const batch = await Promise.all(
      chunk.map((ticker) =>
        fetchDirectFundamentals({
          ticker,
          includeTechnical: true,
          includeActions: false,
          includeNews: false,
          includeBroksum: false,
          fetchFn,
        }).catch(() => null)
      )
    );
    for (const row of batch) {
      if (row) items.push(row);
    }
  }

  if (items.length === 0) {
    throw new Error("Screener IDX serverless gagal mengambil data dari Yahoo Finance.");
  }

  const preset = (opts.preset ?? "").toLowerCase();
  items.sort((a, b) => {
    const qa = (a.quote as Record<string, number | null> | null) ?? {};
    const qb = (b.quote as Record<string, number | null> | null) ?? {};
    const fa = (a.fundamentals as Record<string, number | null> | null) ?? {};
    const fb = (b.fundamentals as Record<string, number | null> | null) ?? {};
    if (preset === "worst-performers") return (qa.change_pct ?? 999) - (qb.change_pct ?? 999);
    if (preset === "high-volume") return (qb.volume ?? 0) - (qa.volume ?? 0);
    if (preset === "high-dividend") return (fb.dividend_yield_pct ?? -1) - (fa.dividend_yield_pct ?? -1);
    if (preset === "low-pe") return (fa.pe_trailing ?? 9999) - (fb.pe_trailing ?? 9999);
    if (preset === "large-cap") return (fb.market_cap ?? 0) - (fa.market_cap ?? 0);
    return (qb.change_pct ?? -999) - (qa.change_pct ?? -999);
  });

  return {
    endpoint: "screener",
    as_of: new Date().toISOString(),
    source_provider: "yahoo:direct",
    cached: false,
    stale: false,
    warnings: [
      "Menampilkan screener saham likuid IDX langsung dari Yahoo Finance (mode serverless).",
    ],
    meta: { preset: preset || null, scanned: universe.length, total_matches: items.length },
    items: items.slice(0, limit),
  };
}

/**
 * Dispatcher called by `idx-gateway.ts` as Tier-2 fallback whenever `idx-sidecar`
 * is unset or unreachable (e.g., Vercel production without a local Docker bridge).
 */
export async function executeDirectIdxFallback(opts: {
  endpoint: "screener" | "bandar" | "fundamentals" | "broksum" | "ownership" | "compare";
  queryParams: Record<string, string | null | undefined>;
  ticker?: string | null;
  fetchFn?: typeof fetch;
}): Promise<Record<string, unknown> | null> {
  const fetchFn = opts.fetchFn ?? fetch;
  const qp = opts.queryParams;

  if (opts.endpoint === "broksum") {
    const reqMode = (qp.mode ?? "ticker").toLowerCase();
    if (reqMode === "brokers") {
      return fetchDirectBrokersLeaderboard({
        period: qp.period ?? "1w",
        investor: qp.investor ?? "all",
        flow: qp.flow ?? "all",
        limit: qp.limit ? Number(qp.limit) : 50,
        fetchFn,
      });
    }
    if (reqMode === "broker") {
      if (!qp.broker) return null;
      return fetchDirectBrokerStocks({
        broker: qp.broker,
        period: qp.period ?? "1w",
        from: qp.from ?? null,
        to: qp.to ?? null,
        limit: qp.limit ? Number(qp.limit) : 50,
        scan: qp.scan ? Number(qp.scan) : 18,
        fetchFn,
      });
    }
    const ticker = opts.ticker ?? qp.ticker;
    if (!ticker) return null;
    return fetchDirectTickerBroksum({
      ticker,
      period: qp.period ?? "1w",
      date: qp.date ?? null,
      from: qp.from ?? null,
      to: qp.to ?? null,
      investor: qp.investor ?? "all",
      board: qp.board ?? "all",
      includeBandar: qp.bandar !== "0" && qp.bandar !== "false",
      fetchFn,
    });
  }

  if (opts.endpoint === "bandar") {
    const ticker = opts.ticker ?? qp.ticker;
    if (ticker) {
      return fetchDirectTickerBroksum({
        ticker,
        period: qp.period ?? "1w",
        date: qp.date ?? null,
        from: qp.from ?? null,
        to: qp.to ?? null,
        investor: qp.investor ?? "all",
        board: qp.board ?? "all",
        includeBandar: true,
        fetchFn,
      });
    }
    return null;
  }

  if (opts.endpoint === "fundamentals") {
    const ticker = opts.ticker ?? qp.ticker;
    if (!ticker) return null;
    return fetchDirectFundamentals({
      ticker,
      includeTechnical: qp.technical !== "0",
      includeActions: qp.actions !== "0",
      includeNews: qp.news !== "0",
      includeBroksum: qp.broksum === "1",
      fetchFn,
    });
  }

  if (opts.endpoint === "compare") {
    const tickers = (qp.tickers ?? "")
      .split(",")
      .map((s) => s.trim().toUpperCase())
      .filter((s) => /^[A-Z]{4}$/.test(s));
    if (tickers.length < 2) return null;
    return fetchDirectCompare({
      tickers,
      includeBroksum: qp.broksum !== "0",
      includeActions: qp.actions !== "0",
      includeNews: qp.news !== "0",
      fetchFn,
    });
  }

  if (opts.endpoint === "screener") {
    return fetchDirectScreener({
      preset: qp.preset ?? null,
      limit: qp.limit ? Number(qp.limit) : 15,
      fetchFn,
    });
  }

  // `ownership` requires KSEI SQLite from idx-sidecar; let it fall through to snapshot cache
  return null;
}
