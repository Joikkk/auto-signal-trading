-- ============================================================================
-- Auto-Signal Trading — v1.1 Incremental Migration (docs/PLAN_V1.1.md §11)
-- Safe & idempotent: adds new columns/tables without modifying legacy migrations.
-- ============================================================================

-- M1 & M3: candle-based forward test tracking, R_plan, and MAE
alter table public.signal_performance
  add column if not exists last_eval_candle_ts timestamptz,
  add column if not exists r_plan numeric,
  add column if not exists lowest_r_reached numeric default 0;

-- M5: random entry baseline metrics (read authenticated, write engine/service_role only)
create table if not exists public.research_baselines (
  market text not null,
  strategy_type text not null,
  strategy_version text not null,
  n int not null,
  tp1_first_rate numeric,
  expectancy_r numeric,
  profit_factor numeric,
  computed_at timestamptz not null default now(),
  primary key (market, strategy_type, strategy_version)
);

alter table public.research_baselines enable row level security;
drop policy if exists "research_baselines_read" on public.research_baselines;
create policy "research_baselines_read"
  on public.research_baselines for select to authenticated using (true);
