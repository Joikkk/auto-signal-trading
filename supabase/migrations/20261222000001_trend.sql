-- ============================================================================
-- Auto-Signal Trading — Trend-following forward test (trend-0.1)
-- Safe & idempotent. Adds strategy types trend_1d / trend_4h, outcome TRAIL (exit by trailing stop)
-- and the trailing-stop state columns on signal_performance. Legacy migrations are not modified.
-- Run once in Supabase Dashboard -> SQL Editor (paste the whole file, Run).
-- ============================================================================

-- 1. Allow the new strategy types (drop the old inline CHECK constraints by definition, re-add)
do $$
declare
  r record;
begin
  for r in
    select c.conrelid::regclass::text as tbl, c.conname
    from pg_constraint c
    where c.contype = 'c'
      and c.conrelid in ('public.signals'::regclass, 'public.user_alert_rules'::regclass, 'public.strategy_controls'::regclass)
      and pg_get_constraintdef(c.oid) ilike '%strategy_type%'
  loop
    execute format('alter table %s drop constraint %I', r.tbl, r.conname);
  end loop;

  for r in
    select c.conname
    from pg_constraint c
    where c.contype = 'c'
      and c.conrelid = 'public.signal_performance'::regclass
      and pg_get_constraintdef(c.oid) ilike '%outcome%'
  loop
    execute format('alter table public.signal_performance drop constraint %I', r.conname);
  end loop;
end $$;

alter table public.signals
  add constraint signals_strategy_type_check
  check (strategy_type in ('scalping', 'intraday', 'breakout', 'swing', 'trend_1d', 'trend_4h'));

alter table public.user_alert_rules
  add constraint user_alert_rules_strategy_type_check
  check (strategy_type in ('scalping', 'intraday', 'breakout', 'swing', 'trend_1d', 'trend_4h'));

alter table public.strategy_controls
  add constraint strategy_controls_strategy_type_check
  check (strategy_type in ('scalping', 'intraday', 'breakout', 'swing', 'trend_1d', 'trend_4h'));

alter table public.signal_performance
  add constraint signal_performance_outcome_check
  check (outcome in ('PENDING', 'OPEN', 'NO_FILL', 'SL', 'TP1_BE', 'TP2_BE', 'TP3', 'TIMEOUT', 'TRAIL'));

-- 2. Trailing-stop state (only used by trend_* signals; NULL for everything else)
alter table public.signal_performance
  add column if not exists trail_stop numeric,
  add column if not exists trail_best numeric,
  add column if not exists exit_price numeric;
