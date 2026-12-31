import assert from "node:assert/strict";
import test from "node:test";
import {
  IDX_DISCLAIMER,
  IdxGatewayRuntime,
  IdxGatewayValidationError,
  executeIdxGatewayRequest,
  validateDateRange,
  validateFilterDsl,
  validateIdxTicker,
  validateLimit,
} from "./idx-gateway.ts";

test("IDX gateway validates 4-letter tickers, dates, limits, and filter DSL strictly", () => {
  assert.equal(validateIdxTicker("bbca"), "BBCA");
  assert.equal(validateIdxTicker("TLKM.JK"), "TLKM");
  assert.throws(() => validateIdxTicker("BTCUSDT"), IdxGatewayValidationError);
  assert.throws(() => validateIdxTicker("BBCA;ls"), IdxGatewayValidationError);

  assert.deepEqual(validateDateRange("2026-10-01", "2026-10-16"), {
    from: "2026-10-01",
    to: "2026-10-16",
  });
  assert.throws(() => validateDateRange("2026-10-20", "2026-10-01"), IdxGatewayValidationError);
  assert.equal(validateLimit("25"), 25);
  assert.throws(() => validateLimit("999"), IdxGatewayValidationError);
  assert.equal(validateFilterDsl("pe<10,div>5"), "pe<10,div>5");
  assert.throws(() => validateFilterDsl("pe<10;whoami"), IdxGatewayValidationError);
});

test("IDX gateway enforces request coalescing, caching, stale fallback on 429/500, and rate limit", async () => {
  const runtime = new IdxGatewayRuntime({ maxPerMinute: 10, windowMs: 60_000 });
  let upstreamCalls = 0;

  const mockFetch = (async () => {
    upstreamCalls += 1;
    await new Promise((r) => setTimeout(r, 30));
    return new Response(
      JSON.stringify({
        ticker: "BBCA",
        as_of: "2026-11-05T10:15:00Z",
        broksum: { foreign_net_value: 303900000000 },
        source_provider: "ipot",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  }) as unknown as typeof fetch;

  // 1) 4 concurrent identical requests -> coalesced into 1 sidecar call
  const concurrent = await Promise.all(
    Array.from({ length: 4 }, () =>
      executeIdxGatewayRequest({
        endpoint: "broksum",
        ticker: "BBCA",
        queryParams: { ticker: "BBCA" },
        clientKey: "client-a",
        runtime,
        fetchFn: mockFetch,
        sidecarUrl: "http://idx-sidecar.internal:8787",
      })
    )
  );
  assert.equal(upstreamCalls, 1);
  assert.equal(concurrent[0].status, 200);
  assert.equal(concurrent[0].body.ticker, "BBCA");
  assert.equal(concurrent[0].body.disclaimer, IDX_DISCLAIMER);
  assert.equal(concurrent[0].body.fundamentals, null);

  // 2) Next request hits fresh memory cache without touching upstream
  const hit = await executeIdxGatewayRequest({
    endpoint: "broksum",
    ticker: "BBCA",
    queryParams: { ticker: "BBCA" },
    clientKey: "client-a",
    runtime,
    fetchFn: mockFetch,
    sidecarUrl: "http://idx-sidecar.internal:8787",
  });
  assert.equal(upstreamCalls, 1);
  assert.equal(hit.headers["X-IDX-Cache"], "HIT");

  // 3) Sidecar fails with 429 on forced refresh -> falls back to stale memory snapshot
  const failingFetch = (async () =>
    new Response(JSON.stringify({ error: "rate_limited", message: "HTTP 429" }), {
      status: 429,
      headers: { "Content-Type": "application/json" },
    })) as unknown as typeof fetch;

  const stale = await executeIdxGatewayRequest({
    endpoint: "broksum",
    ticker: "BBCA",
    queryParams: { ticker: "BBCA" },
    forceRefresh: true,
    clientKey: "client-a",
    runtime,
    fetchFn: failingFetch,
    sidecarUrl: "http://idx-sidecar.internal:8787",
  });
  assert.equal(stale.status, 200);
  assert.equal(stale.body.stale, true);
  assert.equal(stale.headers["X-IDX-Cache"], "STALE-MEMORY");

  // 4) Rate limiter blocks once quota exhausted
  const tightRuntime = new IdxGatewayRuntime({ maxPerMinute: 1, windowMs: 60_000 });
  const r1 = await executeIdxGatewayRequest({
    endpoint: "broksum",
    ticker: "BBCA",
    queryParams: { ticker: "BBCA" },
    clientKey: "client-rl",
    runtime: tightRuntime,
    fetchFn: mockFetch,
    sidecarUrl: "http://idx-sidecar.internal:8787",
  });
  const r2 = await executeIdxGatewayRequest({
    endpoint: "broksum",
    ticker: "BBCA",
    queryParams: { ticker: "BBCA" },
    clientKey: "client-rl",
    runtime: tightRuntime,
    fetchFn: mockFetch,
    sidecarUrl: "http://idx-sidecar.internal:8787",
  });
  assert.equal(r1.status, 200);
  assert.equal(r2.status, 429);
  assert.ok(Number(r2.headers["Retry-After"]) >= 1);
});

test("IDX gateway validates 2-letter broker codes and IDX candles normalize BBCA/DSSA/KETR with 1d fallback", async () => {
  const { validateBrokerCode } = await import("./idx-gateway.ts");
  const {
    IdxHistoryValidationError,
    loadIdxHistoryCandles,
    normalizeIdxChartSymbol,
    normalizeIdxTimeframe,
  } = await import("./idx-candles.ts");

  assert.equal(validateBrokerCode("yp"), "YP");
  assert.throws(() => validateBrokerCode("BTC"), IdxGatewayValidationError);

  assert.deepEqual(normalizeIdxChartSymbol("bbca.jk"), { ticker: "BBCA", yahooSymbol: "BBCA.JK" });
  assert.deepEqual(normalizeIdxChartSymbol("DSSA"), { ticker: "DSSA", yahooSymbol: "DSSA.JK" });
  assert.deepEqual(normalizeIdxChartSymbol("ketr"), { ticker: "KETR", yahooSymbol: "KETR.JK" });
  assert.equal(normalizeIdxTimeframe("1d"), "1d");
  assert.throws(() => normalizeIdxTimeframe("4h"), IdxHistoryValidationError);

  const mockYahooFetch = (async (url: string) => {
    // Intraday 5m empty -> forces automatic 1d fallback
    if (String(url).includes("interval=5m")) {
      return new Response(JSON.stringify({ chart: { result: [{ timestamp: [], indicators: { quote: [{}] } }] } }), {
        status: 200,
      });
    }
    return new Response(
      JSON.stringify({
        chart: {
          result: [
            {
              timestamp: [1730682000, 1730768400],
              indicators: {
                quote: [
                  {
                    open: [5100, 5150],
                    high: [5175, 5200],
                    low: [5075, 5125],
                    close: [5150, 5175],
                    volume: [1000000, 1200000],
                  },
                ],
              },
            },
          ],
        },
      }),
      { status: 200 }
    );
  }) as unknown as typeof fetch;

  const res = await loadIdxHistoryCandles({
    symbol: "KETR.JK",
    tf: "5m",
    forceRefresh: true,
    fetchFn: mockYahooFetch,
  });
  assert.equal(res.ticker, "KETR");
  assert.equal(res.fallback_used, true);
  assert.equal(res.timeframe, "1d");
  assert.equal(res.candles.length, 2);
});

const SAMPLE_IPOT_BBCA_HTML = `
<div>
  <input id="startDateBrokerSummary" value="10/12/2026" />
  <input id="endDateBrokerSummary" value="10/16/2026" />
  <table>
    <tbody>
      <tr>
        <td><span class="text-foreign">AK</span></td><td>420,000</td><td>370.0 B</td><td>8,805</td>
        <td>1</td>
        <td><span class="text-bumn">CC</span></td><td>260,000</td><td>229.0 B</td><td>8,808</td>
      </tr>
      <tr>
        <td><span class="text-local">YP</span></td><td>195,000</td><td>171.8 B</td><td>8,812</td>
        <td>2</td>
        <td><span class="text-local">PD</span></td><td>180,000</td><td>158.5 B</td><td>8,806</td>
      </tr>
    </tbody>
  </table>
  <div>T. Val : 1.85 T<span>|</span>F. NVal : 245.0 B<span>|</span>T.Lot : 2.1 M<span>|</span>Avg : 8,810</div>
</div>
`;

test("IDX gateway Tier-2 direct provider resolves BBCA & YP when sidecar fails with fetch failed", async () => {
  const {
    executeDirectIdxFallback,
    parseIpotBrokerSummaryHtml,
  } = await import("./idx-direct-providers.ts");

  const parsed = parseIpotBrokerSummaryHtml(SAMPLE_IPOT_BBCA_HTML);
  assert.equal(parsed.from, "2026-10-12");
  assert.equal(parsed.to, "2026-10-16");
  assert.equal(parsed.buyers.length, 2);
  assert.equal(parsed.buyers[0].code, "AK");
  assert.equal(parsed.buyers[0].kind, "foreign");
  assert.equal(parsed.buyers[1].code, "YP");
  assert.equal(parsed.buyers[1].name, "MIRAE ASSET SEKURITAS INDONESIA");
  assert.equal(parsed.total_value, 1_850_000_000_000);
  assert.equal(parsed.foreign_net_value, 245_000_000_000);

  const mockDirectFetch = (async (url: string) => {
    const u = String(url);
    if (u.includes("idx-sidecar")) {
      throw new TypeError("fetch failed");
    }
    if (u.includes("data-brokersummary.php")) {
      return new Response(SAMPLE_IPOT_BBCA_HTML, { status: 200 });
    }
    if (u.includes("finance/chart")) {
      return new Response(
        JSON.stringify({
          chart: {
            result: [
              {
                meta: {
                  longName: "PT Bank Central Asia Tbk",
                  currency: "IDR",
                  regularMarketPrice: 8850,
                  chartPreviousClose: 8750,
                },
                timestamp: [1730682000, 1730768400],
                indicators: {
                  quote: [
                    {
                      open: [8700, 8800],
                      high: [8800, 8900],
                      low: [8650, 8750],
                      close: [8750, 8850],
                      volume: [12000000, 15000000],
                    },
                  ],
                },
              },
            ],
          },
        }),
        { status: 200 }
      );
    }
    return new Response("not found", { status: 404 });
  }) as unknown as typeof fetch;

  const runtime = new IdxGatewayRuntime({ maxPerMinute: 30, windowMs: 60_000 });

  // 1) BBCA Per Saham: sidecar throws `fetch failed`, Tier-2 IPOT+Yahoo succeeds!
  const bbcaRes = await executeIdxGatewayRequest({
    endpoint: "broksum",
    ticker: "BBCA",
    queryParams: { mode: "ticker", ticker: "BBCA", period: "1w", bandar: "1" },
    clientKey: "vercel-user",
    runtime,
    fetchFn: mockDirectFetch,
    sidecarUrl: "http://idx-sidecar:8787",
    directFallback: () =>
      executeDirectIdxFallback({
        endpoint: "broksum",
        ticker: "BBCA",
        queryParams: { mode: "ticker", ticker: "BBCA", period: "1w", bandar: "1" },
        fetchFn: mockDirectFetch,
      }),
  });
  assert.equal(bbcaRes.status, 200);
  assert.equal(bbcaRes.headers["X-IDX-Cache"], "DIRECT-SERVER");
  assert.equal(bbcaRes.body.ticker, "BBCA");
  assert.ok(typeof bbcaRes.body.as_of === "string" && bbcaRes.body.as_of.length > 10);
  assert.ok(String(bbcaRes.body.source_provider).includes("ipot"));
  const broksumObj = bbcaRes.body.broksum as Record<string, unknown>;
  assert.equal(broksumObj.total_value, 1_850_000_000_000);
  assert.ok(Array.isArray(broksumObj.brokers_net) && broksumObj.brokers_net.length >= 2);

  // 2) YP Per Broker: sidecar throws `fetch failed`, Tier-2 IPOT broker scan succeeds!
  const ypRes = await executeIdxGatewayRequest({
    endpoint: "broksum",
    queryParams: { mode: "broker", broker: "YP", period: "1w", limit: "25" },
    clientKey: "vercel-user",
    runtime,
    fetchFn: mockDirectFetch,
    sidecarUrl: "http://idx-sidecar:8787",
    directFallback: () =>
      executeDirectIdxFallback({
        endpoint: "broksum",
        queryParams: { mode: "broker", broker: "YP", period: "1w", limit: "25" },
        fetchFn: mockDirectFetch,
      }),
  });
  assert.equal(ypRes.status, 200);
  assert.equal(ypRes.headers["X-IDX-Cache"], "DIRECT-SERVER");
  assert.equal(ypRes.body.mode, "broker");
  const brokerMeta = ypRes.body.broker as Record<string, unknown>;
  assert.equal(brokerMeta.code, "YP");
  assert.equal(brokerMeta.name, "MIRAE ASSET SEKURITAS INDONESIA");
  assert.ok(Array.isArray(ypRes.body.stocks) && (ypRes.body.stocks as unknown[]).length > 0);
});

test("IDX gateway classifies error_kind & validates compare ticker list", async () => {
  const { classifyIdxErrorKind, validateTickerList } = await import("./idx-gateway.ts");

  assert.equal(classifyIdxErrorKind(401, "Unauthorized"), "auth_error");
  assert.equal(classifyIdxErrorKind(403, "Cloudflare blocked"), "auth_error");
  assert.equal(classifyIdxErrorKind(429, "Too Many Requests"), "rate_limited");
  assert.equal(classifyIdxErrorKind(502, "IPOT HTTP 502"), "upstream_error");
  assert.equal(classifyIdxErrorKind(undefined, "fetch failed"), "sidecar_down");

  assert.deepEqual(validateTickerList("bbca, bbri.jk, BMRI, BBCA"), ["BBCA", "BBRI", "BMRI"]);
  assert.throws(() => validateTickerList("BBCA"), IdxGatewayValidationError);
  assert.throws(() => validateTickerList("BTCUSDT,BBCA"), IdxGatewayValidationError);
});

test("IDX navigation & filter persistence restores exact IDX route and never lands on Crypto", async () => {
  const {
    buildIdxChartHref,
    getIdxReturnLabel,
    parseIdxHomeFromSearch,
    parseIdxPlanFromSearch,
    readIdxReturnHref,
    saveIdxReturnHref,
    serializeIdxHomeHref,
    serializeIdxPlanHref,
  } = await import("./idx-nav-state.ts");

  const mem = new Map<string, string>();
  const storage = {
    getItem: (k: string) => mem.get(k) ?? null,
    setItem: (k: string, v: string) => {
      mem.set(k, v);
    },
    removeItem: (k: string) => {
      mem.delete(k);
    },
  };

  // Homepage IDX with active filters -> Chart -> Back restores exact IDX URL & filters
  const idxHref = serializeIdxHomeHref({
    tab: "universe",
    syariah: true,
    q: "BBCA",
  });
  assert.equal(idxHref, "/?market=idx&tab=universe&syariah=1&q=BBCA");
  saveIdxReturnHref(idxHref, storage);

  const chartUrl = buildIdxChartHref("BBCA.JK", idxHref);
  assert.ok(chartUrl.startsWith("/chart/BBCA?market=idx&returnTo="));

  const restored = readIdxReturnHref(null, storage);
  assert.equal(restored, idxHref);
  assert.equal(getIdxReturnLabel(restored), "Saham IDX");

  const parsed = parseIdxHomeFromSearch(restored.slice(1));
  assert.equal(parsed.market, "idx");
  assert.equal(parsed.filters.tab, "universe");
  assert.equal(parsed.filters.syariah, true);
  assert.equal(parsed.filters.q, "BBCA");

  // IDX Plan filters round-trip
  const planHref = serializeIdxPlanHref({ setup: "swing", syariah: true, liquid: true, q: "DSSA" });
  const parsedPlan = parseIdxPlanFromSearch(planHref.split("?")[1] ?? "");
  assert.deepEqual(parsedPlan, { setup: "swing", syariah: true, liquid: true, q: "DSSA" });
  assert.equal(getIdxReturnLabel("/idx/broksum?mode=ticker&ticker=BBCA"), "Broksum IDX");
  assert.equal(getIdxReturnLabel("/idx/compare?tickers=BBCA,BBRI"), "Compare IDX");

  // Guard: Crypto or external URLs are NEVER accepted as IDX returnHref
  saveIdxReturnHref("/", storage);
  saveIdxReturnHref("https://evil.example", storage);
  assert.equal(readIdxReturnHref(null, storage), idxHref);
});

test("IDX gateway Supabase on-demand relay bridges Vercel to local Stockbit sidecar", async () => {
  const prevUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const prevKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
  process.env.NEXT_PUBLIC_SUPABASE_URL = "https://mock-project.supabase.co";
  process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = "anon-key-test";

  try {
    let pollCount = 0;
    const mockRelayFetch = (async (url: string, init?: RequestInit) => {
      const u = String(url);
      if (u.includes("/rest/v1/idx_sidecar_snapshots")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (u.includes("/rest/v1/idx_sidecar_requests") && init?.method === "POST") {
        return new Response(JSON.stringify([{ id: "req-uuid-123" }]), { status: 201 });
      }
      if (u.includes("/rest/v1/idx_sidecar_requests") && init?.method === "GET") {
        pollCount += 1;
        if (pollCount === 1) {
          return new Response(JSON.stringify([{ status: "processing", response_json: null }]), {
            status: 200,
          });
        }
        return new Response(
          JSON.stringify([
            {
              status: "completed",
              response_json: {
                mode: "ticker",
                ticker: "BBCA",
                as_of: "2026-12-31T14:30:00Z",
                source_provider: "stockbit",
                broksum: { total_value: 2_100_000_000_000, foreign_net_value: 185_000_000_000, buyers: [], sellers: [] },
              },
            },
          ]),
          { status: 200 }
        );
      }
      return new Response("unexpected", { status: 502 });
    }) as unknown as typeof fetch;

    const runtime = new IdxGatewayRuntime({ maxPerMinute: 20, windowMs: 60_000 });
    const reqHeaders = new Headers({ Authorization: "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test.sig" });
    const res = await executeIdxGatewayRequest({
      endpoint: "broksum",
      ticker: "BBCA",
      queryParams: { mode: "ticker", ticker: "BBCA", period: "1w" },
      requestHeaders: reqHeaders,
      runtime,
      fetchFn: mockRelayFetch,
    });
    assert.equal(res.status, 200);
    assert.equal(res.headers["X-IDX-Cache"], "SIDECAR-RELAY");
    assert.equal(res.body.source_provider, "stockbit");
    assert.equal(res.body.ticker, "BBCA");
  } finally {
    if (prevUrl === undefined) delete process.env.NEXT_PUBLIC_SUPABASE_URL;
    else process.env.NEXT_PUBLIC_SUPABASE_URL = prevUrl;
    if (prevKey === undefined) delete process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
    else process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = prevKey;
  }
});

const SAMPLE_IPOT_TOPBROKER_HTML = `
<!--Top Broker-->
<table>
  <thead>
    <tr>
      <th>#</th><th colspan="2">Company</th><th>T.Val</th><th>N.Val</th><th>B.Val</th><th>S.Val</th><th>T.Vol</th><th>T.Freq</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td>1</td>
      <td><span class="text-foreign">AK</span></td>
      <td><span class="text-foreign">UBS Sekuritas Indonesia</span></td>
      <td><span>2.11 T</span></td>
      <td><span>176.10 B</span></td>
      <td><span>1.14 T</span></td>
      <td><span>965.90 B</span></td>
      <td><span>3.08 B</span></td>
      <td><span>213,043</span></td>
    </tr>
    <tr>
      <td>2</td>
      <td><span class="text-foreign">ZP</span></td>
      <td><span class="text-foreign">Maybank Sekuritas Indonesia</span></td>
      <td><span>910.00 B</span></td>
      <td><span>-120.00 B</span></td>
      <td><span>395.00 B</span></td>
      <td><span>515.00 B</span></td>
      <td><span>1.20 B</span></td>
      <td><span>84,100</span></td>
    </tr>
  </tbody>
</table>
<!-- <tbody><tr><td>99</td><td>XX</td><td>Lorem Ipsum</td><td>1</td><td>1</td><td>1</td><td>1</td><td>1</td><td>1</td></tr></tbody> -->
`;

test("parseIpotTopBrokersHtml parses single-page IPOT broker leaderboard and strips HTML comments", async () => {
  const { parseIpotTopBrokersHtml } = await import("./idx-direct-providers.ts");
  const parsed = parseIpotTopBrokersHtml(SAMPLE_IPOT_TOPBROKER_HTML);
  assert.equal(parsed.brokers.length, 2);
  assert.equal(parsed.brokers[0].code, "AK");
  assert.equal(parsed.brokers[0].kind, "foreign");
  assert.equal(parsed.brokers[0].status, "AKUMULASI");
  assert.equal(parsed.brokers[1].code, "ZP");
  assert.equal(parsed.brokers[1].status, "DISTRIBUSI");
  assert.equal(parsed.brokers[1].total_lots, 12_000_000);
});

test("IDX gateway serves mode=brokers leaderboard and ZP drill-down from Supabase snapshots when IPOT returns 502", async () => {
  const prevUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const prevKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
  process.env.NEXT_PUBLIC_SUPABASE_URL = "https://mock-project.supabase.co";
  process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = "anon-key-test";

  try {
    const nowIso = new Date().toISOString();
    const cachedTickerRows = [
      {
        cache_key: "idx:broksum:BBCA:1w",
        ticker: "BBCA",
        ttl_seconds: 1800,
        updated_at: nowIso,
        payload_json: {
          mode: "ticker",
          ticker: "BBCA",
          as_of: nowIso,
          source_provider: "stockbit",
          broksum: {
            from: "2026-12-24",
            to: "2026-12-30",
            total_value: 2_000_000_000_000,
            brokers_net: [
              {
                code: "ZP",
                name: "MAYBANK SEKURITAS INDONESIA",
                kind: "foreign",
                buy_lots: 120000,
                buy_value: 110_000_000_000,
                buy_avg: 9166,
                sell_lots: 30000,
                sell_value: 27_500_000_000,
                sell_avg: 9150,
                avg_price: 9166,
              },
              {
                code: "YP",
                name: "MIRAE ASSET SEKURITAS INDONESIA",
                kind: "foreign",
                buy_lots: 80000,
                buy_value: 73_000_000_000,
                buy_avg: 9125,
                sell_lots: 95000,
                sell_value: 86_800_000_000,
                sell_avg: 9136,
                avg_price: 9136,
              },
            ],
          },
        },
      },
      {
        cache_key: "idx:broksum:BBRI:1w",
        ticker: "BBRI",
        ttl_seconds: 1800,
        updated_at: nowIso,
        payload_json: {
          mode: "ticker",
          ticker: "BBRI",
          as_of: nowIso,
          source_provider: "stockbit",
          broksum: {
            from: "2026-12-24",
            to: "2026-12-30",
            total_value: 1_500_000_000_000,
            brokers_net: [
              {
                code: "ZP",
                name: "MAYBANK SEKURITAS INDONESIA",
                kind: "foreign",
                buy_lots: 90000,
                buy_value: 45_000_000_000,
                buy_avg: 5000,
                sell_lots: 10000,
                sell_value: 5_000_000_000,
                sell_avg: 5010,
                avg_price: 5000,
              },
            ],
          },
        },
      },
    ];

    const mockFetch = (async (url: string) => {
      const u = String(url);
      if (u.includes("/rest/v1/idx_sidecar_snapshots") && u.includes("ticker=is.null")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (u.includes("/rest/v1/idx_sidecar_snapshots") && u.includes("ticker=not.is.null")) {
        return new Response(JSON.stringify(cachedTickerRows), { status: 200 });
      }
      if (u.includes("indopremier.com")) {
        return new Response("502 Bad Gateway", { status: 502 });
      }
      return new Response("not found", { status: 404 });
    }) as unknown as typeof fetch;

    const runtime = new IdxGatewayRuntime({ maxPerMinute: 30, windowMs: 60_000 });

    // 1) mode=brokers returns full leaderboard from cached Stockbit ticker snapshots (<150ms, zero IPOT 502!)
    const lbRes = await executeIdxGatewayRequest({
      endpoint: "broksum",
      queryParams: { mode: "brokers", period: "1w", limit: "50" },
      runtime,
      fetchFn: mockFetch,
    });
    assert.equal(lbRes.status, 200);
    assert.equal(lbRes.headers["X-IDX-Cache"], "SUPABASE-FRESH");
    assert.equal(lbRes.body.mode, "brokers");
    assert.equal(lbRes.body.source_provider, "stockbit");
    const brokers = lbRes.body.brokers as Array<Record<string, unknown>>;
    assert.equal(brokers.length, 2);
    assert.equal(brokers[0].code, "ZP");
    assert.equal(brokers[0].active_stocks, 2);
    assert.equal(brokers[0].status, "AKUMULASI");

    // 2) mode=broker&broker=ZP drill-down aggregates ZP's stocks from cached Stockbit snapshots instead of 502!
    const zpRes = await executeIdxGatewayRequest({
      endpoint: "broksum",
      queryParams: { mode: "broker", broker: "ZP", period: "1w", limit: "50" },
      runtime,
      fetchFn: mockFetch,
    });
    assert.equal(zpRes.status, 200);
    assert.equal(zpRes.headers["X-IDX-Cache"], "SUPABASE-FRESH");
    assert.equal(zpRes.body.mode, "broker");
    const zpMeta = zpRes.body.broker as Record<string, unknown>;
    assert.equal(zpMeta.code, "ZP");
    assert.equal(zpMeta.name, "MAYBANK SEKURITAS INDONESIA");
    const zpStocks = zpRes.body.stocks as Array<Record<string, unknown>>;
    assert.equal(zpStocks.length, 2);
    assert.deepEqual(
      zpStocks.map((s) => s.ticker),
      ["BBCA", "BBRI"]
    );

    // 3) Investor=foreign + Flow=accumulation strictly filters leaderboard rows
    const foreignAccRes = await executeIdxGatewayRequest({
      endpoint: "broksum",
      queryParams: { mode: "brokers", period: "1w", investor: "foreign", flow: "accumulation", limit: "50" },
      runtime,
      fetchFn: mockFetch,
    });
    assert.equal(foreignAccRes.status, 200);
    const fBrokers = foreignAccRes.body.brokers as Array<Record<string, unknown>>;
    assert.equal(fBrokers.length, 1);
    assert.equal(fBrokers[0].code, "ZP");
    assert.equal(fBrokers[0].status, "AKUMULASI");
  } finally {
    if (prevUrl === undefined) delete process.env.NEXT_PUBLIC_SUPABASE_URL;
    else process.env.NEXT_PUBLIC_SUPABASE_URL = prevUrl;
    if (prevKey === undefined) delete process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
    else process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = prevKey;
  }
});



