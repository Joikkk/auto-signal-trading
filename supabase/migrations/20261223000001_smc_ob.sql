-- ============================================================================
-- Auto-Signal Trading — SMC Order Block + Engulfing/CHoCH (smc-ob-0.1)
-- Safe & idempotent. Never modifies legacy migrations.
-- 1) Creates lightweight `public.ob_watchlist` table for 3-Stage Pipeline:
--      - Stage 1 (WATCHLIST)        : stored in DB, NOT shown in UI
--      - Stage 2 (PREPARE_FOR_ENTRY): shown in Web UI for manual monitoring
--      - Stage 3 (SIGNAL_ENTRY)     : published into `public.signals`
-- 2) Allows strategy_type = 'smc_ob' in signals / user_alert_rules / strategy_controls.
-- Run once in Supabase Dashboard -> SQL Editor.
-- ============================================================================

create table if not exists public.ob_watchlist (
  zone_key text primary key,
  symbol text not null,
  tf_pair text not null check (tf_pair in ('D1_H1', 'H4_M15', 'H1_M5')),
  direction text not null check (direction in ('BULLISH', 'BEARISH')),
  htf_ob_high numeric not null,
  htf_ob_low numeric not null,
  htf_bos_swing numeric not null,
  ema21_flag text not null check (ema21_flag in ('NORMAL', 'CAUTION')),
  status text not null default 'WATCHLIST' check (status in ('WATCHLIST', 'PREPARE_FOR_ENTRY', 'SIGNAL_ENTRY')),
  entry_count int not null default 0,
  htf_ob_ts_ms bigint not null default 0,
  htf_bos_ts_ms bigint not null default 0,
  refined_ob_high numeric,
  refined_ob_low numeric,
  refined_source text check (refined_source in ('LTF_OB', 'HTF_MID_50')),
  last_price numeric,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_ob_watchlist_status on public.ob_watchlist (status, updated_at desc);
create index if not exists idx_ob_watchlist_symbol_tf on public.ob_watchlist (symbol, tf_pair);

alter table public.ob_watchlist enable row level security;
drop policy if exists "ob_watchlist_read" on public.ob_watchlist;
create policy "ob_watchlist_read"
  on public.ob_watchlist for select to authenticated using (true);

-- Allow strategy_type = 'smc_ob' alongside all existing strategies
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
