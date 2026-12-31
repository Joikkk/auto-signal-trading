import { NextRequest, NextResponse } from "next/server";
import { executeDirectIdxFallback } from "@/lib/idx-direct-providers";
import {
  IdxGatewayValidationError,
  executeIdxGatewayRequest,
  getClientKey,
  validateTickerList,
} from "@/lib/idx-gateway";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest): Promise<NextResponse> {
  try {
    const sp = req.nextUrl.searchParams;
    const tickers = validateTickerList(sp.get("tickers") ?? sp.get("symbols"), 2, 10);
    const broksum = sp.get("broksum") === "0" || sp.get("broksum") === "false" ? "0" : "1";
    const actions = sp.get("actions") === "0" || sp.get("actions") === "false" ? "0" : "1";
    const news = sp.get("news") === "0" || sp.get("news") === "false" ? "0" : "1";
    const refresh = sp.get("refresh") === "1" || sp.get("refresh") === "true";

    const queryParams = {
      tickers: tickers.join(","),
      broksum,
      actions,
      news,
      refresh: refresh ? "1" : undefined,
    };

    const result = await executeIdxGatewayRequest({
      endpoint: "compare",
      queryParams,
      forceRefresh: refresh,
      clientKey: getClientKey(req.headers),
      requestHeaders: req.headers,
      timeoutMs: 40_000,
      directFallback: () =>
        executeDirectIdxFallback({
          endpoint: "compare",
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
        { error: "validation_error", error_kind: "validation_error", message: err.message },
        { status: err.status }
      );
    }
    return NextResponse.json(
      { error: "internal_error", error_kind: "upstream_error", message: "Gagal memproses permintaan /api/idx/compare." },
      { status: 500 }
    );
  }
}
