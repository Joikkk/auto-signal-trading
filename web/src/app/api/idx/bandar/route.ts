import { NextRequest, NextResponse } from "next/server";
import { executeDirectIdxFallback } from "@/lib/idx-direct-providers";
import {
  ALLOWED_BANDAR_PRESETS,
  ALLOWED_BOARDS,
  ALLOWED_INVESTORS,
  ALLOWED_PERIODS,
  ALLOWED_SOURCES,
  ALLOWED_TOPS,
  IdxGatewayValidationError,
  executeIdxGatewayRequest,
  getClientKey,
  validateChoice,
  validateDateRange,
  validateFilterDsl,
  validateIdxTicker,
  validateIsoDate,
  validateLimit,
} from "@/lib/idx-gateway";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const ALLOWED_BANDAR_SORTS = new Set([
  "acc", "net", "lots", "fnet", "fpct", "gain", "chg", "turnover", "conc", "price",
]);

export async function GET(req: NextRequest): Promise<NextResponse> {
  try {
    const sp = req.nextUrl.searchParams;
    const rawTicker = sp.get("ticker");
    const ticker = rawTicker && rawTicker.trim() ? validateIdxTicker(rawTicker) : null;
    const period = validateChoice(sp.get("period"), ALLOWED_PERIODS, "period", "1w");
    const top = validateChoice(sp.get("top"), ALLOWED_TOPS, "top", "5");
    const source = validateChoice(sp.get("source"), ALLOWED_SOURCES, "source", "auto");
    const refresh = sp.get("refresh") === "1" || sp.get("refresh") === "true";

    if (ticker) {
      const date = validateIsoDate(sp.get("date"), "date");
      const { from, to } = validateDateRange(sp.get("from"), sp.get("to"));
      const investor = validateChoice(sp.get("investor"), ALLOWED_INVESTORS, "investor", "all");
      const board = validateChoice(sp.get("board"), ALLOWED_BOARDS, "board", "all");

      const queryParams = {
        ticker,
        period,
        date,
        from,
        to,
        top,
        investor,
        board,
        source,
        refresh: refresh ? "1" : undefined,
      };
      const result = await executeIdxGatewayRequest({
        endpoint: "bandar",
        ticker,
        queryParams,
        forceRefresh: refresh,
        clientKey: getClientKey(req.headers),
        requestHeaders: req.headers,
        directFallback: () =>
          executeDirectIdxFallback({
            endpoint: "bandar",
            ticker,
            queryParams,
          }),
      });

      return NextResponse.json(result.body, {
        status: result.status,
        headers: result.headers,
      });
    }

    // Market-wide bandarmology screen mode
    const preset = validateChoice(sp.get("preset"), ALLOWED_BANDAR_PRESETS, "preset", null);
    const filter = validateFilterDsl(sp.get("filter"));
    const sort = validateChoice(sp.get("sort"), ALLOWED_BANDAR_SORTS, "sort", null);
    const limit = validateLimit(sp.get("limit"), 25, 1, 100);

    const result = await executeIdxGatewayRequest({
      endpoint: "bandar",
      queryParams: {
        period,
        top,
        source,
        preset,
        filter,
        sort,
        limit: String(limit),
        refresh: refresh ? "1" : undefined,
      },
      forceRefresh: refresh,
      clientKey: getClientKey(req.headers),
      requestHeaders: req.headers,
      timeoutMs: 45_000,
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
      { error: "internal_error", message: "Gagal memproses permintaan /api/idx/bandar." },
      { status: 500 }
    );
  }
}
