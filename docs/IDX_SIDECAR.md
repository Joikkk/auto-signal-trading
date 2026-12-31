# IDX Sidecar Engine (`fzn0x/idx`) — Panduan Setup, Operasi & Refresh Sesi

Modul ini mengintegrasikan [`fzn0x/idx`](https://github.com/fzn0x/idx) (`ihsg-cli` v0.8.6) sebagai **sidecar khusus saham IDX (BEI)** yang sepenuhnya terisolasi dari seluruh sistem Kripto (`OB Radar`, 6 profil aktif `PIVOT_50_BEP` / `LUX_*`, `SMCOB 0.1`, `/performance`, dan Telegram OB Radar).

## 1. Arsitektur Terisolasi

```text
Browser (Next.js UI milik Auto-Signal)
   │  GET /api/idx/{screener,bandar,fundamentals,broksum,ownership}
   ▼
Next.js API Gateway (`web/src/app/api/idx/*` + `web/src/lib/idx-gateway.ts`)
   │  - Validasi ketat ticker `^[A-Z]{4}$`, tanggal, limit, filter DSL
   │  - Auth guard + rate limit (60 req/menit) + request coalescing + TTL cache
   │  - Fallback otomatis ke cache stale / Supabase `public.idx_sidecar_snapshots`
   ▼  (Docker internal network `idx-internal`, X-Internal-Token — TANPA port publik)
Sidecar Container `idx-sidecar` (`engine/idx_sidecar/server.py` :8787)
   │  - Subprocess adapter (`shell=False`, timeout, retry terbatas, singleflight)
   │  - Schema Normalizer -> kontrak kanonik internal
   │  - Scheduler selaras jam bursa IDX (WIB) + SQLite + Supabase snapshot mirror
   ▼
Binary `fzn0x/idx` (`/usr/local/bin/idx`, SHA-256 verified)
   └─ Provider publik gratis: Yahoo, MSN, IPOT, IDX, KSEI, Kontan/CNBC RSS
      (+ Opt-in Stockbit via sesi pribadi user)
```

## 2. Jalankan Sidecar (Docker Compose — Tanpa Ganggu Container Kripto)

1. Jalankan migrasi SQL sekali di Supabase Dashboard → SQL Editor:
   - `supabase/migrations/20261231000001_idx_sidecar_snapshots.sql`
2. Salin variabel `IDX_*` dari `.env.example` ke `.env` (isi `IDX_SIDECAR_INTERNAL_TOKEN` dengan string acak panjang).
   - Di `web/.env.local` (atau Vercel Environment Variables — **server-only**, JANGAN pakai prefix `NEXT_PUBLIC_`):
     - `IDX_SIDECAR_URL=http://idx-sidecar:8787` (atau URL internal/tunnel privat ke VM Anda)
     - `IDX_SIDECAR_INTERNAL_TOKEN=<sama dengan .env>`
3. Build dan nyalakan **hanya** container `idx-sidecar` (container `engine` Kripto tetap berjalan tanpa restart):
   ```powershell
   docker compose build idx-sidecar
   docker compose up -d --no-build idx-sidecar
   ```
4. Verifikasi kesehatan sidecar & binary dari dalam container:
   ```powershell
   docker compose exec idx-sidecar idx --version
   docker compose exec idx-sidecar idx -o json cache stats
   docker compose exec idx-sidecar python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8787/health').read().decode())"
   ```

## 3. Refresh Sesi Stockbit (Opt-In)

Secara default, `idx-sidecar` berjalan **100% gratis tanpa login** menggunakan Yahoo, MSN, IPOT, IDX, KSEI, dan RSS berita.
Jika Anda ingin mengaktifkan data broker penuh / realtime dari akun Stockbit pribadi:

1. **Login / Refresh Sesi secara manual** (disimpan di `./engine/data/idx_config/stockbit-session.json` yang sudah di-gitignore, izin `0600`):
   ```powershell
   # Opsi A: Paste cURL / refresh token dari DevTools browser private window
   docker compose exec -it idx-sidecar idx stockbit login --manual
   ```
   *(Jangan pernah commit file `stockbit-session.json`, cookie, atau `IDX_STOCKBIT_*` ke Git!)*
2. **Cek status masa berlaku sesi (tanpa menyentuh jaringan / tanpa mencetak token):**
   ```powershell
   docker compose exec idx-sidecar idx -o json stockbit status
   ```
3. **Monitoring otomatis:**
   - Scheduler sidecar mengecek `idx stockbit status` setiap 30 menit.
   - Jika refresh token tersisa `< 24 jam` (`state: "expiring_soon"`) atau sudah kedaluwarsa (`state: "expired"`), sidecar mencatat peringatan jelas di log (`ALERT: Sesi login Stockbit sudah kedaluwarsa...`) dan mengekspos statusnya pada `GET /health` → `stockbit_session`.
   - Saat sesi Stockbit gagal/401, adapter otomatis **fallback** ke IPOT / snapshot cache terakhir agar `/api/idx/*` tetap merespons.

## 4. Kontrak Respons `/api/idx/*`

Semua endpoint (`/api/idx/screener`, `/api/idx/bandar`, `/api/idx/fundamentals`, `/api/idx/broksum`, `/api/idx/ownership`) mengembalikan JSON ternormalisasi:

- `ticker`, `as_of`, `quote`, `technical`, `broksum`, `accumulation_score`, `fundamentals`, `corporate_actions`, `ownership`, `news`, `source_provider`
- `cached`, `stale`, `warnings`, `disclaimer`
- Field yang tidak tersedia dari sumber selalu bernilai `null` (tidak pernah dikarang).

> *Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan & risiko sepenuhnya milik pengguna.*
