import { NextRequest, NextResponse } from "next/server";
import { executeDirectIdxFallback } from "@/lib/idx-direct-providers";
import {
  ALLOWED_PROVIDERS,
  ALLOWED_SCREEN_PRESETS,
  IdxGatewayValidationError,
  executeIdxGatewayRequest,
  getClientKey,
  validateChoice,
  validateFilterDsl,
  validateLimit,
} from "@/lib/idx-gateway";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const ALLOWED_SORTS = new Set([
  "pe", "pb", "ps", "peg", "div", "roe", "roa", "mcap", "vol", "price",
  "chg", "range", "ret1w", "ret1m", "ret3m", "ret6m", "retytd", "ret1y",
  "rev_g", "eps_g", "de", "opm", "npm",
]);

export async function GET(req: NextRequest): Promise<NextResponse> {
  try {
    const sp = req.nextUrl.searchParams;
    const preset = validateChoice(sp.get("preset"), ALLOWED_SCREEN_PRESETS, "preset", null);
    const filter = validateFilterDsl(sp.get("filter"));
    const sort = validateChoice(sp.get("sort"), ALLOWED_SORTS, "sort", null);
    const limit = validateLimit(sp.get("limit"), 25, 1, 100);
    const provider = validateChoice(sp.get("provider"), ALLOWED_PROVIDERS, "provider", "auto");
    const asc = sp.get("asc") === "1" || sp.get("asc") === "true";
    const fundamentals = sp.get("fundamentals") === "1" || sp.get("fundamentals") === "true";
    const returns = sp.get("returns") === "1" || sp.get("returns") === "true";
    const refresh = sp.get("refresh") === "1" || sp.get("refresh") === "true";

    const queryParams = {
      preset,
      filter,
      sort,
      asc: asc ? "1" : undefined,
      limit: String(limit),
      fundamentals: fundamentals ? "1" : undefined,
      returns: returns ? "1" : undefined,
      provider,
      refresh: refresh ? "1" : undefined,
    };
    const result = await executeIdxGatewayRequest({
      endpoint: "screener",
      queryParams,
      forceRefresh: refresh,
      clientKey: getClientKey(req.headers),
      requestHeaders: req.headers,
      timeoutMs: 35_000,
      directFallback: () =>
        executeDirectIdxFallback({
          endpoint: "screener",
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
      { error: "internal_error", message: "Gagal memproses permintaan /api/idx/screener." },
      { status: 500 }
    );
  }
}
