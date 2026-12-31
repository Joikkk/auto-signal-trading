import { NextRequest, NextResponse } from "next/server";
import {
  IdxHistoryValidationError,
  loadIdxHistoryCandles,
} from "@/lib/idx-candles";
import { IDX_DISCLAIMER } from "@/lib/idx-gateway";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest): Promise<NextResponse> {
  try {
    const sp = req.nextUrl.searchParams;
    const rawSymbol = sp.get("ticker") ?? sp.get("symbol");
    const rawTf = sp.get("tf") ?? sp.get("interval") ?? "1d";
    const refresh = sp.get("refresh") === "1" || sp.get("refresh") === "true";

    const data = await loadIdxHistoryCandles({
      symbol: rawSymbol,
      tf: rawTf,
      forceRefresh: refresh,
    });

    const status = data.candles.length > 0 ? 200 : 404;
    return NextResponse.json(
      {
        ...data,
        disclaimer: IDX_DISCLAIMER,
      },
      {
        status,
        headers: {
          "Cache-Control": data.candles.length > 0 ? "private, max-age=60" : "no-store",
          "X-IDX-Source": data.source_provider,
        },
      }
    );
  } catch (err) {
    if (err instanceof IdxHistoryValidationError) {
      return NextResponse.json(
        {
          error: "validation_error",
          message: err.message,
          supported_timeframes: err.supportedTimeframes,
          candles: [],
        },
        { status: err.status }
      );
    }
    return NextResponse.json(
      {
        error: "internal_error",
        message: "Gagal memuat candle saham IDX.",
        candles: [],
      },
      { status: 500 }
    );
  }
}
