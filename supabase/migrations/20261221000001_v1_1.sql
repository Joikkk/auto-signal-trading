-- ============================================================================
-- Auto-Signal Trading — v1.1 Incremental Migration (docs/PLAN_V1.1.md §11)
-- Safe & idempotent: adds new columns/tables without modifying legacy migrations.
-- ============================================================================

-- M1, M3, D1: candle-based forward test tracking, R_plan, MAE, and benchmark alpha
alter table public.signal_performance
  add column if not exists last_eval_candle_ts timestamptz,
  add column if not exists r_plan numeric,
  add column if not exists lowest_r_reached numeric default 0,
  add column if not exists benchmark_return_pct numeric,
  add column if not exists alpha_pct numeric;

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

-- B2, B8, L5: context_available, liquidity tier, and optional meta_prob
alter table public.signals
  add column if not exists context_available boolean not null default true,
  add column if not exists tier text not null default 'signal'
    check (tier in ('signal', 'watchlist')),
  add column if not exists meta_prob numeric;

-- B7: one signal per (asset_id, strategy_type, direction, candle_time).
-- If legacy duplicates block creation, turn into a partial index: "where created_at >= '2026-12-21'".
create unique index if not exists signals_one_per_candle
  on public.signals (asset_id, strategy_type, direction, candle_time);

create or replace function public.prevent_signal_plan_update()
returns trigger
language plpgsql
as $$
begin
  if (new.signal_close_price, new.entry_min, new.entry_max, new.stop_loss,
      new.tp1, new.tp2, new.tp3, new.initial_rr, new.confidence_score,
      new.tech_score, new.context_score, new.context_available,
      new.tier, new.meta_prob,
      new.candle_time, new.strategy_version)
     is distinct from
     (old.signal_close_price, old.entry_min, old.entry_max, old.stop_loss,
      old.tp1, old.tp2, old.tp3, old.initial_rr, old.confidence_score,
      old.tech_score, old.context_score, old.context_available,
      old.tier, old.meta_prob,
      old.candle_time, old.strategy_version) then
    raise exception 'Trade plan sinyal bersifat immutable dan tidak boleh diubah';
  end if;
  return new;
end;
$$;

-- D2: per-(market, strategy_type, direction) kill switch controlled by engine + admin unpause
create table if not exists public.strategy_controls (
  market text not null check (market in ('crypto', 'idx')),
  strategy_type text not null check (strategy_type in ('scalping', 'intraday', 'breakout', 'swing')),
  direction text not null check (direction in ('LONG', 'SHORT')),
  is_paused boolean not null default false,
  paused_reason text,
  paused_at timestamptz,
  updated_at timestamptz not null default now(),
  primary key (market, strategy_type, direction)
);

alter table public.strategy_controls enable row level security;
drop policy if exists "strategy_controls_read" on public.strategy_controls;
create policy "strategy_controls_read"
  on public.strategy_controls for select to authenticated using (true);
drop policy if exists "strategy_controls_admin_write" on public.strategy_controls;
create policy "strategy_controls_admin_write"
  on public.strategy_controls for all to authenticated
  using (public.is_admin())
  with check (public.is_admin());

-- E4: empirical score-to-probability calibration table (read authenticated, write engine/service_role only)
create table if not exists public.score_calibration (
  market text not null,
  strategy_type text not null,
  strategy_version text not null,
  score_low numeric not null,
  score_high numeric not null,
  n int not null,
  tp1_first_rate numeric,
  expectancy_r numeric,
  computed_at timestamptz not null default now(),
  primary key (market, strategy_type, strategy_version, score_low)
);

alter table public.score_calibration enable row level security;
drop policy if exists "score_calibration_read" on public.score_calibration;
create policy "score_calibration_read"
  on public.score_calibration for select to authenticated using (true);

