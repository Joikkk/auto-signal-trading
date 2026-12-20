-- ============================================================================
-- Auto-Signal Trading — v1.1 Incremental Migration (docs/PLAN_V1.1.md §11)
-- Safe & idempotent: adds new columns/tables without modifying legacy migrations.
-- ============================================================================

-- M1: track last closed candle evaluated in shadow forward-test
alter table public.signal_performance
  add column if not exists last_eval_candle_ts timestamptz;
