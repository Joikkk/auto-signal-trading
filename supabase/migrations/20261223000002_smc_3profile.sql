-- ============================================================================
-- Auto-Signal Trading — 3-Profile SMC Track B Live Monitor & Forward-Test
-- Profiles: PIVOT_50_BEP (V1_Pivot), LUX_100_OFF (V2_LuxAlgo), LUX_50_BEP (V2_LuxAlgo)
-- Safe & idempotent. Never modifies legacy migrations.
-- 1) Creates `public.smc_watchlist` for 3-Stage Pipeline (D1_H1 & H4_M15 only,
--    EMA 21 NORMAL hard filter, dual engine V1_Pivot | V2_LuxAlgo).
-- 2) Adds 'BEP' to `signal_performance.outcome` check constraint for BEP (+1.5R) exits.
-- 3) Ensures 'smc_ob' is allowed in `strategy_type` constraints.
-- Run once in Supabase Dashboard -> SQL Editor.
-- ============================================================================

create table if not exists public.smc_watchlist (
  zone_key text primary key,
  symbol text not null,
  tf_pair text not null check (tf_pair in ('D1_H1', 'H4_M15')),
  engine text not null check (engine in ('V1_Pivot', 'V2_LuxAlgo')),
  direction text not null check (direction in ('BULLISH', 'BEARISH')),
  htf_ob_high numeric not null,
  htf_ob_low numeric not null,
  htf_bos_swing numeric not null,
  entry_count int not null default 0,
  status text not null default 'WATCHLIST' check (status in ('WATCHLIST', 'PREPARE_FOR_ENTRY', 'SIGNAL_ENTRY')),
  htf_ob_ts_ms bigint not null default 0,
  htf_bos_ts_ms bigint not null default 0,
  refined_ob_high numeric,
  refined_ob_low numeric,
  refined_source text check (refined_source in ('LTF_OB', 'HTF_MID_50')),
  last_price numeric,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_smc_watchlist_status on public.smc_watchlist (status, updated_at desc);
create index if not exists idx_smc_watchlist_symbol_tf on public.smc_watchlist (symbol, tf_pair, engine);

alter table public.smc_watchlist enable row level security;
drop policy if exists "smc_watchlist_read" on public.smc_watchlist;
create policy "smc_watchlist_read"
  on public.smc_watchlist for select to authenticated using (true);

grant select on table public.smc_watchlist to authenticated;
grant all on table public.smc_watchlist to service_role;
grant select on table public.ob_watchlist to authenticated;
grant all on table public.ob_watchlist to service_role;

-- Add 'BEP' to signal_performance.outcome check constraint (keeping all existing outcomes)
do $$
declare
  r record;
begin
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

alter table public.signal_performance
  add constraint signal_performance_outcome_check
  check (outcome in ('PENDING', 'OPEN', 'NO_FILL', 'SL', 'BEP', 'TP1_BE', 'TP2_BE', 'TP3', 'TIMEOUT', 'TRAIL'));

-- Ensure strategy_type = 'smc_ob' is allowed (idempotent if 20261223000001_smc_ob.sql wasn't run)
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
end $$;

alter table public.signals
  add constraint signals_strategy_type_check
  check (strategy_type in ('scalping', 'intraday', 'breakout', 'swing', 'trend_1d', 'trend_4h', 'smc_ob'));

alter table public.user_alert_rules
  add constraint user_alert_rules_strategy_type_check
  check (strategy_type in ('scalping', 'intraday', 'breakout', 'swing', 'trend_1d', 'trend_4h', 'smc_ob'));

alter table public.strategy_controls
  add constraint strategy_controls_strategy_type_check
  check (strategy_type in ('scalping', 'intraday', 'breakout', 'swing', 'trend_1d', 'trend_4h', 'smc_ob'));
