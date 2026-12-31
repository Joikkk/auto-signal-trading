-- ============================================================================
-- Auto-Signal Trading — IDX Sidecar Snapshot + On-Demand Relay Bridge
-- Connects Vercel (`/api/idx/*`) to local Docker `idx-sidecar` (with Stockbit)
-- securely via Supabase WITHOUT port forwarding, ngrok, or exposing credentials.
-- Safe & idempotent. Zero impact on Crypto tables.
-- Run once in Supabase Dashboard -> SQL Editor.
-- ============================================================================

-- 1) Ensure snapshot mirror table exists (and supports `compare` endpoint)
create table if not exists public.idx_sidecar_snapshots (
  cache_key text primary key,
  endpoint text not null,
  ticker text check (ticker is null or ticker ~ '^[A-Z]{4}$'),
  source_provider text not null default 'unknown',
  as_of text not null,
  payload_json jsonb not null default '{}'::jsonb,
  ttl_seconds int not null default 900 check (ttl_seconds > 0),
  stale boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.idx_sidecar_snapshots
  drop constraint if exists idx_sidecar_snapshots_endpoint_check;

alter table public.idx_sidecar_snapshots
  add constraint idx_sidecar_snapshots_endpoint_check
  check (endpoint in ('screener', 'bandar', 'fundamentals', 'broksum', 'ownership', 'compare'));

create index if not exists idx_sidecar_snapshots_ep_ticker
  on public.idx_sidecar_snapshots (endpoint, ticker, updated_at desc);

alter table public.idx_sidecar_snapshots enable row level security;

drop policy if exists "idx_sidecar_snapshots_read" on public.idx_sidecar_snapshots;
create policy "idx_sidecar_snapshots_read"
  on public.idx_sidecar_snapshots for select to authenticated using (true);

grant select on table public.idx_sidecar_snapshots to authenticated;
grant all on table public.idx_sidecar_snapshots to service_role;

-- 2) Ephemeral on-demand RPC queue (Vercel -> local `idx-sidecar` -> Vercel)
create table if not exists public.idx_sidecar_requests (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid(),
  endpoint text not null check (endpoint in ('screener', 'bandar', 'fundamentals', 'broksum', 'ownership', 'compare')),
  query_params jsonb not null default '{}'::jsonb,
  status text not null default 'pending' check (status in ('pending', 'processing', 'completed', 'error')),
  response_json jsonb,
  error_message text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_sidecar_requests_pending
  on public.idx_sidecar_requests (status, created_at asc);

alter table public.idx_sidecar_requests enable row level security;

drop policy if exists "idx_sidecar_requests_insert_own" on public.idx_sidecar_requests;
create policy "idx_sidecar_requests_insert_own"
  on public.idx_sidecar_requests for insert to authenticated
  with check (auth.uid() = user_id);

drop policy if exists "idx_sidecar_requests_select_own" on public.idx_sidecar_requests;
create policy "idx_sidecar_requests_select_own"
  on public.idx_sidecar_requests for select to authenticated
  using (auth.uid() = user_id);

grant insert, select on table public.idx_sidecar_requests to authenticated;
grant all on table public.idx_sidecar_requests to service_role;
