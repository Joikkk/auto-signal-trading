-- ============================================================================
-- Auto-Signal Trading — v1.1 Incremental Migration (docs/PLAN_V1.1.md §11)
-- Safe & idempotent: adds new columns/tables without modifying legacy migrations.
-- ============================================================================

-- M1 & M3: candle-based forward test tracking, R_plan, and MAE
alter table public.signal_performance
  add column if not exists last_eval_candle_ts timestamptz,
  add column if not exists r_plan numeric,
  add column if not exists lowest_r_reached numeric default 0;
