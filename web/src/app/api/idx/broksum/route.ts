import { NextRequest, NextResponse } from "next/server";
import {
  ALLOWED_BOARDS,
  ALLOWED_INVESTORS,
  ALLOWED_SOURCES,
  IdxGatewayValidationError,
  executeIdxGatewayRequest,
  getClientKey,
  validateChoice,
  validateDateRange,
  validateIdxTicker,
  validateIsoDate,
} from "@/lib/idx-gateway";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest): Promise<NextResponse> {
  try {
    const sp = req.nextUrl.searchParams;
    const ticker = validateIdxTicker(sp.get("ticker"));
    const date = validateIsoDate(sp.get("date"), "date");
    const { from, to } = validateDateRange(sp.get("from"), sp.get("to"));
    const investor = validateChoice(sp.get("investor"), ALLOWED_INVESTORS, "investor", "all");
    const board = validateChoice(sp.get("board"), ALLOWED_BOARDS, "board", "all");
    const source = validateChoice(sp.get("source"), ALLOWED_SOURCES, "source", "auto");
    const refresh = sp.get("refresh") === "1" || sp.get("refresh") === "true";

    const result = await executeIdxGatewayRequest({
      endpoint: "broksum",
      ticker,
      queryParams: {
        ticker,
        date,
        from,
        to,
        investor,
        board,
        source,
        refresh: refresh ? "1" : undefined,
      },
      forceRefresh: refresh,
      clientKey: getClientKey(req.headers),
      requestHeaders: req.headers,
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
