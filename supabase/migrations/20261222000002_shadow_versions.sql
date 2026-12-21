-- ============================================================================
-- Auto-Signal Trading — Shadow versions (v1.1.0-dev.1 / dev.2 run inside the live engine)
-- One signal per (asset, strategy_type, direction, candle_time) PER strategy_version, so an older
-- rule set can record the same setup as the main version. Safe & idempotent.
-- Run once in Supabase Dashboard -> SQL Editor (paste the whole file, Run).
-- ============================================================================
drop index if exists public.signals_one_per_candle;
create unique index if not exists signals_one_per_candle
  on public.signals (asset_id, strategy_type, direction, candle_time, strategy_version);
