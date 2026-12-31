import { NextRequest, NextResponse } from "next/server";
import { executeDirectIdxFallback } from "@/lib/idx-direct-providers";
import {
  ALLOWED_BOARDS,
  ALLOWED_FLOWS,
  ALLOWED_INVESTORS,
  ALLOWED_PERIODS,
  ALLOWED_SOURCES,
  IdxGatewayValidationError,
  executeIdxGatewayRequest,
  getClientKey,
  validateBrokerCode,
  validateChoice,
  validateDateRange,
  validateIdxTicker,
  validateIsoDate,
  validateLimit,
} from "@/lib/idx-gateway";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest): Promise<NextResponse> {
  try {
    const sp = req.nextUrl.searchParams;
    const mode = (sp.get("mode") ?? "ticker").trim().toLowerCase();
    const source = validateChoice(sp.get("source"), ALLOWED_SOURCES, "source", "auto");
    const investor = validateChoice(
      sp.get("investor") ?? sp.get("investor_type"),
      ALLOWED_INVESTORS,
      "investor",
      "all"
    );
    const flow = validateChoice(
      sp.get("flow") ?? sp.get("flow_type"),
      ALLOWED_FLOWS,
      "flow",
      "all"
    );
    const refresh = sp.get("refresh") === "1" || sp.get("refresh") === "true";

    if (mode === "brokers") {
      const period = validateChoice(sp.get("period"), ALLOWED_PERIODS, "period", "1w");
      const { from, to } = validateDateRange(sp.get("from"), sp.get("to"));
      const limit = validateLimit(sp.get("limit"), 50, 1, 100);

      const queryParams = {
        mode: "brokers",
        period: from || to ? null : period,
        from,
        to,
        investor,
        flow,
        limit: String(limit),
        source,
        refresh: refresh ? "1" : undefined,
      };
      const result = await executeIdxGatewayRequest({
        endpoint: "broksum",
        queryParams,
        forceRefresh: refresh,
        clientKey: getClientKey(req.headers),
        requestHeaders: req.headers,
        timeoutMs: 25_000,
        directFallback: () =>
          executeDirectIdxFallback({
            endpoint: "broksum",
            queryParams,
          }),
      });

      return NextResponse.json(result.body, {
        status: result.status,
        headers: result.headers,
      });
    }

    if (mode === "broker") {
      const broker = validateBrokerCode(sp.get("broker") ?? sp.get("code"));
      const period = validateChoice(sp.get("period"), ALLOWED_PERIODS, "period", "1w");
      const { from, to } = validateDateRange(sp.get("from"), sp.get("to"));
      const limit = validateLimit(sp.get("limit"), 25, 1, 100);
      const scan = validateLimit(sp.get("scan"), 25, 10, 60);

      const queryParams = {
        mode: "broker",
        broker,
        period: from || to ? null : period,
        from,
        to,
        investor,
        flow,
        limit: String(limit),
        scan: String(scan),
        source,
        refresh: refresh ? "1" : undefined,
      };
      const result = await executeIdxGatewayRequest({
        endpoint: "broksum",
        queryParams,
        forceRefresh: refresh,
        clientKey: getClientKey(req.headers),
        requestHeaders: req.headers,
        timeoutMs: 25_000,
        directFallback: () =>
          executeDirectIdxFallback({
            endpoint: "broksum",
            queryParams,
          }),
      });

      return NextResponse.json(result.body, {
        status: result.status,
        headers: result.headers,
      });
    }

    if (mode !== "ticker") {
      throw new IdxGatewayValidationError("Parameter mode harus 'ticker', 'broker', atau 'brokers'.");
    }

    const ticker = validateIdxTicker(sp.get("ticker"));
    const period = sp.get("period")
      ? validateChoice(sp.get("period"), ALLOWED_PERIODS, "period", "1d")
      : null;
    const date = validateIsoDate(sp.get("date"), "date");
    const { from, to } = validateDateRange(sp.get("from"), sp.get("to"));
    const board = validateChoice(sp.get("board"), ALLOWED_BOARDS, "board", "all");
    const bandar = sp.get("bandar") === "0" || sp.get("bandar") === "false" ? "0" : "1";

    const queryParams = {
      mode: "ticker",
      ticker,
      period: from || to || date ? null : period,
      date,
      from,
      to,
      investor,
      flow,
      board,
      source,
      bandar,
      refresh: refresh ? "1" : undefined,
    };
    const result = await executeIdxGatewayRequest({
      endpoint: "broksum",
      ticker,
      queryParams,
      forceRefresh: refresh,
      clientKey: getClientKey(req.headers),
      requestHeaders: req.headers,
      timeoutMs: 25_000,
      directFallback: () =>
        executeDirectIdxFallback({
          endpoint: "broksum",
          ticker,
          queryParams,
        }),
    });

    return NextResponse.json(result.body, {
      status: result.status,
      headers: result.headers,
    });
  } catch (err) {
    if (err instanceof IdxGatewayValidationError) {
      return NextResponse.json(
        { error: "validation_error", message: err.message },
        { status: err.status }
      );
    }
    return NextResponse.json(
      { error: "internal_error", message: "Gagal memproses permintaan /api/idx/broksum." },
      { status: 500 }
    );
  }
}
