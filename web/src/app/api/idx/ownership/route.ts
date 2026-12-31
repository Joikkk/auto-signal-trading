import { NextRequest, NextResponse } from "next/server";
import {
  IdxGatewayValidationError,
  executeIdxGatewayRequest,
  getClientKey,
  validateIdxTicker,
  validateIsoDate,
} from "@/lib/idx-gateway";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest): Promise<NextResponse> {
  try {
    const sp = req.nextUrl.searchParams;
    const ticker = validateIdxTicker(sp.get("ticker"));
    const asOf = validateIsoDate(sp.get("as_of"), "as_of");
    const composition =
      sp.get("composition") === "0" || sp.get("composition") === "false" ? "0" : "1";
    const institutions =
      sp.get("institutions") === "0" || sp.get("institutions") === "false" ? "0" : "1";
    const refresh = sp.get("refresh") === "1" || sp.get("refresh") === "true";

    const result = await executeIdxGatewayRequest({
      endpoint: "ownership",
      ticker,
      queryParams: {
        ticker,
        as_of: asOf,
        composition,
        institutions,
        refresh: refresh ? "1" : undefined,
      },
      forceRefresh: refresh,
      clientKey: getClientKey(req.headers),
      requestHeaders: req.headers,
      timeoutMs: 30_000,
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
      { error: "internal_error", message: "Gagal memproses permintaan /api/idx/ownership." },
      { status: 500 }
    );
  }
}
