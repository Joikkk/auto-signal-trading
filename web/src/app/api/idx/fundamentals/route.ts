import { NextRequest, NextResponse } from "next/server";
import {
  ALLOWED_PROVIDERS,
  IdxGatewayValidationError,
  executeIdxGatewayRequest,
  getClientKey,
  validateChoice,
  validateIdxTicker,
} from "@/lib/idx-gateway";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest): Promise<NextResponse> {
  try {
    const sp = req.nextUrl.searchParams;
    const ticker = validateIdxTicker(sp.get("ticker"));
    const provider = validateChoice(sp.get("provider"), ALLOWED_PROVIDERS, "provider", "auto");
    const technical = sp.get("technical") === "0" || sp.get("technical") === "false" ? "0" : "1";
    const actions = sp.get("actions") === "0" || sp.get("actions") === "false" ? "0" : "1";
    const news = sp.get("news") === "0" || sp.get("news") === "false" ? "0" : "1";
    const refresh = sp.get("refresh") === "1" || sp.get("refresh") === "true";

    const result = await executeIdxGatewayRequest({
      endpoint: "fundamentals",
      ticker,
      queryParams: {
        ticker,
        provider,
        technical,
        actions,
        news,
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
      { error: "internal_error", message: "Gagal memproses permintaan /api/idx/fundamentals." },
      { status: 500 }
    );
  }
}
