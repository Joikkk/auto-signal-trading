import type { SupabaseClient } from "@supabase/supabase-js";

export const RUNNING_TRADE_STATUSES = ["OPEN", "HIT_TP1", "HIT_TP2"] as const;

/**
 * Fetches asset_ids that the current user already has an open/running trade on.
 * Used to badge assets and prevent accidental duplicate entries across strategies.
 */
export async function fetchRunningAssetIds(
  supabase: SupabaseClient
): Promise<Set<string>> {
  const { data: sessionData } = await supabase.auth.getSession();
  const uid = sessionData.session?.user?.id;
  if (!uid) return new Set();

  const { data } = await supabase
    .from("active_trades")
    .select("asset_id")
    .eq("user_id", uid)
    .in("status", [...RUNNING_TRADE_STATUSES]);

  return new Set((data ?? []).map((r: { asset_id: string }) => r.asset_id));
}
