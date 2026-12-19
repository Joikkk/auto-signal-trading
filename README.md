# Auto-Signal Trading (Saham IDX & Kripto)

Sistem pemindaian pasar dan sinyal trading deterministik (**Rp 0 runtime**, tanpa LLM API key saat runtime) menggunakan arsitektur **Hybrid Cloud (Next.js/Vercel + Supabase Free) + Local Runner (Python 3.12 + Docker)**.

Dokumen spesifikasi lengkap: [docs/PRD.md](docs/PRD.md).

## Quick Start (Sprint 1)

1. **Jalankan Migrasi Supabase**
   - Buka Supabase Dashboard → **SQL Editor** → salin & jalankan seluruh isi `supabase/migrations/20261219000001_initial_schema.sql`.
   - Buat user pribadi di **Authentication → Users** lalu daftarkan `user_id`-nya ke tabel `public.app_admins`.
2. **Deploy Frontend ke Vercel**
   - Hubungkan repo ini di Vercel dengan **Root Directory = `web`**.
   - Tambahkan Environment Variables: `NEXT_PUBLIC_SUPABASE_URL` dan `NEXT_PUBLIC_SUPABASE_ANON_KEY`.
3. **Jalankan Local Runner (Docker Desktop)**
   - Salin `.env.example` menjadi `.env`, isi `SUPABASE_URL` dan `SUPABASE_SERVICE_ROLE_KEY`.
   - Jalankan:
     ```bash
     docker compose up -d --build
     ```
