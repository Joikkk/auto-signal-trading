-- ============================================================================
-- Auto-Signal Trading — Deterministic OB Radar & Screener (No Auto-Trade / No Calls)
-- Safe & idempotent. Creates `public.ob_radar_items` for independent 2H/H4/D1
-- Order Block Radar grouping, 3-source OB scoring (X/3), 2-stage bounce states
-- (IN_RANGE / BOUNCE / BOUNCE_WITH_CHOCH / BROKEN + Breaker flag), and full
-- indicator checklist (EMA 21/50/200, Ichimoku, ADX +DI/-DI, Stoch RSI).
-- Run once in Supabase Dashboard -> SQL Editor.
-- ============================================================================

create table if not exists public.ob_radar_items (
  radar_key text primary key,
  ob_id text not null,
  symbol text not null,
  tf_group text not null check (tf_group in ('2H', 'H4', 'D1')),
  htf text not null check (htf in ('2h', '4h', '1d')),
  ltf text not null check (ltf in ('15m', '1h')),
  direction text not null check (direction in ('BULLISH', 'BEARISH')),
  ob_score int not null check (ob_score between 1 and 3),
  sources_hit jsonb not null default '[]'::jsonb,
  reaction_state text not null check (reaction_state in ('IN_RANGE', 'BOUNCE', 'BOUNCE_WITH_CHOCH', 'BROKEN')),
  is_breaker boolean not null default false,
  ob_low numeric not null,
  ob_high numeric not null,
  origin_ts_ms bigint not null default 0,
  last_price numeric,
  htf_atr numeric,
  ltf_atr numeric,
  bounce_atr_dist numeric,
  choch_level numeric,
  choch_ts_ms bigint,
  choch_atr_dist numeric,
  trend_label text not null check (trend_label in ('UP', 'DOWN', 'SIDEWAYS')),
  ema_21 numeric,
  ema_50 numeric,
  ema_200 numeric,
  ema_alignment text,
  adx numeric,
  plus_di numeric,
  minus_di numeric,
  adx_regime text,
  ichimoku_json jsonb not null default '{}'::jsonb,
  stoch_rsi_k numeric,
  stoch_rsi_d numeric,
  stoch_rsi_label text not null default 'NEUTRAL' check (stoch_rsi_label in ('OVERSOLD', 'OVERBOUGHT', 'NEUTRAL')),
  context_hint text not null default '',
  checklist_json jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_ob_radar_group_state
  on public.ob_radar_items (tf_group, reaction_state, ob_score desc, updated_at desc);

create index if not exists idx_ob_radar_symbol_group
  on public.ob_radar_items (symbol, tf_group);

alter table public.ob_radar_items enable row level security;

drop policy if exists "ob_radar_items_read" on public.ob_radar_items;
create policy "ob_radar_items_read"
  on public.ob_radar_items for select to authenticated using (true);

grant select on table public.ob_radar_items to authenticated;
grant all on table public.ob_radar_items to service_role;
