-- ============================================================================
-- Auto-Signal Trading (Saham IDX & Kripto) — Initial Schema (PRD v1.1 Sec 8.2)
-- Run in Supabase SQL Editor or via `supabase db push`.
-- ============================================================================

-- 0. Admin (akun yang boleh mengubah data global: override fundamental, ISSI/FCA, kalender bursa)
create table if not exists public.app_admins (
  user_id uuid primary key references auth.users(id) on delete cascade,
  created_at timestamptz not null default now()
);

create or replace function public.is_admin()
returns boolean
language sql stable security definer set search_path = public
as $$
  select exists (select 1 from public.app_admins where user_id = auth.uid());
$$;

-- 1. Master Aset (Shared Global)
create table if not exists public.assets (
  id uuid primary key default gen_random_uuid(),
  market text not null check (market in ('crypto', 'idx')),
  instrument_type text not null check (instrument_type in ('perp', 'stock')),
  symbol text not null,                  -- contoh: 'BTCUSDT', 'BBCA.JK'
  base_code text not null,               -- contoh: 'BTC', 'BBCA'
  display_name text not null,
  sector text,
  tick_size numeric,                     -- kripto: dari exchangeInfo; idx: null (pakai fraksi BEI)
  is_active boolean not null default true,
  is_liquid boolean not null default false,
  is_syariah boolean not null default false, -- khusus IDX (ISSI)
  is_fca boolean not null default false,     -- khusus IDX (Pemantauan Khusus)
  avg_daily_value numeric,               -- USD (kripto) / IDR (IDX)
  last_price numeric,
  price_change_24h_pct numeric,
  sparkline_24h jsonb,                   -- array 24 angka ringan untuk tabel Top 50
  last_price_at timestamptz,
  updated_at timestamptz not null default now(),
  unique (market, instrument_type, symbol)
);
create index if not exists idx_assets_market_liquid on public.assets (market, is_liquid, is_active);

-- 2. Fundamental Saham IDX (Shared Global; hasil merge oleh Local Runner: override manual > auto-fetch)
create table if not exists public.idx_fundamentals (
  asset_id uuid primary key references public.assets(id) on delete cascade,
  per numeric,
  pbv numeric,
  roe_pct numeric,
  der numeric,
  npm_pct numeric,
  eps_growth_yoy_pct numeric,
  revenue_growth_yoy_pct numeric,
  dividend_yield_pct numeric,
  market_cap_idr numeric,
  fundamental_score numeric,
  completeness_ratio numeric,            -- 0.0 - 1.0
  data_source text not null default 'auto_yfinance', -- 'auto_yfinance' | 'manual_csv' | 'manual_ui'
  fiscal_period text,                    -- contoh: '2026-Q3'
  updated_at timestamptz not null default now()
);

-- 2b. Override Fundamental Manual (Global, tulis hanya admin; tidak pernah ditimpa auto-fetch)
create table if not exists public.idx_fundamental_overrides (
  id uuid primary key default gen_random_uuid(),
  asset_id uuid not null references public.assets(id) on delete cascade,
  fiscal_period text not null,
  per numeric,
  pbv numeric,
  roe_pct numeric,
  der numeric,
  npm_pct numeric,
  eps_growth_yoy_pct numeric,
  revenue_growth_yoy_pct numeric,
  dividend_yield_pct numeric,
  source text not null check (source in ('manual_csv', 'manual_ui')),
  uploaded_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  unique (asset_id, fiscal_period)
);

-- 2c. Daftar Referensi ISSI & FCA (Global, tulis hanya admin; runner menyalin ke flag di assets)
create table if not exists public.idx_reference_lists (
  list_type text not null check (list_type in ('ISSI', 'FCA')),
  base_code text not null,
  effective_date date not null,
  uploaded_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  primary key (list_type, base_code, effective_date)
);

-- 2d. Kalender Bursa (Global, tulis hanya admin). Cukup isi hari libur; Sabtu-Minggu otomatis bukan hari bursa
create table if not exists public.market_calendar (
  market text not null default 'idx' check (market in ('idx')),
  date date not null,
  is_trading_day boolean not null default false,
  note text,
  primary key (market, date)
);

-- 3. Snapshot Sentimen Kripto Terkini (Shared Global; riwayat disimpan lokal oleh Local Runner)
create table if not exists public.crypto_sentiments (
  asset_id uuid primary key references public.assets(id) on delete cascade,
  fear_greed_index int,                  -- global 0-100
  funding_rate numeric,
  open_interest_usd numeric,
  oi_change_24h_pct numeric,
  long_short_ratio numeric,
  taker_buy_sell_ratio numeric,
  sentiment_score numeric,
  updated_at timestamptz not null default now()
);

-- 4. Sinyal Trading Immutable (Shared Global)
create table if not exists public.signals (
  id uuid primary key default gen_random_uuid(),
  asset_id uuid not null references public.assets(id) on delete cascade,
  market text not null check (market in ('crypto', 'idx')),
  strategy_type text not null check (strategy_type in ('scalping', 'intraday', 'breakout', 'swing')),
  direction text not null check (direction in ('LONG', 'SHORT')),
  timeframe text not null,               -- exec TF: '5m' | '15m' | '1h' | '4h' | '1d'
  strategy_version text not null,
  is_delayed_beta boolean not null default false,

  -- Skor Deterministik (ketiga mode disimpan; papan memilih kolom sesuai mode)
  confidence_score numeric not null,     -- skor Mode Gabungan (default)
  tech_score numeric not null,           -- skor Mode Teknikal
  context_score numeric not null,        -- skor Mode Sentimen (crypto) / Fundamental (idx)

  -- IMMUTABLE Trade Plan (dijaga trigger di bawah)
  signal_close_price numeric not null,
  entry_min numeric not null,
  entry_max numeric not null,
  stop_loss numeric not null,
  tp1 numeric not null,
  tp2 numeric not null,
  tp3 numeric not null,
  initial_rr numeric not null,

  -- Status Kelayakan Entry (diupdate monitor HANYA saat status berubah)
  validity_status text not null default 'IDEAL'
    check (validity_status in ('IDEAL', 'LATE', 'MISSED', 'INVALIDATED', 'EXPIRED')),
  live_rr numeric,
  price_deviation_pct numeric default 0,
  status_changed_at timestamptz,
  candle_time timestamptz not null,
  data_delay_seconds int not null default 0,
  expires_at timestamptz not null,

  -- Transparansi & Chart Overlay
  rule_breakdown jsonb not null,
  chart_overlays jsonb not null,
  is_next_day_plan boolean not null default false,
  created_at timestamptz not null default now()
);
create index if not exists idx_signals_active_board
  on public.signals (market, validity_status, confidence_score desc, created_at desc);
create index if not exists idx_signals_asset_active
  on public.signals (asset_id, validity_status);
create index if not exists idx_signals_cooldown
  on public.signals (asset_id, strategy_type, direction, created_at desc);

-- Trigger: trade plan & skor sinyal tidak bisa diubah setelah insert
create or replace function public.prevent_signal_plan_update()
returns trigger
language plpgsql
as $$
begin
  if (new.signal_close_price, new.entry_min, new.entry_max, new.stop_loss,
      new.tp1, new.tp2, new.tp3, new.initial_rr, new.confidence_score,
      new.tech_score, new.context_score, new.candle_time, new.strategy_version)
     is distinct from
     (old.signal_close_price, old.entry_min, old.entry_max, old.stop_loss,
      old.tp1, old.tp2, old.tp3, old.initial_rr, old.confidence_score,
      old.tech_score, old.context_score, old.candle_time, old.strategy_version) then
    raise exception 'Trade plan sinyal bersifat immutable dan tidak boleh diubah';
  end if;
  return new;
end;
$$;

drop trigger if exists trg_signals_immutable on public.signals;
create trigger trg_signals_immutable
  before update on public.signals
  for each row execute function public.prevent_signal_plan_update();

-- 5. Forward-Test Performance Tracker (Shared Global)
create table if not exists public.signal_performance (
  signal_id uuid primary key references public.signals(id) on delete cascade,
  outcome text not null default 'PENDING'
    check (outcome in ('PENDING', 'OPEN', 'NO_FILL', 'SL', 'TP1_BE', 'TP2_BE', 'TP3', 'TIMEOUT')),
  filled_at timestamptz,
  fill_price numeric,
  tp1_hit_at timestamptz,
  tp2_hit_at timestamptz,
  tp3_hit_at timestamptz,
  exit_at timestamptz,
  max_hold_until timestamptz,
  highest_r_reached numeric default 0,
  gross_r numeric,
  fees_r numeric,
  realized_r numeric,
  resolved_at timestamptz,
  updated_at timestamptz not null default now()
);

-- 5b. Ringkasan Performa Bulanan (permanen; diisi sebelum sinyal lama dipangkas)
create table if not exists public.performance_summary (
  market text not null,
  strategy_type text not null,
  direction text not null,
  strategy_version text not null,
  period_month date not null,
  score_bucket text not null,
  n_signals int not null default 0,
  n_filled int not null default 0,
  n_wins int not null default 0,
  n_losses int not null default 0,
  sum_realized_r numeric not null default 0,
  gross_win_r numeric not null default 0,
  gross_loss_r numeric not null default 0,
  updated_at timestamptz not null default now(),
  primary key (market, strategy_type, direction, strategy_version, period_month, score_bucket)
);

-- 6. Active Trades Terkunci per User (Multi-Tenant Ready)
create table if not exists public.active_trades (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  signal_id uuid references public.signals(id) on delete set null,
  asset_id uuid not null references public.assets(id) on delete cascade,
  market text not null check (market in ('crypto', 'idx')),
  strategy_type text not null,
  direction text not null check (direction in ('LONG', 'SHORT')),

  actual_entry_price numeric not null,
  locked_sl numeric not null,
  locked_tp1 numeric not null,
  locked_tp2 numeric not null,
  locked_tp3 numeric not null,
  position_size numeric,
  leverage numeric not null default 1,
  liquidation_price numeric,

  status text not null default 'OPEN'
    check (status in ('OPEN', 'HIT_TP1', 'HIT_TP2', 'HIT_TP3', 'HIT_SL', 'CLOSED_MANUAL')),
  tp1_hit_at timestamptz,
  tp2_hit_at timestamptz,
  tp3_hit_at timestamptz,
  sl_hit_at timestamptz,
  has_reversal_warning boolean not null default false,
  reversal_note text,
  close_price numeric,
  realized_pnl_pct numeric,
  notes text,
  opened_at timestamptz not null default now(),
  closed_at timestamptz
);
create index if not exists idx_active_trades_user_status on public.active_trades (user_id, status);

-- 7. Watchlist, Preferensi, Alert Rules, Inbox & Log Notifikasi (User-Scoped)
create table if not exists public.user_watchlists (
  user_id uuid not null references auth.users(id) on delete cascade,
  asset_id uuid not null references public.assets(id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (user_id, asset_id)
);

create table if not exists public.user_preferences (
  user_id uuid primary key references auth.users(id) on delete cascade,
  timezone text not null default 'Asia/Jakarta',
  telegram_chat_id text,
  telegram_enabled boolean not null default false,
  telegram_min_score int not null default 75,
  telegram_max_per_hour int not null default 10,
  quiet_hours_start time default '23:00',
  quiet_hours_end time default '06:00',
  bypass_quiet_for_active_trades boolean not null default true,
  email_address text,
  email_idx_digest_enabled boolean not null default true,
  email_digest_time time default '18:00',
  idx_syariah_only_default boolean not null default false,
  updated_at timestamptz not null default now()
);

create table if not exists public.user_alert_rules (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  market text not null check (market in ('crypto', 'idx')),
  strategy_type text check (strategy_type in ('scalping', 'intraday', 'breakout', 'swing')),
  telegram_enabled boolean not null default true,
  telegram_min_score int not null default 75,
  unique nulls not distinct (user_id, market, strategy_type)
);

create table if not exists public.inbox_notifications (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  category text not null check (category in ('NEW_SIGNAL', 'ACTIVE_TRADE', 'DAILY_DIGEST', 'SYSTEM')),
  market text check (market in ('crypto', 'idx')),
  signal_id uuid references public.signals(id) on delete set null,
  active_trade_id uuid references public.active_trades(id) on delete set null,
  title text not null,
  body text not null,
  is_read boolean not null default false,
  created_at timestamptz not null default now()
);
create index if not exists idx_inbox_user_unread on public.inbox_notifications (user_id, is_read, created_at desc);

create table if not exists public.notification_log (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  channel text not null check (channel in ('telegram', 'email', 'inbox')),
  category text not null check (category in ('NEW_SIGNAL', 'ACTIVE_TRADE', 'DAILY_DIGEST', 'SYSTEM')),
  signal_id uuid references public.signals(id) on delete set null,
  active_trade_id uuid references public.active_trades(id) on delete set null,
  asset_id uuid references public.assets(id) on delete set null,
  strategy_type text,
  direction text,
  sent_at timestamptz not null default now()
);
create index if not exists idx_notif_log_cooldown on public.notification_log (user_id, asset_id, strategy_type, direction, sent_at desc);
create index if not exists idx_notif_log_hourly on public.notification_log (user_id, channel, sent_at desc);

-- 8. System Health / Heartbeat Local Runner
create table if not exists public.system_health (
  service_name text primary key,
  status text not null,
  meta jsonb,
  last_heartbeat_at timestamptz not null default now()
);

-- ============================================================================
-- 9. Row Level Security (RLS) Policies — PRD v1.1 Sec 8.3
-- ============================================================================

-- Global engine tables: SELECT authenticated; WRITE service_role only
alter table public.assets enable row level security;
create policy "assets_read" on public.assets for select to authenticated using (true);

alter table public.idx_fundamentals enable row level security;
create policy "idx_fundamentals_read" on public.idx_fundamentals for select to authenticated using (true);

alter table public.crypto_sentiments enable row level security;
create policy "crypto_sentiments_read" on public.crypto_sentiments for select to authenticated using (true);

alter table public.signals enable row level security;
create policy "signals_read" on public.signals for select to authenticated using (true);

alter table public.signal_performance enable row level security;
create policy "signal_performance_read" on public.signal_performance for select to authenticated using (true);

alter table public.performance_summary enable row level security;
create policy "performance_summary_read" on public.performance_summary for select to authenticated using (true);

alter table public.system_health enable row level security;
create policy "system_health_read" on public.system_health for select to authenticated using (true);

-- Admin-managed global tables: SELECT authenticated; WRITE admin only
alter table public.app_admins enable row level security;
create policy "app_admins_read" on public.app_admins for select to authenticated using (true);
create policy "app_admins_admin_write" on public.app_admins
  for all to authenticated using (public.is_admin()) with check (public.is_admin());

alter table public.idx_fundamental_overrides enable row level security;
create policy "overrides_read" on public.idx_fundamental_overrides for select to authenticated using (true);
create policy "overrides_admin_write" on public.idx_fundamental_overrides
  for all to authenticated using (public.is_admin()) with check (public.is_admin());

alter table public.idx_reference_lists enable row level security;
create policy "ref_lists_read" on public.idx_reference_lists for select to authenticated using (true);
create policy "ref_lists_admin_write" on public.idx_reference_lists
  for all to authenticated using (public.is_admin()) with check (public.is_admin());

alter table public.market_calendar enable row level security;
create policy "market_calendar_read" on public.market_calendar for select to authenticated using (true);
create policy "market_calendar_admin_write" on public.market_calendar
  for all to authenticated using (public.is_admin()) with check (public.is_admin());

-- User-scoped tables: owner only
alter table public.active_trades enable row level security;
create policy "trades_owner" on public.active_trades
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);

alter table public.user_watchlists enable row level security;
create policy "watchlists_owner" on public.user_watchlists
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);

alter table public.user_preferences enable row level security;
create policy "preferences_owner" on public.user_preferences
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);

alter table public.user_alert_rules enable row level security;
create policy "alert_rules_owner" on public.user_alert_rules
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);

alter table public.inbox_notifications enable row level security;
create policy "inbox_owner" on public.inbox_notifications
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);

alter table public.notification_log enable row level security;
create policy "notif_log_owner_read" on public.notification_log
  for select to authenticated using (auth.uid() = user_id);

-- Auto-create default user_preferences on signup
create or replace function public.handle_new_user()
returns trigger
language plpgsql security definer set search_path = public
as $$
begin
  insert into public.user_preferences (user_id, email_address)
  values (new.id, new.email)
  on conflict (user_id) do nothing;
  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- ============================================================================
-- 10. Explicit Grants (for Supabase projects with restricted default privileges)
-- ============================================================================
grant usage on schema public to authenticated, service_role;
grant all privileges on all tables in schema public to service_role;
grant all privileges on all sequences in schema public to service_role;
grant select on all tables in schema public to authenticated;
grant insert, update, delete on
  public.active_trades,
  public.user_watchlists,
  public.user_preferences,
  public.user_alert_rules,
  public.inbox_notifications,
  public.app_admins,
  public.idx_fundamental_overrides,
  public.idx_reference_lists,
  public.market_calendar
to authenticated;
grant usage, select on all sequences in schema public to authenticated;

-- ============================================================================
-- 11. Private Storage Bucket `ohlcv` (for IDX & fallback Crypto chart snapshots)
-- ============================================================================
insert into storage.buckets (id, name, public)
values ('ohlcv', 'ohlcv', false)
on conflict (id) do nothing;

create policy "ohlcv_authenticated_read"
  on storage.objects for select to authenticated
  using (bucket_id = 'ohlcv');

-- ============================================================================
-- 11. Supabase Realtime (ONLY critical tables to stay within 2M msg/mo Free tier)
-- ============================================================================
do $$
begin
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'signals'
  ) then
    alter publication supabase_realtime add table public.signals;
  end if;
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'active_trades'
  ) then
    alter publication supabase_realtime add table public.active_trades;
  end if;
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'inbox_notifications'
  ) then
    alter publication supabase_realtime add table public.inbox_notifications;
  end if;
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'system_health'
  ) then
    alter publication supabase_realtime add table public.system_health;
  end if;
end $$;
