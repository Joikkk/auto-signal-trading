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
