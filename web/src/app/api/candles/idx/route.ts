// Compatibility alias for existing callers hitting `/api/candles/idx?symbol=...&tf=...`
export { GET } from "@/app/api/idx/history/route";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
