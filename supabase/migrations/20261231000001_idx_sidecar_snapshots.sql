-- ============================================================================
-- Auto-Signal Trading — Isolated IDX Sidecar Snapshot Store (`fzn0x/idx`)
-- Safe & idempotent. Strictly scoped to Indonesian equities (BEI / IDX).
-- Zero impact on Crypto tables (`signals`, `ob_radar_items`, `smc_*`, etc.).
-- Run once in Supabase Dashboard -> SQL Editor.
-- ============================================================================

create table if not exists public.idx_sidecar_snapshots (
  cache_key text primary key,
  endpoint text not null check (endpoint in ('screener', 'bandar', 'fundamentals', 'broksum', 'ownership')),
  ticker text check (ticker is null or ticker ~ '^[A-Z]{4}$'),
  source_provider text not null default 'unknown',
  as_of text not null,
  payload_json jsonb not null default '{}'::jsonb,
  ttl_seconds int not null default 900 check (ttl_seconds > 0),
  stale boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_sidecar_snapshots_ep_ticker
  on public.idx_sidecar_snapshots (endpoint, ticker, updated_at desc);

alter table public.idx_sidecar_snapshots enable row level security;

drop policy if exists "idx_sidecar_snapshots_read" on public.idx_sidecar_snapshots;
create policy "idx_sidecar_snapshots_read"
  on public.idx_sidecar_snapshots for select to authenticated using (true);

grant select on table public.idx_sidecar_snapshots to authenticated;
grant all on table public.idx_sidecar_snapshots to service_role;
