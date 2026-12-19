# AGENTS.md — Auto-Signal Trading (Saham IDX & Kripto)

Source of truth: [docs/PRD.md](docs/PRD.md) (v1.1) and [engine/config/strategy_params.yaml](engine/config/strategy_params.yaml).

## Product Rules (Non-Negotiable)
- **Rp 0 runtime cost:** 100% deterministic Python algorithms; never call paid LLM APIs at runtime.
- **Two markets:**
  - `crypto`: Binance USDⓈ-M Futures Perpetual (`fapi.binance.com` / `data-api.binance.vision` mirror, fallback Bybit Linear), 24/7, `LONG` & `SHORT`.
  - `idx`: Saham BEI (`*.JK` via `yfinance` batch), regular IDX sessions + `market_calendar`, `LONG` only, no `4H` TF.
- **Strict risk math:** 1R & TP1–TP3 always computed from worst entry (`E_max` for LONG, `E_min` for SHORT). Reject signal if structural SL is outside strategy min/max bounds or Major S&R blocks path to TP1.
- **Immutable signals:** `signals` trade plan & scores never mutate after insert (enforced by DB trigger).
- **1 asset = 1 row** on Top 50 board, Inbox, and Telegram (highest score in selected mode).
- **Secrets:** `SUPABASE_SERVICE_ROLE_KEY` lives ONLY in `engine/.env` (Local Runner), NEVER in `web/` or Git.
- **Disclaimer:** Show *"Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan & risiko sepenuhnya milik pengguna."* in web footer, Telegram, and email.

## Repository Layout
- `web/` — Next.js App Router + TypeScript + Tailwind CSS + `klinecharts` (Vercel Hobby, Root Directory = `web`)
- `engine/` — Python 3.12 Local Runner + CLI Backtester (Docker Compose)
- `supabase/migrations/` — PostgreSQL schema, RLS policies, triggers, storage bucket
- `.agents/` — `agy-fast` plugin + `ui-ux-pro-max` & `stock-analysis` skills

## Running Tests & Checks
- **Engine tests:** `cd engine && pytest`
- **Engine lint / syntax:** `cd engine && python -m compileall -q .`
- **Web typecheck & build:** `cd web && npm run build`
- **Local Runner (Docker):** `docker compose up -d --build`

## Coding Conventions
- Keep changes minimal and deterministic; every parameter change in `strategy_params.yaml` must bump `strategy_version`.
- No look-ahead bias: pivots valid only after `N` right bars close; confirm/bias TFs use closed candles only.
- Live R:R & price deviation are computed in the browser; DB `signals` updates ONLY on `validity_status` transition.
