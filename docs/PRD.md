# PRD & Technical Blueprint — Aplikasi Auto-Signal Trading (Saham IDX & Kripto)

> [!IMPORTANT]
> **Status Dokumen:** v1.1 — Revisi setelah review teknis (19 Des 2026)
> **Target Biaya Operasional Runtime:** **Rp 0 / bulan** untuk pemakaian pribadi (100% deterministik tanpa LLM API key saat runtime)
> **Arsitektur Inti:** Hybrid Cloud (**Next.js/Vercel + Supabase Free**) + **Local Runner (Python 3.12 + Docker)**
> **Kesiapan Skala:** **Pemakaian pribadi** (1 akun utama, maks. tim kecil 1–3 orang). Skema tetap **Multi-Tenant Ready** (`user_id` + RLS), tetapi peluncuran publik/berbayar berada **di luar cakupan** sampai syarat di Section 10.4 terpenuhi.
> **Tim Build:** Pemilik produk + AI coding agent (Antigravity, Claude, GPT). Semua angka dan aturan yang sebelumnya harus "ditebak" sudah dibakukan di **Lampiran A**.

### Ringkasan Perubahan v1.1

| # | Perubahan | Section |
|---|---|---|
| 1 | Risiko (1R) dan TP dihitung dari batas entry terburuk (`E_max` untuk LONG, `E_min` untuk SHORT), sehingga status `IDEAL` konsisten di seluruh Entry Zone | 5.5, 5.6 |
| 2 | Status sinyal murni berbasis harga & waktu, tidak bergantung pada aksi "Ambil Trade" user | 5.6 |
| 3 | Kripto memakai **satu sumber harga: Binance USDⓈ-M Perpetual**; leverage diinput user + cek harga likuidasi | 4.2, 5.6, 8.2 |
| 4 | Setup teknikal selalu wajib; Filter Metode hanya mengubah skor & ranking; ketiga skor disimpan | 5.4 |
| 5 | Papan Top 50: **1 aset = 1 baris** (sinyal dengan analisa/skor terbaik) | 5.1, 6.1, 7.1 |
| 6 | Aturan forward-test lengkap: definisi fill, exit bertahap 1/3 + SL ke break-even, biaya transaksi, batas tahan posisi | 5.7, Lampiran A |
| 7 | SL di luar batas min/max strategi → sinyal **ditolak** (tidak dipaksa masuk batas) | 5.5 |
| 8 | Timeframe IDX diperbaiki (tanpa `4H`), jam sesi BEI & kalender libur bursa | 4.3, 5.2 |
| 9 | Override fundamental & daftar ISSI/FCA berlaku global dan hanya bisa diubah admin (memperbaiki konflik RLS) | 2.1, 8.2, 8.3 |
| 10 | Skema: `strategy_version`, leverage, alert rules, notification log, performance summary, market calendar, admin, trigger immutable | 8.2 |
| 11 | Sumber data chart IDX (snapshot OHLCV di Supabase Storage) & penghematan kuota Realtime | 3.2, 7.1 |
| 12 | Batasan backtester (riwayat data terbatas) & kewajiban menyimpan snapshot data sejak hari pertama | 5.7, 8.3 |
| 13 | Skor ditampilkan sebagai **"Skor 84/100"**, bukan persen | 5.4, 6.2, 7.1 |
| 14 | Rubrik skor & parameter default untuk AI coding agent | Lampiran A |
| 15 | Batasan pemakaian & kepatuhan (OJK, Vercel Hobby, lisensi data) + disclaimer | 10.4 |

---

## 1. Ringkasan Eksekutif & Visi Produk

Aplikasi **Auto-Signal Trading** adalah sistem pemindaian pasar (*market scanner*), pembuat sinyal trading deterministik, dan pelacak posisi aktif untuk dua pasar berbeda—**Kripto (24/7)** dan **Saham Indonesia / IDX (Jam Bursa BEI)**. Seluruh logika analisa teknikal, sentimen kripto, fundamental saham IDX, penilaian kualitas entry (*Skor Sinyal 0–100*), dan manajemen risiko (*Entry/SL/TP*) ditanam langsung sebagai algoritma deterministik di dalam kode Python. AI hanya digunakan saat *build time* (perancangan aturan & implementasi kode), sehingga **biaya operasional runtime adalah Rp 0**.

### Nilai Utama (Core Value Propositions)
1. **2-Stage Market Funnel -> Dynamic Rolling Top 50 (Strict Threshold):** Memindai seluruh pasar (semua kontrak perpetual USDT Binance dan ~900 emiten IDX), menyaring aset likuid berkualitas, lalu meranking **hingga 50 aset dengan peluang entry paling ideal** (1 aset = 1 baris, diwakili sinyal terbaiknya) yang lolos ambang kualitas ketat (`Skor >= 65` & `Risk:Reward >= 1:1.5`). Aset yang sudah *missed/expired* otomatis tergeser dan digantikan kandidat terbaik berikutnya.
2. **Transparansi Delay & Live Entry Validity:** Menampilkan waktu terbit sinyal dan waktu *candle* data sumber (penting untuk keterbukaan delay ~15 menit pada data gratis IDX), serta menghitung secara algoritmik apakah harga saat ini masih **`IDEAL`**, **`LATE / CHASING`**, **`MISSED`**, **`INVALIDATED`**, atau **`EXPIRED`**.
3. **Immutable Signal Snapshot & Active Trade Lock ("Ambil Trade"):** Angka Entry/SL/TP pada sinyal yang terbit **tidak pernah *repaint***. Saat pengguna mengklik **"Ambil Trade"**, posisi tersebut disalin dan dikunci permanen ke jurnal aktif pengguna—tidak akan pernah ter-reset oleh sinyal baru pada aset yang sama—dan dipantau otomatis untuk alert TP/SL/Reversal.
4. **3 Kanal Notifikasi Gratis Lengkap di MVP:** **In-App Inbox** (Realtime), **Telegram Bot** (push real-time untuk sinyal skor tinggi & alert TP/SL Active Trade dengan cooldown anti-spam + Quiet Hours), dan **Daily Email Briefing ("IDX Next-Day Buy Plan")** berisi hingga 50 saham IDX terbaik untuk rencana beli keesokan harinya.
5. **Validasi Jujur & Kalibrasi Mandiri:** **Auto Forward-Test Tracker** di web UI melacak *real-world win rate* & *profit factor* setiap sinyal yang pernah terbit, dilengkapi **CLI Local Backtester** dengan codebase strategi yang 100% sama dengan *live engine*.

---

## 2. Target Pengguna, Akses & Cakupan MVP

### 2.1 Model Pengguna & Multi-Tenant Readiness
- **Tahap MVP:** Digunakan secara pribadi (1 akun utama atau tim sangat kecil 1–3 orang) melalui **Supabase Auth** (Email/Password atau Magic Link) agar halaman dashboard dan konfigurasi pribadi aman diakses dari HP maupun desktop.
- **Prinsip Multi-Tenant Ready:**
  - **Shared / Global Data:** Master aset, sinyal pasar, OHLCV cache, sentimen kripto, fundamental IDX, dan statistik forward-test global disimpan **sekali untuk semua pengguna** (tidak di-scan berulang per user).
  - **User-Scoped Data:** `user_watchlists`, `active_trades`, `user_preferences`, `user_alert_rules`, `inbox_notifications`, dan `notification_log` memiliki kolom `user_id` + **PostgreSQL Row Level Security (RLS)** sejak MVP, sehingga skema tidak perlu dimigrasi ulang bila kelak dipakai lebih banyak user.
  - **Admin-Managed Global Data:** Override fundamental IDX (UI/CSV), daftar ISSI & FCA, dan kalender libur bursa berlaku **global untuk semua user** dan hanya bisa diubah akun yang terdaftar di tabel `app_admins`.

### 2.2 Scope MVP vs Fase 2

| Area | Masuk MVP (v1.0) | Ditunda ke Fase 2 |
|---|---|---|
| **Pasar & Arah** | Kripto (harga acuan **Binance USDⓈ-M Perpetual**, **LONG & SHORT**, filter "LONG saja") + Saham IDX (**LONG / BUY** + Exit Warning) | Saham AS / Forex / Komoditas |
| **Strategi & Metode** | 4 Tipe (Scalping, Intraday, Breakout, Swing) x 3 Filter Metode (Teknikal, Fundamental/Sentimen, Gabungan) | Custom Strategy Builder lewat UI drag-and-drop |
| **Scanner & Ranking** | 2-Stage Market Funnel -> Dynamic Rolling Top 50 (Strict Threshold, 1 aset = 1 baris) + Tab Pinned Watchlist | Alert berbasis AI/LLM berita |
| **Signal Safety** | Freshness Timer, Live Entry Validity, Immutable Snapshot, Active Trade Lock ("Ambil Trade") | Auto-eksekusi order via API exchange/sekuritas |
| **Charting** | `KLineChart` + `@klinecharts/pro` (toolbar, indikator bawaan, drawing tools) + custom overlay S&R & Entry/SL/TP + mini sparkline di tabel Top 50 | Multi-chart layout (4 layar sekaligus) & sinkronisasi drawing antar device |
| **Validasi** | Auto Forward-Test Tracker di Web UI + CLI Local Backtester (Python) | Web UI Interactive Backtester |
| **Notifikasi** | In-App Inbox + Telegram Bot (anti-spam + Quiet Hours) + Daily Email "IDX Next-Day Buy Plan" | WhatsApp Bot / Mobile Native App |
| **Fundamental IDX** | Auto-fetch berkala + UI Edit & Import CSV per kuartal (khusus admin, berlaku global) + Kalender Libur Bursa + Exclude FCA + Toggle Filter Syariah (ISSI) | Integrasi API feed real-time IDX berbayar (siap lewat adapter) |

---

## 3. Arsitektur Sistem (Hybrid Cloud + Local Runner — Rp 0)

### 3.1 Diagram Arsitektur Keseluruhan

```mermaid
flowchart TB
    subgraph ExternalData["Sumber Data Publik Gratis"]
        BIN["Binance USDⓈ-M Futures API (fallback: Bybit Linear) — REST & WebSocket 24/7"]
        SENT["Alternative.me Fear & Greed + Futures OI/Funding"]
        YF["Yahoo Finance *.JK & IDX Public Summary"]
    end

    subgraph LocalRunner["Local Runner (PC / Mini-PC / Raspberry Pi — Docker Compose)"]
        WS["Crypto WebSocket & Funnel Engine (Python asyncio)"]
        IDX["IDX Screener & EOD Engine (Python yfinance + pandas-ta)"]
        EVAL["Deterministic Signal & Scoring Engine"]
        VAL["Live Entry Validity & Active Trade Monitor"]
        NOTIF["Notification Dispatcher (Telegram + Email SMTP/Resend)"]
        BT["CLI Backtester (Shared Strategy Modules)"]
        HB["Heartbeat Reporter (tiap 60 detik)"]
    end

    subgraph CloudFree["Cloud Layer (Rp 0 — Akses dari HP/Browser Mana Saja)"]
        SUPA["Supabase Free (PostgreSQL 500MB + Auth + Realtime + Storage)"]
        VERCEL["Next.js Web App on Vercel (Tailwind + KLineChart)"]
    end

    subgraph UserChannels["Kanal Pengguna"]
        WEB["Browser / HP (Dashboard, Chart, Inbox, Trade Lock)"]
        TG["Telegram Bot (@BotFather)"]
        MAIL["Email Daily IDX Next-Day Buy Plan"]
    end

    BIN --> WS
    SENT --> WS
    YF --> IDX

    WS --> EVAL
    IDX --> EVAL
    EVAL --> VAL
    VAL --> SUPA
    VAL --> NOTIF
    HB --> SUPA
    BT -. "Uji Strategi Lokal" .-> EVAL

    NOTIF --> TG
    NOTIF --> MAIL
    SUPA <--> VERCEL
    VERCEL <--> WEB
    BIN -. "Direct Browser WS (Live Candle Kripto)" .-> WEB
```

### 3.2 Pembagian Tanggung Jawab Layer
1. **Frontend Web App (Next.js App Router + TypeScript + Tailwind CSS + `KLineChart` / `@klinecharts/pro` di Vercel Hobby):**
   - Menyajikan Dashboard Kripto & Saham IDX, papan Dynamic Top 50, Detail Chart interaktif, Active Trade Journal, In-App Inbox, dan Halaman Statistik Forward-Test.
   - **Zero Server Load untuk Live Chart Kripto:** Saat pengguna membuka chart pair Kripto, browser langsung mengambil histori candle dari Binance Futures public REST dan menyambung ke public WebSocket untuk *candle* tick-by-tick, lalu menampilkan overlay sinyal dari Supabase. Jika koneksi langsung gagal (CORS/blokir jaringan), chart otomatis memakai **snapshot OHLCV** di Supabase Storage.
   - **Chart Saham IDX:** Browser tidak bisa memanggil Yahoo Finance langsung (diblokir CORS). Local Runner mengunggah **snapshot OHLCV ringkas** untuk setiap aset Stage-2 IDX ke Supabase Storage (bucket privat `ohlcv`) setiap kali batch selesai; harga terakhir diambil dari `assets.last_price`.
   - **Live R:R & deviasi harga dihitung di browser** dari harga live (Kripto) atau `assets.last_price` (IDX). Database hanya ditulis saat status sinyal berubah, untuk menghemat kuota Supabase Realtime (paket Free: 2 juta pesan/bulan ≈ 46 pesan/menit).
   - Mendengarkan **Supabase Realtime** hanya untuk perubahan penting: sinyal baru & perubahan status di `signals`, `active_trades`, `inbox_notifications`, dan `system_health`.
2. **Database, Auth & Storage (Supabase Free — PostgreSQL 500MB, Storage 1GB, Egress 5GB):**
   - Menyimpan master aset, sinyal immutable, active trades, inbox, fundamental IDX, riwayat & ringkasan forward-test, serta snapshot OHLCV ringkas untuk chart (Storage).
   - **Anti-Pause & Storage Hygiene:** Heartbeat Local Runner menulis ke database setiap 60 detik sehingga project Free tidak di-*pause* karena tidak aktif (batas 1 minggu). Cron harian Local Runner menjalankan *pruning* agar ukuran DB tetap di bawah 200 MB (< 40% kuota 500 MB).
   - **Backup Mandiri:** Paket Free tidak menyediakan backup harian. Local Runner menjalankan `pg_dump` mingguan ke disk lokal (menyimpan 8 versi terakhir), dan semua file migrasi SQL disimpan di Git.
3. **Local Runner (Python 3.12 dalam Docker Compose):**
   - Berjalan 24/7 di perangkat lokal pengguna dengan konfigurasi `restart: unless-stopped`.
   - Menjalankan seluruh analisa berat tanpa batasan timeout serverless, tanpa batas CPU, dan tanpa biaya cloud.
   - **Portabilitas Penuh:** Karena terbungkus container Docker dengan koneksi outbound ke Supabase, jika suatu saat proyek dibuka ke publik dan ingin dipindah ke VPS cloud, cukup jalankan `docker compose up -d` di VPS tanpa mengubah logika kode.
   - **Resilience & Heartbeat Monitoring:** Mengirim timestamp ke tabel `system_health` setiap 60 detik. Jika tidak ada heartbeat > 3 menit, header aplikasi menampilkan banner kuning **`Scanner Offline (Last seen Xm ago)`** agar pengguna tahu sinyal baru sedang jeda.
   - **Tugas Pemeliharaan Terjadwal:** mengunggah snapshot OHLCV untuk chart, menyimpan snapshot sentimen kripto & fundamental IDX ke cache lokal sejak hari pertama (bahan backtest), merangkum & memangkas data lama, serta menjalankan backup mingguan.

---

## 4. Sumber Data Gratis & Strategi Mitigasi Batasan

### 4.1 Abstraction Layer (`MarketDataProvider` Adapter Pattern)
Seluruh engine mengambil data melalui interface standar `MarketDataProvider` (`fetch_universe()`, `fetch_ohlcv(symbol, tf, limit)`, `stream_prices(symbols)`). Dengan pola ini, mengganti Yahoo Finance IDX ke vendor data real-time berbayar di masa depan cukup dengan menambahkan 1 kelas adapter baru tanpa menyentuh engine strategi.

### 4.2 Matriks Sumber Data (100% Rp 0)

| Kebutuhan Data | Pasar | Sumber Gratis (MVP) | Frekuensi Update | Batasan & Mitigasi |
|---|---|---|---|---|
| **Harga & OHLCV Real-Time** | Kripto | **Binance USDⓈ-M Futures Public API** sebagai satu-satunya harga acuan (fallback: Bybit Linear Perpetual) — REST `/fapi/v1/ticker/24hr`, `/fapi/v1/klines`, `/fapi/v1/exchangeInfo` + WebSocket `kline` | WebSocket untuk `5m, 15m, 1H, 4H`; REST terjadwal untuk `1D` & `1W` setelah candle harian tutup (07:00 WIB) | Maks. 1024 stream per koneksi WS; 150 kandidat x 4 TF = 600 stream (1–2 koneksi, auto-reconnect + exponential backoff; koneksi diputus Binance setiap 24 jam → reconnect terjadwal). Koin tanpa kontrak perpetual tidak dipindai. Filter "LONG saja" di UI hanya menyembunyikan sinyal SHORT; harga acuan tetap perpetual (bisa sedikit berbeda dari harga spot). |
| **Sentimen Pasar (Kuantitatif)** | Kripto | 1) Alternative.me Fear & Greed Index<br>2) Binance USDⓈ-M Public API: Funding Rate, Open Interest (OI) 24h delta, Global Long/Short Ratio, Taker Buy/Sell Ratio | Fear & Greed: 1x/jam<br>Derivatives: tiap 15 menit | 100% deterministik tanpa LLM. Karena semua aset adalah kontrak perpetual, data derivatives tersedia untuk semua aset; jika satu metrik gagal diambil, bobotnya dinormalisasi ke metrik yang tersedia. **Riwayat OI & Long/Short Ratio dari API hanya ±30 hari** → Local Runner menyimpan snapshot sentimen sendiri sejak hari pertama (bahan backtest). |
| **Harga & OHLCV Saham** | Saham IDX | Yahoo Finance (`*.JK` via `yfinance` batch download) + IDX Public Stock Summary (opsional, untuk Stage-1) | Intraday di dalam sesi (lihat 4.3): `1H` untuk Intraday, `5m/15m` khusus Scalping beta<br>EOD Full Scan: 17:15 WIB (`1D`, `1W`) | **Delay diukur, bukan diasumsikan:** `data_delay_seconds = created_at − waktu tutup candle` (asumsi awal ±15 menit). Rawan rate-limit (ada laporan error 429 setelah ±950 ticker). **Mitigasi:** Stage-1 sekali sehari dari data `1D`; Stage-2 ~150–250 emiten diunduh per chunk 40–50 simbol dengan jeda 2–3 detik + backoff; jika error 429 berulang, intraday otomatis turun ke `1H` saja. Yahoo tidak menyediakan interval `4H`, dan riwayat intraday terbatas (`≤ 90m`: 60 hari, `1H`: 730 hari) → Local Runner mengakumulasi OHLCV intraday sendiri sejak hari pertama. Label **`Delayed / Beta`** untuk Scalping IDX. |
| **Fundamental Perusahaan** | Saham IDX | **Hybrid:** Auto-fetch mingguan dari Yahoo Finance info/financials (`PER`, `PBV`, `ROE`, `DER`, `EPS Growth`, `Rev Growth`, `NPM`, `Div Yield`, `Market Cap`) + **Override manual (UI/CSV) per kuartal oleh admin** | Auto-refresh mingguan (akhir pekan) + override kapan saja | Data Yahoo untuk emiten kecil kadang `null`/telat. **Mitigasi:** field `null` ditandai eksplisit di UI ("Data Parsial"), bobot dinormalisasi, dan data override (`manual_csv`/`manual_ui`) **tidak pernah ditimpa** auto-fetch untuk `fiscal_period` yang sama. Yahoo hanya memberi angka terkini → Local Runner menyimpan snapshot fundamental mingguan sendiri (agar backtest tidak memakai data "masa depan"). |
| **Daftar Syariah (ISSI) & FCA** | Saham IDX | File CSV berkala (daftar ISSI & Papan Pemantauan Khusus / Notasi Khusus BEI) yang diimpor admin lewat UI | Per evaluasi DES / perubahan papan BEI, atau manual | Emiten dengan flag `is_fca = true` atau harga `<= Rp 50` atau rata-rata nilai transaksi 20 hari `< Rp 1 Miliar` otomatis dikecualikan dari scanner. |
| **Kalender Libur Bursa** | Saham IDX | Daftar hari libur bursa tahunan dari BEI, diimpor admin (CSV) ke tabel `market_calendar` | Setahun sekali + revisi bila ada perubahan cuti bersama | Dipakai untuk TTL "hari bursa", jadwal scan, batas tahan posisi forward-test, dan jadwal email Next-Day Buy Plan. |

### 4.3 Jam Sesi BEI (Pasar Reguler) & Dampaknya ke Engine

| Hari | Pra-Pembukaan | Sesi I | Jeda Siang | Sesi II | Pra-Penutupan |
|---|---|---|---|---|---|
| Senin–Kamis | 08:45–08:59 | 09:00–12:00 | 12:00–13:30 | 13:30–15:49:59 | 15:50–16:00 |
| Jumat | 08:45–08:59 | 09:00–11:30 | 11:30–14:00 | 14:00–15:49:59 | 15:50–16:00 |

- Jadwal disimpan di konfigurasi (`idx_sessions` di `strategy_params.yaml`) agar mudah diperbarui bila BEI mengubah jam perdagangan.
- Indikator status bursa di UI: `Pre-Open` / `Open` / `Break` / `Pre-Close` / `Closed` / `Libur`.
- Candle `1H` IDX memakai bar apa adanya dari Yahoo (tidak di-resample), termasuk bar pendek di sekitar jeda siang dan hari Jumat. Engine hanya memproses bar yang sudah final (`waktu tutup bar + delay terukur < now`).
- Batch intraday hanya berjalan di dalam sesi; tidak ada scan intraday pada hari `Libur` menurut `market_calendar`.

---

## 5. Spesifikasi Engine Analisa Deterministik & Multi-Strategy

### 5.1 Arsitektur 2-Stage Market Funnel & Dynamic Rolling Top 50

```mermaid
flowchart LR
    subgraph Stage1["Stage 1: Broad Universe Pre-Screener"]
        C1["Kripto: semua kontrak Perpetual USDT Binance (1 request ticker/24hr)"] --> CF["Filter: Vol 24h >= \$5M, non-stablecoin, status TRADING, spread sehat"]
        I1["IDX: ~900 Emiten BEI (data 1D)"] --> IF["Filter: Avg Val 20D >= Rp 1M, Harga > Rp 50, non-FCA, opsional Syariah ISSI"]
    end

    subgraph Stage2["Stage 2: Deep Multi-Timeframe Analyzer"]
        CF --> C2["~100-150 Kandidat Aktif Kripto (WebSocket Kline)"]
        IF --> I2["~150-250 Emiten Likuid IDX (Batch Throttled)"]
        WL["Aset Watchlist user (selalu dianalisa)"] --> C2
        WL --> I2
        C2 --> ENG["Analisa MTF + S&R + Pola + Volume + Sentimen/Fundamental"]
        I2 --> ENG
    end

    subgraph Stage3["Stage 3: Strict Threshold, Dedup & Rolling Top 50"]
        ENG --> TH{"Setup teknikal valid AND Skor >= 65 (mode mana pun) AND R:R TP1 >= 1:1.5?"}
        TH -- "Ya" --> SIG["Simpan sinyal immutable + 3 skor"]
        TH -- "Tidak" --> DROP["Tidak disimpan"]
        SIG --> DEDUP["Dedup: 1 aset = 1 baris (skor tertinggi pada mode yang dipilih, status IDEAL/LATE)"]
        DEDUP --> TOP["Rank Top 50 per Pasar (Up to 50 aset)"]
        TOP --> ROT["Saat sinyal jadi MISSED/EXPIRED/INVALIDATED -> keluar otomatis, slot diisi aset berikutnya"]
    end
```

> [!NOTE]
> **Aturan Strict Threshold:** Papan menampilkan **maksimal 50 aset** (*Up to 50*). Jika kondisi pasar sedang ekstrem/sepi dan hanya 9 aset yang memenuhi `Skor >= 65` serta `Risk:Reward >= 1:1.5`, papan hanya menampilkan **9 aset** (tidak memaksakan sinyal lemah untuk mengisi kuota 50). Pengguna dapat menaikkan ambang minimum di filter UI (mis. tampilkan hanya `>= 75`).
>
> **Aturan 1 Aset = 1 Baris:** Satu aset bisa punya beberapa sinyal aktif (beda strategi/arah). Papan hanya menampilkan **sinyal dengan analisa terbaik** untuk aset tersebut (skor tertinggi pada mode Metode yang dipilih; jika seri, yang terbaru). Inbox dan Telegram memakai aturan yang sama dengan skor Mode Gabungan. Sinyal lainnya tetap disimpan dan dilacak di forward-test, tetapi tidak muncul di papan maupun notifikasi.
>
> **Watchlist:** Aset di watchlist selalu masuk Stage 2 walaupun gagal filter likuiditas Stage 1, agar tab Watchlist selalu punya status analisa terbaru. Sinyal dari aset yang tidak lolos Stage 1 hanya tampil di tab Watchlist (badge `Likuiditas Rendah`), tidak masuk papan Top 50.

### 5.2 Spesifikasi 4 Tipe Trading (Multi-Strategy Matrix)

Setiap sinyal baru **hanya dievaluasi saat candle timeframe eksekusi ditutup (*candle close*)** untuk mencegah sinyal ganda/repaint dalam satu menit. TF konfirmasi dan bias selalu memakai **candle terakhir yang sudah final** (bukan candle yang sedang berjalan). Selama masih ada sinyal `IDEAL`/`LATE` untuk kombinasi `(aset, strategi, arah)` yang sama, engine **tidak menerbitkan sinyal baru** untuk kombinasi tersebut.

| Tipe Trading | Exec TF | Confirm TF | Trend Bias TF | Logika Inti & Indikator Utama | TTL (Kedaluwarsa Entry) | Cooldown Anti-Spam | Catatan IDX |
|---|---|---|---|---|---|---|---|
| **Scalping** | `5m` | `15m` | `1H` | Pullback ke EMA 9/21 atau micro S&R searah tren `1H`, konfirmasi RSI(14) keluar zona ekstrem / momentum bullish-bearish, pola candlestick trigger, Volume >= 1.2x MA20 | 30 menit (6 candle `5m`) | 30 menit | Berlabel **`Delayed / Beta`**; hanya di dalam sesi |
| **Intraday / Day Trade** | Kripto `15m` / IDX `1H` | Kripto `1H` / IDX `1D` | Kripto `4H` / IDX `1W` | Struktur Higher High/Low searah EMA 20/50 pada Bias TF, pantulan zona S&R atau VWAP, konfirmasi MACD histogram & candlestick pattern, Volume >= 1.3x MA20 | 2 jam (Kripto) / 3 jam bursa (IDX) | 2 jam | Efektif `09:00–15:30 WIB`; tidak menerbitkan sinyal dari bar terakhir Sesi II |
| **Breakout** | Kripto `1H` / IDX `1D` (EOD) | Kripto `4H` / IDX `1W` | Kripto `1D` / IDX EMA 50 vs EMA 200 pada `1D` | Penutupan candle menembus level Resistance/Support klaster (atau batas pola Triangle/Box/Flag) dengan body kuat (>= 60% range candle) + **Volume Surge wajib >= 1.8x MA20** + tidak langsung menabrak Major S&R terdekat | 4 jam (Kripto) / 1 hari bursa (IDX) | 4 jam | Sinyal EOD, dieksekusi di sesi pagi hari bursa berikutnya |
| **Swing / Hold** | Kripto `4H` / IDX `1D` | Kripto `1D` / IDX `1W` | Kripto `1W` / IDX EMA 50 vs EMA 200 pada `1D` | Tren menengah-panjang (EMA 50 vs EMA 200), retracement ke Major S&R / demand zone, pola chart reversal/continuation (Double Bottom, Cup & Handle, Bull Flag), konfirmasi divergensi RSI/MACD + skor Fundamental tinggi (IDX) / Sentimen sehat (Kripto) | 48 jam (Kripto) / 3 hari bursa (IDX) | 24 jam | Strategi utama untuk **Email IDX Next-Day Buy Plan** |

> [!NOTE]
> Untuk IDX, timeframe `4H` tidak dipakai karena Yahoo Finance tidak menyediakannya dan satu hari bursa hanya ±5,5 jam. Pada Breakout & Swing IDX, peran "Trend Bias TF" diisi oleh posisi EMA 50 terhadap EMA 200 di `1D` sebagai proksi tren jangka panjang.

### 5.3 Modul Deteksi Teknikal Deterministik (Dibangun di Python)
Semua parameter numerik modul ini (N pivot, rasio pola, radius zona, ambang ADX, dll.) ada di **Lampiran A**.
1. **Auto Support & Resistance (S&R Clustering):**
   - Deteksi *pivot swing highs & lows* menggunakan jendela *N* bar kiri-kanan (rolling pivot). **Pivot baru dianggap ada setelah *N* bar di kanannya tertutup** — tidak boleh memakai data masa depan, agar live engine dan backtester identik.
   - Gabungkan level-level yang berdekatan dalam radius `0.5 * ATR(14)` menjadi sebuah **Zona S&R** (`zone_low`, `zone_high`).
   - Hitung kekuatan zona berdasarkan jumlah sentuhan (*touches*), recency, dan reaksi volume. **Major S&R** = zona pada Confirm TF atau Bias TF dengan minimal 3 sentuhan.
2. **Deteksi Pola Candlestick Deterministik:**
   - Minimal 8 pola inti berbasis rasio matematis body/wick (OHLC): *Bullish/Bearish Engulfing*, *Hammer / Pin Bar*, *Shooting Star*, *Morning/Evening Star*, *Inside Bar Breakout*, *Marubozu* (rasio di Lampiran A.2).
3. **Deteksi Pola Chart Deterministik:**
   - Berbasis urutan titik pivot terakhir: *Double Bottom / Double Top* (toleransi jarak puncak/lembah <= `0.75 * ATR`), *Ascending/Descending/Symmetrical Triangle* (regresi linear garis puncak & lembah yang konvergen), *Consolidation Box / Range Breakout*, dan *Bull/Bear Flag*.
4. **Konfirmasi Multi-Timeframe (MTF Alignment):**
   - Setiap TF diberi status tren `UP` / `DOWN` / `NEUTRAL` (definisi di Lampiran A.1), lalu dihitung skor keselarasan arah pada 3 tingkat timeframe (`Bias TF`, `Confirm TF`, `Exec TF`). Sinyal melawan tren `Bias TF` mendapat penalti skor (kecuali strategi reversal di Major S&R dengan konfluensi kuat).

### 5.4 Rumus Deterministik Skor Sinyal (0–100)

Pengguna dapat memilih **3 Filter Metode** di UI (`Teknikal`, `Fundamental/Sentimen`, atau `Gabungan`). Mesin menghitung sub-skor secara terpisah lalu menggabungkannya secara modular:

#### A. Sub-Skor Teknikal (`tech_score`: 0–100)
$$\text{tech\_score} = 0.25\,S_{\text{MTF}} + 0.25\,S_{\text{SR\_Structure}} + 0.20\,S_{\text{Momentum\_Ind}} + 0.15\,S_{\text{Pattern}} + 0.15\,S_{\text{Volume}}$$
- $S_{\text{MTF}}$: Keselarasan struktur & EMA di `Bias TF`, `Confirm TF`, `Exec TF`.
- $S_{\text{SR\_Structure}}$: Jarak entry ke zona Support/Resistance terdekat & ruang gerak bersih (*headroom*) ke TP1.
- $S_{\text{Momentum\_Ind}}$: Konfluensi RSI(14), MACD, dan ADX(14) (kekuatan tren).
- $S_{\text{Pattern}}$: Kehadiran pola candlestick / pola chart terkonfirmasi saat *candle close*.
- $S_{\text{Volume}}$: Rasio volume terhadap MA(20) volume dan OBV slope.

#### B. Sub-Skor Sentimen Kripto (`sentiment_score`: 0–100)
$$\text{sentiment\_score} = 0.35\,S_{\text{Funding}} + 0.30\,S_{\text{OI\_Flow}} + 0.20\,S_{\text{LongShort}} + 0.15\,S_{\text{FearGreed}}$$
- Mendukung analisa **contrarian sehat**: misalnya untuk sinyal `LONG`, Funding Rate sangat ekstrem positif (> +0.08%) menurunkan skor (rawan *long squeeze*), sedangkan Funding netral/sedikit negatif + Open Interest naik searah harga menaikkan skor. Simetris untuk sinyal `SHORT`.

#### C. Sub-Skor Fundamental Saham IDX (`fundamental_score`: 0–100)
$$\text{fundamental\_score} = 0.30\,S_{\text{Valuation}} + 0.30\,S_{\text{Profitability}} + 0.20\,S_{\text{Growth}} + 0.20\,S_{\text{Health\_Div}}$$
- $S_{\text{Valuation}}$: PER & PBV relatif terhadap ambang sehat / rata-rata sektor (mis. PER `0 < PER <= 15`, PBV `<= 2.0` untuk non-tech/value).
- $S_{\text{Profitability}}$: ROE (`>= 12%` sangat baik) & Net Profit Margin (NPM) positif stabil.
- $S_{\text{Growth}}$: YoY EPS Growth & Revenue Growth positif.
- $S_{\text{Health\_Div}}$: DER sehat (`<= 1.0`, khusus sektor perbankan dikecualikan dari penalti DER karena karakteristik liabilitas dana pihak ketiga) + Dividend Yield.
- **Penanganan Data Kosong (`null`):** Jika sebagian metrik IDX kosong dari Yahoo Finance dan belum diisi manual via CSV, bobot dinormalisasi pada metrik yang tersedia serta diberi flag `fundamental_completeness` (mis. `6/8 metrik`) agar transparan di UI.

#### D. Penggabungan Skor per Mode
| Filter Metode | Scalping / Intraday / Breakout | Swing / Hold |
|---|---|---|
| **Mode Teknikal** | `100% tech_score` | `100% tech_score` |
| **Mode Fundamental / Sentimen** | `100% fundamental_score` atau `sentiment_score` | `100% fundamental_score` atau `sentiment_score` |
| **Mode Gabungan (Default)** | `80% tech_score + 20% sentiment/fundamental` | `60% tech_score + 40% fundamental` (IDX) / `70% tech + 30% sentiment` (Kripto) |

#### E. Gerbang Teknikal, Penyimpanan & Tampilan Skor
1. **Setup teknikal selalu wajib (gerbang):** Apa pun mode yang dipilih, sinyal hanya bisa terbit jika setup teknikal strategi terdeteksi saat candle close (trigger pola/struktur valid, Entry/SL/TP valid, batas SL terpenuhi, dan jalur ke TP1 tidak terhalang Major S&R). Filter Metode **hanya mengubah skor dan urutan ranking**, bukan syarat munculnya setup.
2. **Aturan simpan:** Sinyal disimpan bila skor di **salah satu** mode `>= 65`. Ketiga skor disimpan: `tech_score` (Mode Teknikal), `context_score` (Mode Fundamental/Sentimen), dan `confidence_score` (Mode Gabungan). Papan memfilter & meranking memakai kolom skor sesuai mode yang dipilih user.
3. **Tampilan:** Di UI, Telegram, dan email skor ditulis **"Skor 84/100"**, bukan persen, karena skor belum mewakili peluang menang. Setelah forward-test mengumpulkan cukup data (min. 100 sinyal terisi per strategi), halaman Performance menampilkan win rate nyata per rentang skor (65–74, 75–84, 85+) sebagai kalibrasi.
4. **Rubrik detail** cara mengubah kondisi pasar menjadi angka 0–100 untuk setiap komponen ada di **Lampiran A** dan disimpan di `engine/config/strategy_params.yaml`. Setiap perubahan parameter menaikkan `strategy_version` yang ikut tersimpan di setiap sinyal.

### 5.5 Manajemen Risiko Otomatis (Entry, SL, TP1–TP3)
Rumus di bawah untuk arah **LONG**; arah SHORT simetris (`E_max` ↔ `E_min`, atas ↔ bawah).

- **Entry Zone:** `[E_min, E_max] = [close − 0.25 × ATR(14), close]` untuk LONG (`[close, close + 0.25 × ATR(14)]` untuk SHORT), sehingga trader mendapat rentang harga wajar, bukan satu angka kaku.
- **Stop Loss (SL):** Ditempatkan secara struktural di luar *Swing Low* terdekat yang sudah terkonfirmasi (LONG) / *Swing High* (SHORT), ditambah buffer `0.5 × ATR(14)` untuk menghindari *stop hunt*.
- **1R dihitung dari harga masuk terburuk:** `R = E_max − SL` (LONG) / `R = SL − E_min` (SHORT). Dengan begitu seluruh Entry Zone otomatis memenuhi R:R minimum.
- **Batas jarak SL per strategi** (`R ÷ E_max` untuk LONG / `R ÷ E_min` untuk SHORT): Scalping 0.4%–1.5%, Intraday 0.8%–3.0%, Breakout 1.0%–5.0%, Swing 3.0%–8.0%. Jika SL struktural berada **di luar** batas ini, sinyal **ditolak**. SL tidak pernah dipaksa masuk batas, karena memindahkan SL dari level strukturalnya merusak logika setup.
- **Take Profit Bertingkat (LONG, dihitung dari `E_max`):**
  - `TP1 = E_max + 1.5R`
  - `TP2 = E_max + 2.5R`, atau tepi bawah zona Major Resistance berikutnya bila lebih dekat (tetap harus di atas TP1)
  - `TP3 = E_max + 4.0R` (runner target)
- **Syarat Lolos Sinyal:** `R:R ke TP1 >= 1:1.5` selalu terpenuhi oleh rumus di atas; sinyal **ditolak otomatis** jika ada zona **Major S&R** berlawanan (Resistance untuk LONG) di antara `E_max` dan `TP1`. Aturan alternatif v1.0 ("TP1 >= 1.2R bila TP2 >= 2.0R") dihapus agar konsisten dengan ambang papan.
- **Pembulatan Harga:**
  - **IDX** mengikuti fraksi harga BEI: `< Rp 200` → Rp 1 · `Rp 200 – < Rp 500` → Rp 2 · `Rp 500 – < Rp 2.000` → Rp 5 · `Rp 2.000 – < Rp 5.000` → Rp 10 · `>= Rp 5.000` → Rp 25.
  - **Kripto** mengikuti `tickSize` kontrak dari `/fapi/v1/exchangeInfo`.
  - Arah pembulatan (konservatif) — LONG: `E_min` ke atas, `E_max` ke bawah, `SL` ke bawah, `TP1–TP3` ke bawah. SHORT: `E_min` ke atas, `E_max` ke bawah, `SL` ke atas, `TP1–TP3` ke atas.
  - Setelah pembulatan, R, R:R, dan batas jarak SL **dihitung ulang**; jika tidak lolos, sinyal ditolak. Jarak SL minimal 2 fraksi harga (penting untuk saham berharga rendah).

### 5.6 Signal Lifecycle, Live Entry Validity & Active Trade Lock

> [!IMPORTANT]
> Tabel `signals` adalah data **global**. Status sinyal ditentukan **murni oleh harga dan waktu**, tidak dipengaruhi ada/tidaknya user yang mengklik "Ambil Trade". Aksi user hanya membuat baris baru di `active_trades` miliknya.

```mermaid
stateDiagram-v2
    [*] --> IDEAL : Candle close lolos gerbang teknikal dan threshold (snapshot Entry/SL/TP terkunci)
    IDEAL --> LATE : Harga di atas E_max, belum melewati batas MISSED
    LATE --> IDEAL : Harga kembali masuk Entry Zone sebelum TTL habis
    IDEAL --> MISSED : Harga melewati batas MISSED atau menyentuh TP1
    LATE --> MISSED : Harga melewati batas MISSED atau menyentuh TP1
    IDEAL --> INVALIDATED : Harga menyentuh SL
    LATE --> INVALIDATED : Harga menyentuh SL
    IDEAL --> EXPIRED : TTL entry habis
    LATE --> EXPIRED : TTL entry habis

    MISSED --> [*] : Keluar dari papan Top 50
    INVALIDATED --> [*] : Keluar dari papan Top 50
    EXPIRED --> [*] : Keluar dari papan Top 50
```

Status papan hanya mengatur **kelayakan entry**. Pelacakan hasil sinyal (sudah terisi atau belum, kena TP/SL) berjalan terpisah di forward-test (5.7).

#### Rumus Deterministik Live Entry Validity (Contoh Arah LONG; Simetris untuk SHORT)
Misalkan harga live saat ini $P_{\text{now}}$, zona entry $[E_{\min}, E_{\max}]$, Stop Loss $SL$, Target Pertama $TP_1$, dan batas MISSED $M = E_{\max} + 0.45\,(TP_1 - E_{\max})$. Aturan dievaluasi berurutan; aturan pertama yang cocok berlaku:
1. **`INVALIDATED`:** $P_{\text{now}} \le SL$.
2. **`MISSED`:** $P_{\text{now}} \ge M$ (termasuk bila sudah menyentuh $TP_1$).
3. **`EXPIRED`:** `now() > expires_at`.
4. **`IDEAL`:** $SL + 0.35\,(E_{\min} - SL) < P_{\text{now}} \le E_{\max}$. Karena 1R dihitung dari $E_{\max}$, *Live R:R* di seluruh rentang ini otomatis $\ge 1.5$.
5. **`LATE / CHASING`:** $E_{\max} < P_{\text{now}} < M$ → UI menampilkan badge kuning **`LATE`** disertai **`Live R:R: 1 : X.X`** dan **`+X.X% di atas zona entry`** (dihitung di browser).
6. **Dekat SL:** $SL < P_{\text{now}} \le SL + 0.35\,(E_{\min} - SL)$ → status di database tetap `IDEAL`, tetapi UI menampilkan peringatan **`Dekat SL — tidak disarankan masuk`**.

- **Deteksi sentuhan:** SL, TP1, dan batas MISSED dicek terhadap **high/low candle** sejak pengecekan terakhir (bukan hanya harga terakhir), agar ekor candle tidak terlewat. Kripto dicek per update WebSocket; IDX per batch (ikut delay data).
- **Penulisan ke database:** hanya saat status berubah (`validity_status`, `status_changed_at`, serta `live_rr` & `price_deviation_pct` pada saat perubahan itu).

#### Aturan Penerbitan & Dedup
- Tidak ada sinyal baru untuk kombinasi `(aset, strategi, arah)` yang masih punya sinyal `IDEAL`/`LATE`. Setelah sinyal berakhir, berlaku cooldown di tabel 5.2.
- Papan, Inbox, dan Telegram menampilkan 1 sinyal terbaik per aset (lihat 5.1).

#### Mekanisme "Ambil Trade" (Active Trade Lock)
- Ketika pengguna mengklik **"Ambil Trade"** pada kartu sinyal (baik saat status `IDEAL` maupun `LATE`), modal konfirmasi muncul dengan nilai default dari snapshot sinyal (`actual_entry_price = P_now` atau editable, `locked_sl`, `locked_tp1`, `locked_tp2`, `locked_tp3`, serta kalkulator *position sizing* berdasarkan modal & % risiko).
  - **Kripto:** input leverage (default 1x). Kalkulator menampilkan estimasi harga likuidasi dan **memblokir konfirmasi jika harga likuidasi lebih dekat dari SL** (user harus menurunkan leverage).
  - **IDX:** ukuran posisi dibulatkan ke bawah per lot (1 lot = 100 lembar).
- Setelah dikonfirmasi, baris baru dibuat di tabel `active_trades` milik `user_id`.
- **Jaminan Integritas:** Data di `active_trades` **terisolasi penuh** dari tabel `signals`. Jika muncul sinyal baru (atau sinyal berlawanan) pada aset yang sama, posisi di `active_trades` **tidak akan pernah berubah atau ter-reset**; sistem hanya mengirim peringatan non-destruktif agar pengguna memutuskan sendiri untuk *trailing stop* atau *close manual*.
- **Status Active Trade:** `OPEN`, `HIT_TP1`, dan `HIT_TP2` adalah status **berjalan** (posisi tetap dipantau untuk TP berikutnya & SL). `HIT_TP3`, `HIT_SL`, dan `CLOSED_MANUAL` adalah status akhir. Engine hanya mengirim alert; tidak ada penutupan posisi otomatis.

#### Definisi Reversal Warning (Kripto) & Exit Warning (IDX)
Dicek untuk setiap posisi berstatus berjalan, dikirim sekali per kejadian (mengikuti cooldown strategi posisi):
1. **Sinyal berlawanan:** terbit sinyal arah berlawanan pada aset yang sama dengan `Skor >= 65` dan Exec TF sama atau lebih besar dari Exec TF posisi (khusus Kripto).
2. **Tren konfirmasi berbalik:** pada candle close Confirm TF posisi, status tren berubah melawan posisi (EMA 20 memotong EMA 50 berlawanan arah).
3. **Struktur patah:** candle Exec TF ditutup menembus zona S&R yang menjadi dasar entry (zona Support untuk LONG).
4. **Khusus IDX (`Exit Warning`):** kondisi 2 dan 3, ditambah pola bearish kuat (Bearish Engulfing / Evening Star) di zona Resistance pada `1D`.

Peringatan hanya mengisi `has_reversal_warning` + `reversal_note` dan mengirim alert. Angka yang terkunci tidak pernah berubah.

### 5.7 Auto Forward-Test Tracker & CLI Local Backtester
Forward-test dan backtester memakai **modul evaluasi yang sama** (`engine/evaluation/`) untuk fill, exit, biaya, dan perhitungan R, sehingga hasil keduanya bisa dibandingkan langsung.

#### A. Aturan Forward-Test (Shadow Tracking Semua Sinyal)
1. **Fill (sinyal dianggap terisi):** harga masuk Entry Zone sebelum TTL entry habis, dievaluasi mulai dari data yang tersedia **setelah** `created_at` (bukan sejak `candle_time`, agar delay data IDX ikut diperhitungkan).
   - Harga fill LONG: harga *open* jika candle dibuka di dalam zona; `E_max` jika harga turun masuk zona dari atas; harga *open* jika candle dibuka di bawah `E_min` tetapi masih di atas SL.
   - Sinyal yang berakhir `MISSED`, `EXPIRED`, atau `INVALIDATED` **sebelum terisi** dicatat sebagai `NO_FILL` dan **tidak dihitung** sebagai menang maupun kalah.
2. **Exit bertahap:** 1/3 posisi ditutup di TP1, 1/3 di TP2, 1/3 di TP3. Setelah TP1 tersentuh, SL untuk sisa posisi digeser ke harga fill (*break-even*).
3. **Hasil (contoh bila fill tepat di `E_max`, sebelum biaya):**

   | Urutan Kejadian | Outcome | R |
   |---|---|---|
   | SL tersentuh sebelum TP1 | `SL` | −1.00 |
   | TP1 → kembali ke harga fill | `TP1_BE` | +0.50 |
   | TP1 → TP2 → kembali ke harga fill | `TP2_BE` | +1.33 |
   | TP1 → TP2 → TP3 | `TP3` | +2.67 |
   | Batas tahan posisi habis | `TIMEOUT` | dihitung dari harga terakhir |

   Secara umum `gross_r` dihitung dari harga fill aktual: `R_unit = fill − SL`, dan setiap 1/3 posisi menyumbang `(harga exit − fill) ÷ R_unit ÷ 3`.
4. **SL & TP di candle yang sama:** dianggap **SL tersentuh lebih dulu** (asumsi konservatif). Resolusi pengecekan: candle terkecil yang tersedia (Kripto `5m`; IDX `15m` saat sesi, `1D` untuk sinyal EOD).
5. **Biaya transaksi:** dikurangkan dari setiap hasil dan dicatat di `fees_r`; `realized_r = gross_r − fees_r`. Nilai default ada di Lampiran A.6 dan bisa disesuaikan dengan fee akun/broker.
6. **Batas tahan posisi (max holding):** Scalping 4 jam · Intraday 24 jam (Kripto) / tutup sesi hari yang sama (IDX) · Breakout 5 hari (Kripto) / 5 hari bursa (IDX) · Swing 20 hari (Kripto) / 20 hari bursa (IDX). Setelah batas ini, sisa posisi dianggap ditutup di harga terakhir (`TIMEOUT`).
7. **Metrik di halaman Performance Analytics:** Fill Rate, Win Rate (`realized_r > 0`, hanya dari sinyal terisi), Profit Factor, rata-rata R bersih, Max Drawdown (dalam R), kurva kumulatif R, dan kalibrasi Skor vs Win Rate (bucket 65–74, 75–84, 85+). Semua bisa dipecah per Pasar, per Strategi, dan per `strategy_version`.

#### B. CLI Local Backtester (`python -m engine.backtest`)
- Menjalankan modul `strategies/` dan `evaluation/` yang **sama persis** dengan live engine pada OHLCV historis lokal, contoh: `--market crypto --symbol BTCUSDT --strategy breakout --days 180 --mode technical`. Output: Win Rate, Profit Factor, Expectancy, Max Drawdown, dan Sharpe di terminal/CSV.
- **Batasan riwayat data (wajib dipahami sebelum menilai hasil):**
  - **Kripto, mode Teknikal:** OHLCV Binance tersedia panjang → semua strategi bisa diuji.
  - **Kripto, mode Sentimen/Gabungan:** riwayat OI & Long/Short Ratio dari API hanya ±30 hari → hanya bisa diuji untuk periode yang snapshot-nya sudah disimpan Local Runner.
  - **IDX intraday:** data Yahoo `≤ 90m` hanya 60 hari dan `1H` hanya 730 hari → Scalping/Intraday IDX hanya bisa diuji sepanjang data yang tersedia atau sudah diakumulasi lokal.
  - **IDX, mode Fundamental/Gabungan:** Yahoo hanya memberi angka fundamental terkini → hanya diuji memakai snapshot fundamental yang disimpan Local Runner (tanpa memakai data "masa depan").
- **Anti look-ahead:** pivot S&R dipakai setelah *N* bar kanannya tertutup, TF konfirmasi/bias memakai candle yang sudah final, dan fill dimulai dari candle setelah sinyal terbit.
- Kalibrasi parameter memakai *out-of-sample split* (mis. 70/30) di beberapa rezim pasar (bull, bear, sideways); setiap perubahan parameter menaikkan `strategy_version`.

---

## 6. Sistem Notifikasi Gratis & Anti-Spam (3 Kanal di MVP)

### 6.1 In-App Inbox (Wajib / Prioritas)
- Menampung sinyal baru yang lolos ambang papan (`Skor >= 65`) **dan menjadi sinyal terbaik asetnya** (aturan 1 aset = 1 baris, memakai skor Mode Gabungan), update status Active Trade (`TP1/TP2/TP3/SL/Reversal Warning/Exit Warning`), dan peringatan sistem.
- Update instan lewat Supabase Realtime dengan filter tab (`Semua`, `Kripto`, `Saham IDX`, `Active Trade Alerts`), penanda `Belum Dibaca`, dan klik langsung membuka detail chart & sinyal.

### 6.2 Telegram Bot Gratis (`@BotFather`)
- **Biaya:** Rp 0 (Telegram Bot API gratis tanpa batas pesan wajar untuk penggunaan pribadi/tim kecil).
- **Apa yang Dikirim ke Telegram (Selektif Anti-Banjir):**
  1. **High-Score Signal Alert:** Default hanya mengirim sinyal baru dengan `Skor >= 75` yang menjadi sinyal terbaik asetnya. Ambang bisa diubah user di Settings per market & per strategi (tabel `user_alert_rules`).
  2. **Active Trade Alerts (Prioritas Tertinggi):** Selalu dikirim ketika trade yang diklik "Ambil Trade" menyentuh `TP1`, `TP2`, `TP3`, `SL`, atau muncul `Reversal Warning` / `Exit Warning`.
- **Aturan Anti-Spam:**
  - **Per-Asset Strategy Cooldown:** Mengikuti tabel Section 5.2 (Scalping 30m, Intraday 2h, Breakout 4h, Swing 24h) per kombinasi `(asset_id, strategy_type, direction)`.
  - **Hourly Rate Cap:** Maksimal N notif sinyal baru per jam (default: 10/jam; Active Trade alert dikecualikan dari cap).
  - **Quiet Hours (Jam Tenang):** Dapat diatur user (mis. `23:00–06:00 WIB`). Sinyal baru ditahan/hanya masuk Inbox, sementara **alert SL/TP Active Trade** punya toggle "Bypass Quiet Hours". Jam tenang mengikuti zona waktu di `user_preferences.timezone`.
  - **Log Notifikasi:** Setiap pesan yang terkirim dicatat di `notification_log`, sehingga cooldown & hourly cap tetap berlaku walaupun Local Runner restart.
- **Format Pesan Telegram:**
  ```text
  🟢 [KRIPTO • BREAKOUT • LONG] SOL/USDT Perp (1H)
  ⭐ Skor: 84/100 | Status: IDEAL (Baru terbit)
  🕒 Candle: 14:00 WIB | Terbit: 14:00:08 WIB

  🎯 Entry Zone : $142.20 - $143.10
  🛑 Stop Loss  : $139.40 (-2.6% dari batas atas zona)
  ✅ TP1 (1.5R) : $148.65 | TP2: $152.35 | TP3: $157.90

  📊 Alasan:
  • MTF Align (1D Uptrend + 4H Uptrend + 1H Breakout Box)
  • Volume Surge 2.1x MA20
  • Sentimen: Funding +0.01% (Sehat), OI +4.2%
  🔗 Buka Chart & Ambil Trade: https://app-kamu.vercel.app/signal/<id>
  ⚠️ Alat bantu analisa pribadi, bukan rekomendasi investasi.
  ```

### 6.3 Daily Email Briefing — "IDX Next-Day Buy Plan" (100% Gratis)
- **Tujuan:** Memberikan rencana beli saham IDX yang matang untuk hari bursa **berikutnya**, bukan sekadar rekap saham yang sudah naik hari ini.
- **Jadwal Pengiriman:** Otomatis pukul **18:00 WIB** pada setiap hari bursa menurut `market_calendar`, setelah *EOD Full IDX Screener* selesai. Judul email menyebut tanggal **hari bursa berikutnya** (mis. email hari Jumat berisi rencana untuk Senin; hari libur dilewati). Tersedia opsi kirim ulang/ringkasan pagi pukul **07:30 WIB** sebelum pre-opening.
- **Jalur Pengiriman Rp 0:** Menggunakan **Resend Free Tier** (3.000 email/bulan, 100 email/hari gratis) atau **Brevo Free Tier** (300 email/hari) atau **Gmail SMTP (App Password) / Google Apps Script Webhook** — dikonfigurasi lewat interface `EmailProvider` yang mudah diganti via `.env`.
- **Isi Email HTML (Rapi & Responsif di HP):**
  1. **Ringkasan Kondisi IHSG (`^JKSE`) & Breadth Pasar:** Status tren IHSG (Bullish/Sideways/Bearish) dan jumlah emiten yang lolos filter ketat hari ini.
  2. **Daftar Hingga Top 50 Saham IDX untuk Rencana Beli Besok** (1 saham = 1 baris, terurut berdasarkan Skor Gabungan Teknikal + Fundamental, bebas FCA, dan menghormati preferensi filter Syariah ISSI user), dikelompokkan berdasarkan tipe setup (**Swing / Hold** dan **Breakout**). Setup Intraday tidak dimasukkan karena sinyalnya terbit dari candle `1H` saat sesi berjalan.
  3. Setiap baris memuat: **Kode Emiten**, **Harga Close Hari Ini**, **Skor Gabungan (Tech / Fund)**, **Rencana Entry Zone Besok**, **SL**, **TP1–TP3**, **R:R**, **Batas Batal** (rencana batal jika harga pembukaan sudah di atas batas MISSED atau di bawah SL), **Ringkasan Fundamental (PER / PBV / ROE)**, **1 kalimat Alasan Utama**, dan tombol/link **`Buka Chart`**.
  4. Footer disclaimer: *Alat bantu analisa pribadi, bukan rekomendasi investasi.*

---

## 7. Spesifikasi UI/UX & Live Chart (`KLineChart`)

### 7.1 Struktur Navigasi & Halaman Utama
1. **Top Global Bar:**
   - Switcher Section utama yang tegas: **`KRIPTO (24/7)`** vs **`SAHAM IDX (BEI)`**.
   - Indikator status Local Runner: titik hijau **`Engine Live (14s ago)`** atau kuning **`Engine Offline`** + indikator status bursa IDX (`Pre-Open` / `Open` / `Break` / `Pre-Close` / `Closed` / `Libur`).
   - Tombol **`Inbox`** (dengan badge angka unread) & menu **`Active Trades`**, **`Performance`**, **`Settings`**.
2. **Halaman Utama — Dynamic Top 50 Signal Board (Split View di Desktop, Tab di Mobile):**
   - **Filter Bar:**
     - Metode: `Gabungan` | `Teknikal` | `Sentimen` (Kripto) / `Fundamental` (IDX)
     - Tipe Trading: `Semua` | `Scalping` | `Intraday` | `Breakout` | `Swing`
     - Arah (khusus Kripto): `LONG saja` | `LONG & SHORT` (harga acuan: Binance Perpetual)
     - Filter IDX: `Hanya Syariah (ISSI)` toggle, `Sektor`
     - Kelayakan Entry: `Hanya IDEAL` | `IDEAL + LATE` | `Termasuk Riwayat Expired`
     - Slider Skor Minimum (`65`–`95`)
   - **Tabel/Grid Daftar (Up to 50 aset, 1 aset = 1 baris):**
     - Kolom ringkas: Rank, Simbol + Mini Sparkline SVG (ringan), Strategi & TF, Arah, **Badge Freshness & Validity** (`IDEAL`, `LATE • Live R:R 1:1.3`, umur sinyal & delay candle), bar Skor (x/100), Entry Zone / SL / TP1, serta tombol cepat **`Buka Chart`** dan **`Ambil Trade`**.
   - **Tab Pinned / My Watchlist:** Daftar aset favorit pribadi di luar Top 50 beserta status analisa terakhirnya (aset watchlist selalu dianalisa; yang tidak lolos filter likuiditas diberi badge `Likuiditas Rendah`).
3. **Halaman Detail Aset & Live Chart Workspace (`klinecharts/KLineChart`):**
   - **Toolbar Chart mirip TradingView (via `@klinecharts/pro`):** Timeframe switcher (Kripto: `5m`, `15m`, `1H`, `4H`, `1D`, `1W`; IDX: `5m` (beta), `15m`, `1H`, `1D`, `1W`), pemilih indikator bawaan (EMA, MA, BOLL, RSI, MACD, KDJ, VOL, dll), dan panel **Drawing Tools** (Trendline, Ray, Horizontal Line, Fibonacci Retracement, Price Channel; Rectangle dibuat sebagai custom overlay bila tidak tersedia bawaan). Kompatibilitas `@klinecharts/pro` dengan versi KLineChart diuji di Sprint 0; fallback: KLineChart inti + toolbar custom (Tailwind).
   - **Sumber Data Chart:** Kripto langsung dari Binance Futures (REST + WebSocket) dengan fallback snapshot Supabase Storage; IDX dari snapshot OHLCV di Supabase Storage + `assets.last_price` (lihat 3.2).
   - **Toggle Custom Signal Overlays (Programatik dari Engine):**
     - `[x] Auto Support & Resistance Zones` (blok semi-transparan hijau/merah)
     - `[x] Entry Zone, SL & TP1–TP3` (garis putus-putus berlabel harga & % jarak)
     - `[x] Signal Trigger Marker` (panah tepat di candle tempat sinyal terbit)
     - `[x] My Active Trade Lines` (jika user sedang memegang posisi terkunci di aset ini)
   - **Panel Kanan (Signal Card & Breakdown):**
     - Timer freshness real-time + status kelayakan entry (`IDEAL` / `LATE` / `MISSED`) + perbandingan R:R awal vs Live R:R.
     - **Rule Breakdown Transparan:** Daftar checklist aturan yang lulus/gagal (MTF, S&R, Pola, Volume, Sentimen/Fundamental).
     - **Panel Fundamental (khusus IDX):** Tabel rasio (PER, PBV, ROE, DER, EPS/Rev Growth, Dividen, kelengkapan data) + tombol edit manual cepat.
     - **Kalkulator Position Sizing & Tombol "Ambil Trade":** Masukkan modal & risiko (mis. 1% modal) -> hitung otomatis lot/unit -> klik **Kunci & Ambil Trade**. Kripto: input leverage (default 1x) + estimasi harga likuidasi; tombol konfirmasi diblokir bila likuidasi lebih dekat dari SL. IDX: dibulatkan ke lot (1 lot = 100 lembar).
4. **Halaman Active Trades & Trade Journal (`/trades`):**
   - Daftar posisi aktif yang terkunci permanen (Entry aktual, SL, TP1–TP3, Live Price, Floating PnL %, Progress Bar menuju SL/TP, badge jika ada `Reversal Warning`), tombol `Tutup Posisi / Edit Catatan`, dan riwayat trade selesai.
5. **Halaman Performance Analytics (`/performance`):**
   - Dashboard Auto Forward-Test: Fill Rate, Win Rate, Profit Factor, Total Sinyal, Rata-rata R bersih (setelah biaya), Max Drawdown, kalibrasi Skor vs Win Rate, breakdown per Pasar (Kripto vs IDX), per Tipe Strategi, dan per `strategy_version`.
6. **Halaman Settings & IDX Data Manager (`/settings`):**
   - Koneksi Telegram (`chat_id` + tombol "Kirim Test Message"), Email tujuan & jadwal IDX Next-Day Buy Plan, aturan alert Telegram per market & per strategi (skor minimum, on/off), konfigurasi Cooldown, Quiet Hours & zona waktu.
   - **Admin Data Manager (hanya akun di `app_admins`):** Upload CSV Fundamental IDX, Daftar Syariah (ISSI) / FCA, dan Kalender Libur Bursa, dengan template CSV siap unduh dan preview validasi sebelum simpan. Data berlaku global untuk semua user.

---

## 8. Desain Database PostgreSQL / Supabase (Multi-Tenant Ready)

### 8.1 Entity Relationship Diagram (ERD)

```mermaid
erDiagram
    assets ||--o{ signals : generates
    assets ||--o| idx_fundamentals : has
    assets ||--o{ user_watchlists : pinned_by
    signals ||--o| signal_performance : tracked_in
    signals ||--o{ active_trades : locked_into
    users ||--o{ user_watchlists : owns
    users ||--o{ active_trades : owns
    users ||--o{ inbox_notifications : receives
    users ||--o| user_preferences : configures
    users ||--o{ user_alert_rules : sets
    users ||--o{ notification_log : receives
    signals ||--o{ notification_log : notified_in
    assets ||--o{ idx_fundamental_overrides : overridden_by

    assets {
        uuid id PK
        text market "crypto | idx"
        text symbol UK "BTCUSDT | BBCA.JK"
        text display_name
        text sector
        boolean is_liquid
        boolean is_syariah
        boolean is_fca
        numeric last_price
        timestamptz last_price_at
    }

    signals {
        uuid id PK
        uuid asset_id FK
        text market
        text strategy_type "scalping | intraday | breakout | swing"
        text direction "LONG | SHORT"
        text timeframe
        text strategy_version
        numeric confidence_score
        numeric tech_score
        numeric context_score
        numeric entry_min
        numeric entry_max
        numeric stop_loss
        numeric tp1
        numeric tp2
        numeric tp3
        numeric initial_rr
        text validity_status "IDEAL | LATE | MISSED | INVALIDATED | EXPIRED"
        numeric live_rr
        timestamptz candle_time
        int data_delay_seconds
        timestamptz expires_at
        jsonb rule_breakdown
        jsonb chart_overlays
        timestamptz created_at
    }

    active_trades {
        uuid id PK
        uuid user_id FK
        uuid signal_id FK
        uuid asset_id FK
        text direction
        numeric actual_entry_price
        numeric locked_sl
        numeric locked_tp1
        numeric locked_tp2
        numeric locked_tp3
        numeric position_size
        numeric leverage
        text status "OPEN | HIT_TP1 | HIT_TP2 | HIT_TP3 | HIT_SL | CLOSED_MANUAL"
        boolean has_reversal_warning
        numeric realized_pnl_pct
        text notes
        timestamptz opened_at
        timestamptz closed_at
    }
```

### 8.2 Skema SQL Inti (Siap Pakai di Supabase Migration)

```sql
-- 0. Admin (akun yang boleh mengubah data global: override fundamental, ISSI/FCA, kalender bursa)
create table public.app_admins (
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
create table public.assets (
  id uuid primary key default gen_random_uuid(),
  market text not null check (market in ('crypto', 'idx')),
  instrument_type text not null check (instrument_type in ('perp', 'stock')), -- kripto: perpetual USDⓈ-M; idx: saham
  symbol text not null,                  -- contoh: 'BTCUSDT', 'BBCA.JK'
  base_code text not null,               -- contoh: 'BTC', 'BBCA'
  display_name text not null,
  sector text,
  tick_size numeric,                     -- kripto: dari exchangeInfo; idx: null (pakai tabel fraksi BEI)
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
create index idx_assets_market_liquid on public.assets (market, is_liquid, is_active);

-- 2. Fundamental Saham IDX (Shared Global; hasil merge oleh Local Runner: override manual > auto-fetch)
create table public.idx_fundamentals (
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
create table public.idx_fundamental_overrides (
  id uuid primary key default gen_random_uuid(),
  asset_id uuid not null references public.assets(id) on delete cascade,
  fiscal_period text not null,           -- contoh: '2026-Q3'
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
create table public.idx_reference_lists (
  list_type text not null check (list_type in ('ISSI', 'FCA')),
  base_code text not null,               -- kode emiten, contoh: 'BBCA'
  effective_date date not null,
  uploaded_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  primary key (list_type, base_code, effective_date)
);

-- 2d. Kalender Bursa (Global, tulis hanya admin). Cukup isi hari libur; Sabtu-Minggu otomatis bukan hari bursa
create table public.market_calendar (
  market text not null default 'idx' check (market in ('idx')),
  date date not null,
  is_trading_day boolean not null default false,
  note text,                             -- contoh: 'Libur Idul Fitri', 'Cuti Bersama'
  primary key (market, date)
);

-- 3. Snapshot Sentimen Kripto Terkini (Shared Global; riwayat disimpan lokal oleh Local Runner)
create table public.crypto_sentiments (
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
create table public.signals (
  id uuid primary key default gen_random_uuid(),
  asset_id uuid not null references public.assets(id) on delete cascade,
  market text not null check (market in ('crypto', 'idx')),
  strategy_type text not null check (strategy_type in ('scalping', 'intraday', 'breakout', 'swing')),
  direction text not null check (direction in ('LONG', 'SHORT')),
  timeframe text not null,               -- exec TF: '5m' | '15m' | '1h' | '4h' | '1d'
  strategy_version text not null,        -- versi strategy_params.yaml, contoh: 'v1.0.0'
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
  initial_rr numeric not null,           -- R:R ke TP1 dari harga entry terburuk (selalu >= 1.5)

  -- Status Kelayakan Entry (diupdate monitor HANYA saat status berubah)
  validity_status text not null default 'IDEAL'
    check (validity_status in ('IDEAL', 'LATE', 'MISSED', 'INVALIDATED', 'EXPIRED')),
  live_rr numeric,                       -- nilai saat status terakhir berubah; nilai live dihitung di browser
  price_deviation_pct numeric default 0,
  status_changed_at timestamptz,
  candle_time timestamptz not null,
  data_delay_seconds int not null default 0, -- diukur: created_at - waktu tutup candle
  expires_at timestamptz not null,

  -- Transparansi & Chart Overlay
  rule_breakdown jsonb not null,         -- detail checklist indikator/alasan + sub-skor
  chart_overlays jsonb not null,         -- zona S&R & koordinat pola untuk KLineChart
  is_next_day_plan boolean not null default false, -- true untuk EOD IDX Next-Day Plan
  created_at timestamptz not null default now()
);
create index idx_signals_active_board
  on public.signals (market, validity_status, confidence_score desc, created_at desc);
create index idx_signals_asset_active
  on public.signals (asset_id, validity_status);
create index idx_signals_cooldown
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

create trigger trg_signals_immutable
  before update on public.signals
  for each row execute function public.prevent_signal_plan_update();

-- 5. Forward-Test Performance Tracker (Shared Global) — aturan lengkap di Section 5.7
create table public.signal_performance (
  signal_id uuid primary key references public.signals(id) on delete cascade,
  outcome text not null default 'PENDING'
    check (outcome in ('PENDING', 'OPEN', 'NO_FILL', 'SL', 'TP1_BE', 'TP2_BE', 'TP3', 'TIMEOUT')),
  -- PENDING = menunggu fill; OPEN = sudah terisi & masih berjalan
  filled_at timestamptz,
  fill_price numeric,
  tp1_hit_at timestamptz,
  tp2_hit_at timestamptz,
  tp3_hit_at timestamptz,
  exit_at timestamptz,
  max_hold_until timestamptz,
  highest_r_reached numeric default 0,   -- pergerakan maksimum searah posisi, dalam R
  gross_r numeric,                       -- sebelum biaya
  fees_r numeric,                        -- biaya transaksi dalam R
  realized_r numeric,                    -- bersih = gross_r - fees_r
  resolved_at timestamptz,
  updated_at timestamptz not null default now()
);

-- 5b. Ringkasan Performa Bulanan (permanen; diisi sebelum sinyal lama dipangkas)
create table public.performance_summary (
  market text not null,
  strategy_type text not null,
  direction text not null,
  strategy_version text not null,
  period_month date not null,            -- tanggal 1 setiap bulan
  score_bucket text not null,            -- '65-74' | '75-84' | '85+'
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
create table public.active_trades (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  signal_id uuid references public.signals(id) on delete set null,
  asset_id uuid not null references public.assets(id) on delete cascade,
  market text not null check (market in ('crypto', 'idx')),
  strategy_type text not null,
  direction text not null check (direction in ('LONG', 'SHORT')),

  -- Angka Terkunci Permanen milik User
  actual_entry_price numeric not null,
  locked_sl numeric not null,
  locked_tp1 numeric not null,
  locked_tp2 numeric not null,
  locked_tp3 numeric not null,
  position_size numeric,                 -- lot (IDX) / unit kontrak (Kripto)
  leverage numeric not null default 1,   -- kripto; IDX selalu 1
  liquidation_price numeric,             -- estimasi saat konfirmasi (kripto)

  -- Live Tracking (OPEN, HIT_TP1, HIT_TP2 = masih berjalan; sisanya status akhir)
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
create index idx_active_trades_user_status on public.active_trades (user_id, status);

-- 7. Watchlist, Preferensi, Alert Rules, Inbox & Log Notifikasi (User-Scoped)
create table public.user_watchlists (
  user_id uuid not null references auth.users(id) on delete cascade,
  asset_id uuid not null references public.assets(id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (user_id, asset_id)
);

create table public.user_preferences (
  user_id uuid primary key references auth.users(id) on delete cascade,
  timezone text not null default 'Asia/Jakarta',
  telegram_chat_id text,
  telegram_enabled boolean not null default false,
  telegram_min_score int not null default 75,   -- default bila tidak ada aturan di user_alert_rules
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

create table public.user_alert_rules (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  market text not null check (market in ('crypto', 'idx')),
  strategy_type text check (strategy_type in ('scalping', 'intraday', 'breakout', 'swing')), -- null = semua strategi
  telegram_enabled boolean not null default true,
  telegram_min_score int not null default 75,
  unique nulls not distinct (user_id, market, strategy_type)
);

create table public.inbox_notifications (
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
create index idx_inbox_user_unread on public.inbox_notifications (user_id, is_read, created_at desc);

create table public.notification_log (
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
create index idx_notif_log_cooldown on public.notification_log (user_id, asset_id, strategy_type, direction, sent_at desc);
create index idx_notif_log_hourly on public.notification_log (user_id, channel, sent_at desc);

-- 8. System Health / Heartbeat Local Runner
create table public.system_health (
  service_name text primary key,         -- 'crypto_scanner' | 'idx_scanner' | 'trade_monitor' | 'maintenance'
  status text not null,
  meta jsonb,                            -- jumlah pair aktif, latency, delay data terukur, versi engine
  last_heartbeat_at timestamptz not null default now()
);

-- 9. Contoh Kebijakan RLS (pola lengkap untuk semua tabel ada di supabase/migrations)
alter table public.signals enable row level security;
create policy "signals_read" on public.signals
  for select to authenticated using (true);   -- tulis hanya lewat service_role (Local Runner)

alter table public.idx_fundamental_overrides enable row level security;
create policy "overrides_read" on public.idx_fundamental_overrides
  for select to authenticated using (true);
create policy "overrides_admin_write" on public.idx_fundamental_overrides
  for all to authenticated using (public.is_admin()) with check (public.is_admin());

alter table public.active_trades enable row level security;
create policy "trades_owner" on public.active_trades
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
```

### 8.3 Kebijakan Keamanan (RLS), Penyimpanan Gratis & Backup
- **RLS Supabase:**
  - **Tabel global hasil engine** (`assets`, `signals`, `idx_fundamentals`, `crypto_sentiments`, `signal_performance`, `performance_summary`, `system_health`): `SELECT` untuk authenticated users; `INSERT/UPDATE/DELETE` hanya `service_role` (Local Runner).
  - **Tabel global yang dikelola admin** (`idx_fundamental_overrides`, `idx_reference_lists`, `market_calendar`, `app_admins`): `SELECT` untuk authenticated users; tulis hanya jika `is_admin()`. Local Runner membaca tabel ini lalu menggabungkannya ke `idx_fundamentals` dan flag `is_syariah`/`is_fca` di `assets`.
  - **Tabel personal** (`active_trades`, `user_watchlists`, `user_preferences`, `user_alert_rules`, `inbox_notifications`, `notification_log`): akses dibatasi `auth.uid() = user_id`.
  - **Bucket Storage `ohlcv`:** privat; baca untuk authenticated users, tulis hanya `service_role`.
  - Kunci `service_role`/secret **hanya** ada di `.env` Local Runner, tidak pernah di frontend/Vercel.
- **Hemat Kuota Realtime & Egress:** Live R:R dihitung di browser; `signals` hanya di-update saat status berubah; `assets.last_price` & sparkline diperbarui maks. 1×/menit (Kripto) atau per batch (IDX) dan tidak di-subscribe lewat Realtime.
- **Auto-Pruning Job (Harian di Local Runner):**
  - Data OHLCV lengkap serta riwayat snapshot sentimen & fundamental **tidak disimpan di database Supabase**, melainkan di cache lokal SQLite/Parquet di perangkat Local Runner. Supabase Storage hanya berisi snapshot ringkas untuk chart (ditimpa setiap batch).
  - `inbox_notifications` yang sudah dibaca > 30 hari dan yang belum dibaca > 90 hari dihapus otomatis.
  - `notification_log` > 30 hari dihapus.
  - `signals` > 90 hari yang tidak terhubung ke `active_trades` **diringkas dulu ke `performance_summary`**, baru dihapus (beserta `signal_performance`-nya lewat cascade). Pemakaian DB ditargetkan stabil di ~20–80 MB.
- **Backup:** `pg_dump` mingguan oleh Local Runner (lihat 3.2) + seluruh file migrasi SQL di Git, sehingga database bisa dibangun ulang kapan saja. Uji restore minimal sekali sebelum MVP dinyatakan selesai.

---

## 9. Kontrak Data JSON, Struktur Proyek & Setup Local Runner

### 9.1 Contoh Kontrak `rule_breakdown` & `chart_overlays` (JSONB)
Contoh sinyal **IDX • Breakout • LONG** (Exec `1D`, Mode Gabungan = 80% teknikal + 20% fundamental). `weight_in_combined` adalah bobot kelompok tersebut dalam skor Mode Gabungan (total 100), sesuai rumus 5.4 dan rubrik Lampiran A.

```json
{
  "rule_breakdown": {
    "strategy_version": "v1.0.0",
    "method_scores": {
      "technical": 86.25,
      "context": 78,
      "combined": 84.6
    },
    "technical_sub_scores": {
      "mtf": 100,
      "sr_structure": 85,
      "momentum": 65,
      "pattern": 100,
      "volume": 80
    },
    "context_sub_scores": {
      "valuation": 75,
      "profitability": 85,
      "growth": 75,
      "health_div": 75,
      "completeness": "8/8"
    },
    "checks": [
      { "group": "MTF", "label": "1W uptrend + 1D EMA50 > EMA200, struktur HH/HL", "passed": true, "weight_in_combined": 20 },
      { "group": "S&R", "label": "Close menembus Resistance Rp 9.450 (3 sentuhan), ruang ke Major Resistance 1.9R", "passed": true, "weight_in_combined": 20 },
      { "group": "Momentum", "label": "RSI 68, MACD histogram positif & naik, ADX 22", "passed": true, "weight_in_combined": 16 },
      { "group": "Pattern", "label": "Bullish Marubozu + breakout Consolidation Box", "passed": true, "weight_in_combined": 12 },
      { "group": "Volume", "label": "Volume 1.9x MA20 (surge >= 1.8x terpenuhi), OBV naik", "passed": true, "weight_in_combined": 12 },
      { "group": "Fundamental", "label": "PER 14.2x, PBV 2.8x, ROE 21.4%, NPM 9%, EPS +11% & Rev +7% YoY, DER 1.3x, Div 4.2%", "passed": true, "weight_in_combined": 20 }
    ]
  },
  "chart_overlays": {
    "support_zones": [{ "low": 9100, "high": 9200, "strength": 4 }],
    "resistance_zones": [{ "low": 9850, "high": 9950, "strength": 3 }],
    "signal_candle_ts": 1797674400000,
    "pattern_points": [
      { "ts": 1797501600000, "price": 9450 },
      { "ts": 1797674400000, "price": 9525 }
    ]
  }
}
```

### 9.2 Struktur Monorepo (AI-Friendly)

```text
auto-signal-trading/
├── AGENTS.md                         # Aturan kerja untuk AI coding agent: ringkasan PRD, konvensi, cara menjalankan test
├── docs/
│   └── PRD.md                        # Dokumen ini (sumber kebenaran untuk AI agent)
├── web/                              # Next.js App Router (Deploy ke Vercel Hobby)
│   ├── src/
│   │   ├── app/                      # Halaman: /, /crypto, /idx, /signal/[id], /trades, /performance, /settings (termasuk Admin Data Manager)
│   │   ├── components/
│   │   │   ├── chart/                # Wrapper KLineChart / @klinecharts/pro + Custom Overlays (S&R, Entry/SL/TP)
│   │   │   ├── board/                # Dynamic Top 50 Table (1 aset = 1 baris), Filter Bar, Freshness Badge
│   │   │   ├── trades/               # Modal "Ambil Trade", Position Calculator (leverage & likuidasi), Active Trade Card
│   │   │   └── inbox/                # Realtime Inbox Drawer
│   │   └── lib/                      # Supabase client, Binance Futures WS hook, live R:R & validity (port dari engine), fraksi harga IDX
├── engine/                           # Python 3.12 Local Runner + CLI Backtester
│   ├── config/                       # strategy_params.yaml (Lampiran A), jadwal sesi BEI, default biaya
│   ├── providers/                    # binance_futures_provider.py, bybit_linear_provider.py, yfinance_idx.py, sentiment_provider.py
│   ├── indicators/                   # sr_detector.py, candlestick_patterns.py, chart_patterns.py, mtf_analyzer.py
│   ├── strategies/                   # scalping.py, intraday.py, breakout.py, swing.py, scorer.py, risk_manager.py
│   ├── evaluation/                   # fill, exit bertahap, biaya, R — dipakai forward-test DAN backtester
│   ├── runners/                      # crypto_runner.py (24/7 WS), idx_runner.py (sesi + EOD), trade_monitor.py, maintenance.py (snapshot, prune, summary, backup)
│   ├── notifications/                # telegram_bot.py, email_digest.py (IDX Next-Day Buy Plan), cooldown.py
│   ├── backtest/                     # cli.py (memakai modul strategies/ & evaluation/ yang sama persis!)
│   ├── storage/                      # supabase_repo.py, storage_uploader.py, local_ohlcv_cache.py, local_snapshots.py (SQLite/Parquet)
│   ├── tests/                        # Golden test: validity state machine, fraksi harga, rubrik skor, fill/exit/R
│   └── Dockerfile
├── supabase/
│   └── migrations/                   # File SQL migrasi, RLS policies, trigger
└── docker-compose.yml                # 1 perintah jalankan Local Runner 24/7 (restart: unless-stopped)
```

### 9.3 Konfigurasi Environment (`.env`, tidak pernah di-commit ke Git)

| Variabel | Dipakai di | Keterangan |
|---|---|---|
| `SUPABASE_URL` | engine | URL project Supabase |
| `SUPABASE_SERVICE_ROLE_KEY` | **engine saja** | Kunci *service_role/secret* yang melewati RLS. Jangan pernah dipasang di web/Vercel atau ditempel ke chat AI |
| `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY` | web (Vercel) | Kunci publik (*anon/publishable*), aman karena dilindungi RLS |
| `TELEGRAM_BOT_TOKEN` | engine | Token bot dari BotFather |
| `EMAIL_PROVIDER`, `RESEND_API_KEY` atau `SMTP_*` | engine | Implementasi `EmailProvider` (Resend / Brevo / Gmail SMTP App Password) |
| `EMAIL_FROM` | engine | Alamat pengirim (tanpa verifikasi domain, Resend membatasi pengiriman ke email pemilik akun) |
| `APP_BASE_URL` | engine | URL aplikasi di Vercel untuk link di Telegram & email |
| `TZ=Asia/Jakarta` | engine | Zona waktu container |

---

## 10. Risiko Teknis, Mitigasi & Roadmap Implementasi

### 10.1 Matriks Risiko & Mitigasi

| Risiko | Dampak | Mitigasi dalam Arsitektur |
|---|---|---|
| **Yahoo Finance IDX rate-limit / gagal fetch intraday** | Sinyal intraday IDX terhenti sementara | Batching chunk 40–50 simbol + jeda + exponential backoff; fallback otomatis ke cache OHLCV lokal; turun otomatis ke `1H` saja bila error 429 berulang; uji beban di Sprint 0; alert status di `system_health`. |
| **Akses Binance diblokir di Indonesia / API berubah** | Scanner & chart kripto berhenti | Adapter `MarketDataProvider` + fallback Bybit Linear (status regulasinya serupa, jadi bukan jaminan); banner `Sumber data kripto tidak tersedia` di UI; fase lanjut: evaluasi adapter exchange lokal berizin. |
| **Listrik / internet perangkat Local Runner padam** | Scanner berhenti saat perangkat mati | Docker `restart: unless-stopped` + auto-start OS saat nyala kembali; UI web menampilkan status **`Engine Offline`** lewat Heartbeat; fase lanjut dapat tambah GitHub Actions backup khusus EOD Email IDX. |
| **Data Fundamental IDX dari Yahoo Finance kosong (`null`)** | Skor fundamental tidak akurat | Tampilkan indikator kelengkapan data (`completeness_ratio`), normalisasi bobot hanya pada metrik yang ada, dan sediakan **Import CSV Manual per kuartal** (admin). |
| **Banjir sinyal / spam notifikasi Kripto saat volatilitas tinggi** | Kelelahan notifikasi (*alert fatigue*) | Evaluasi hanya saat *candle close*, Strict Threshold (`Skor >= 65`), 1 aset = 1 baris, filter Telegram lebih tinggi (`Skor >= 75`), Cooldown per aset+strategi (tercatat di `notification_log`), Hourly Cap, dan Quiet Hours. |
| **Kuota Supabase Free (Realtime 2 juta pesan/bulan, egress 5 GB, DB 500 MB)** | Realtime terputus / project dibatasi | Live R:R dihitung di browser, DB hanya ditulis saat status berubah, pruning harian, cek halaman Usage Supabase setiap minggu. |
| **Kehilangan data (paket Free tanpa backup harian)** | Jurnal trade & statistik hilang | `pg_dump` mingguan oleh Local Runner + file migrasi SQL di Git + uji restore. |
| **Overfitting algoritma sinyal** | Win rate live jauh lebih rendah dari ekspektasi | Uji kalibrasi menggunakan **CLI Local Backtester** di berbagai rezim pasar dengan *out-of-sample split*, forward-test yang sudah memperhitungkan biaya, dan statistik terpisah per `strategy_version`. |
| **Aplikasi dibuka ke publik tanpa izin** | Risiko hukum & pelanggaran ketentuan layanan | Tetap pemakaian pribadi; syarat lengkap di Section 10.4. |

### 10.2 Roadmap Implementasi Bertahap (Sprint Plan)

- **Sprint 0 — Persiapan & Uji Kelayakan (Spike):**
  - Siapkan akun (GitHub, Supabase, Vercel, Telegram Bot, Resend/Gmail SMTP) dan perangkat Local Runner yang menyala 24/7 dengan Docker.
  - Tulis `AGENTS.md` dan `engine/config/strategy_params.yaml` v1.0.0 dari Lampiran A.
  - Spike 1: unduh data `1H` + `15m` untuk ±250 emiten IDX via yfinance selama 1 hari bursa → catat delay nyata dan frekuensi error 429.
  - Spike 2: akses Binance USDⓈ-M REST/WebSocket dari jaringan Local Runner **dan** dari browser (cek CORS & blokir jaringan).
  - Spike 3: render `@klinecharts/pro` di Next.js + 1 custom overlay zona S&R.
  - Hasil spike menentukan penyesuaian sebelum Sprint 1 (mis. IDX intraday cukup `1H` saja).
- **Sprint 1 — Fondasi Data, DB & Local Runner Core:**
  - Migrasi SQL + RLS + Auth + bucket Storage `ohlcv`, tabel admin & `market_calendar`, serta kerangka monorepo (`web/` + `engine/` + `docker-compose.yml`).
  - `MarketDataProvider` (Binance Futures REST/WS + Yahoo Finance IDX batch + cache OHLCV lokal), 2-Stage Universe Pre-Screener, Heartbeat Reporter, dan **penyimpanan snapshot sentimen & fundamental lokal mulai hari ini**.
- **Sprint 2 — Engine Analisa Deterministik, Multi-Strategy & CLI Backtester:**
  - Indikator S&R otomatis (tanpa look-ahead), pola candlestick & chart, MTF alignment, rubrik skor Lampiran A, dan Risk Manager (Entry/SL/TP dari harga entry terburuk, batas SL, pembulatan fraksi BEI & `tickSize`).
  - Modul `evaluation/` (fill, exit bertahap, biaya, R) + **CLI Local Backtester** untuk 4 strategi; golden test untuk rubrik skor dan pembulatan harga.
- **Sprint 3 — Signal Lifecycle, Forward-Test & Active Trade Monitor:**
  - State machine validitas (5.6) + golden test (termasuk contoh angka di 6.2), aturan penerbitan & dedup, rotasi papan Top 50, Active Trade monitor (TP1–TP3/SL/Reversal & Exit Warning), forward-test tracker, `performance_summary`, pruning, dan backup.
- **Sprint 4 — Frontend Web App (Next.js + `KLineChart`):**
  - Dashboard Kripto & IDX (Top 50 dengan 1 aset = 1 baris, Filter Bar, Mini Sparkline, Tab Watchlist).
  - `KLineChart` / `@klinecharts/pro` + Direct Browser WS Kripto + snapshot Storage IDX + overlay otomatis (S&R, Entry/SL/TP, Active Trade lines).
  - Halaman Detail Sinyal (Rule Breakdown, Kalkulator Position Sizing dengan leverage & cek likuidasi, tombol "Ambil Trade"), Active Trades, Performance Analytics, Settings, dan Admin Data Manager.
- **Sprint 5 — Notifikasi Gratis (3 Kanal) & Hardening MVP:**
  - In-App Inbox Realtime, Telegram Bot (Cooldown via `notification_log` + Hourly Cap + Quiet Hours + alert rules), dan **Daily Email Briefing ("IDX Next-Day Buy Plan")** pukul 18:00 WIB berbasis `market_calendar`.
  - Pengujian end-to-end 7 hari *paper run*: kestabilan WebSocket 24/7, kuota Supabase (DB, Realtime, egress), akurasi fraksi harga IDX, anti-spam notifikasi, dan uji restore backup.

### 10.3 Definition of Done (Acceptance Criteria MVP)
1. Biaya operasional terbukti **Rp 0/bulan untuk pemakaian pribadi** (tanpa LLM API key dan tanpa langganan data/server berbayar).
2. Papan Kripto dan Saham IDX memindai universe penuh dan menampilkan **hingga 50 aset** (1 aset = 1 baris) dengan `Skor >= 65` dan `R:R >= 1:1.5`, otomatis menggeser sinyal yang sudah `MISSED`/`EXPIRED`/`INVALIDATED`.
3. Setiap sinyal menampilkan waktu terbit, waktu candle sumber, delay data terukur, status validitas real-time (`IDEAL`/`LATE`/dll), serta angka Entry/SL/TP yang **immutable** (perubahan ditolak trigger database).
4. Status `IDEAL` berlaku di seluruh Entry Zone (lolos golden test, termasuk contoh angka di Section 6.2).
5. Mengklik **"Ambil Trade"** mengunci posisi pada akun pengguna, tidak pernah tertimpa sinyal baru, memicu alert TP/SL/Reversal/Exit Warning, dan menolak leverage yang membuat harga likuidasi lebih dekat dari SL.
6. `KLineChart` berjalan lancar untuk Kripto (live) dan IDX (snapshot), dengan indikator bawaan, drawing tools manual, dan overlay sinyal otomatis.
7. Ketiga kanal notifikasi (**In-App Inbox, Telegram Bot ber-cooldown, dan Daily Email IDX Next-Day Buy Plan**) berjalan stabil otomatis; cooldown & hourly cap tetap berlaku setelah Local Runner restart.
8. Forward-test menghitung fill, exit bertahap, biaya, dan R sesuai Section 5.7, dan memberi hasil yang sama dengan backtester untuk data yang sama.
9. Backup mingguan berjalan dan sudah pernah diuji restore.

### 10.4 Batasan Pemakaian & Kepatuhan
- **Cakupan v1.x: alat bantu analisa pribadi** (pemilik + maks. tim kecil 1–3 orang yang mengelola dananya sendiri). Tidak ada fitur berbayar, pendaftaran publik, atau distribusi sinyal ke pihak lain.
- **Syarat sebelum dibuka ke publik atau berbayar (di luar cakupan MVP):**
  1. **Izin OJK:** POJK Nomor 6 Tahun 2026 mewajibkan izin penasihat investasi bagi pemberi rekomendasi produk pasar modal, dan membatasi rekomendasi aset kripto pada aset yang terdaftar di bursa kripto serta pelaku berizin OJK. Daftar "rencana beli" untuk publik perlu kajian hukum terlebih dahulu.
  2. **Hosting:** Vercel Hobby hanya untuk penggunaan pribadi non-komersial → perlu Vercel Pro. Pertimbangkan juga Supabase Pro (backup harian & tanpa pause).
  3. **Lisensi data:** data Yahoo Finance dan data bursa tidak untuk didistribusikan ulang → perlu vendor data berlisensi (adapter `MarketDataProvider` sudah disiapkan).
- **Disclaimer** tampil di footer web, pesan Telegram, dan email: *"Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan & risiko sepenuhnya milik pengguna."*

---

## Lampiran A — Parameter & Rubrik Skor Default (`strategy_params.yaml` v1.0.0)

> [!NOTE]
> Semua angka di bawah adalah **titik awal**, bukan hasil optimasi. Ubah hanya setelah diuji lewat CLI Backtester atau forward-test, dan naikkan `strategy_version` setiap kali ada perubahan. Rubrik ditulis untuk arah **LONG**; arah SHORT memakai cerminannya kecuali disebut lain.

### A.1 Indikator, Deteksi & Ambang Umum
| Parameter | Nilai Default |
|---|---|
| EMA | 9 & 21 (Scalping) · 20 & 50 (status tren) · 50 & 200 (tren jangka panjang) |
| RSI / MACD / ADX / ATR | RSI(14) · MACD(12, 26, 9) · ADX(14) · ATR(14) pada TF yang sedang dihitung |
| Volume | MA(20) volume · OBV slope 10 bar |
| Pivot swing | N = 5 bar kiri & kanan; pivot valid setelah 5 bar kanan tertutup |
| Lookback S&R | 300 bar per TF |
| Merge zona S&R | radius 0.5 × ATR(14) |
| Major S&R | zona di Confirm/Bias TF dengan ≥ 3 sentuhan |
| Status tren per TF | `UP`: EMA20 > EMA50 dan close > EMA50 · `DOWN`: EMA20 < EMA50 dan close < EMA50 · selain itu `NEUTRAL` |
| Entry Zone | 0.25 × ATR(14) dari close |
| Buffer SL | 0.5 × ATR(14) di luar swing low/high |
| Batas MISSED | 45% jarak `E_max` → TP1 |
| Batas "Dekat SL" | 35% jarak SL → `E_min` |
| Stage-1 Kripto | Volume 24h ≥ $5 juta, status kontrak `TRADING`, bukan stablecoin |
| Stage-1 IDX | Rata-rata nilai transaksi 20 hari ≥ Rp 1 miliar, harga > Rp 50, bukan FCA |
| Notifikasi | Telegram skor minimum 75 · maks. 10 sinyal/jam · Quiet Hours 23:00–06:00 |

### A.2 Rasio Pola Candlestick
`c1` = candle sebelumnya, `c2` = candle trigger (untuk pola 3 candle: `c1`, `c2`, `c3` = trigger).

| Pola | Syarat |
|---|---|
| Bullish Engulfing | `c1` bearish; `c2` bullish dengan body ≥ body `c1`; open `c2` ≤ close `c1` dan close `c2` ≥ open `c1`; body `c2` ≥ 50% range |
| Bearish Engulfing | cermin Bullish Engulfing |
| Hammer / Pin Bar (bullish) | wick bawah ≥ 2× body dan ≥ 60% range; wick atas ≤ 25% range |
| Shooting Star (bearish) | cermin Hammer |
| Morning Star | `c1` bearish dengan body ≥ 0.6 × ATR; body `c2` ≤ 30% body `c1`; `c3` bullish dan close > titik tengah body `c1` |
| Evening Star | cermin Morning Star |
| Inside Bar Breakout | high `c2` < high `c1` dan low `c2` > low `c1`; close `c3` > high `c1` (LONG) / < low `c1` (SHORT) |
| Marubozu | body ≥ 85% range |

Pola **kuat** = Engulfing, Morning/Evening Star, Marubozu, atau Pin Bar yang terjadi di zona S&R. Pola **lemah** = Inside Bar Breakout atau Pin Bar di luar zona.

### A.3 Rubrik Sub-Skor Teknikal (maks. 100 per komponen)
| Komponen | Kondisi → Poin |
|---|---|
| **S_MTF** | Bias TF: searah 40 · netral 20 · berlawanan 0. Confirm TF: 35 / 17 / 0. Exec TF: 25 / 12 / 0. Jika Bias TF berlawanan, S_MTF dibatasi maks. 30 (kecuali setup reversal di Major S&R). |
| **S_SR_Structure** | Posisi entry: memantul di zona pendukung atau close menembus zona (Breakout) 40 · ≤ 1 ATR dari zona 25 · lainnya 0. Ruang ke zona berlawanan terdekat: ≥ 2.5R 40 · 1.5–2.5R 25 (< 1.5R → sinyal ditolak). Kekuatan zona: ≥ 3 sentuhan 20 · 2 sentuhan 10 · 1 sentuhan 0. |
| **S_Momentum** | RSI: 45–65 & naik, atau naik dari < 35 → 35 · 65–75 → 15 · > 75 → 0 (SHORT: 35–55 & turun, atau turun dari > 65 → 35 · 25–35 → 15 · < 25 → 0). MACD histogram searah & menguat 35 · searah & datar 20 · berlawanan tapi melemah 15 · lainnya 0. ADX ≥ 25 → 30 · 20–25 → 15 · < 20 → 0 (Breakout dari box: ADX naik dari < 20 → 20). Divergensi RSI/MACD terkonfirmasi (Swing): +15. Total dibatasi 100. |
| **S_Pattern** | Pola candlestick kuat 60 · lemah 30 · tidak ada 0; ditambah pola chart terkonfirmasi 40. Total dibatasi 100. |
| **S_Volume** | Rasio volume/MA20: ≥ 2.0× → 70 · 1.5–2.0× → 50 · 1.2–1.5× → 30 · < 1.2× → 0; ditambah OBV slope searah 30. Gerbang minimum per strategi: Scalping 1.2×, Intraday 1.3×, **Breakout 1.8× (wajib)**, Swing 1.0×. |

### A.4 Rubrik Sentimen Kripto
"Harga naik / turun / datar" = perubahan 24 jam > +1% / < −1% / di antaranya.

| Komponen | LONG | SHORT |
|---|---|---|
| **S_Funding** | −0.03% s/d +0.01% → 100 · +0.01% s/d +0.03% → 70 · +0.03% s/d +0.08% → 40 · > +0.08% → 0 · < −0.03% (short ramai, potensi squeeze) → 80 | −0.01% s/d +0.03% → 100 · −0.03% s/d −0.01% → 70 · −0.08% s/d −0.03% → 40 · < −0.08% → 0 · > +0.03% (long ramai, potensi long squeeze) → 80 |
| **S_OI_Flow** | Harga naik & OI naik → 100 · harga datar & OI naik → 50 · harga naik & OI turun → 40 · harga turun & OI naik → 0 | Harga turun & OI naik → 100 · harga datar & OI naik → 50 · harga turun & OI turun → 40 · harga naik & OI naik → 0 |
| **S_LongShort** | Rasio < 1.0 → 100 · 1.0–1.5 → 70 · 1.5–2.5 → 40 · > 2.5 → 10 | Rasio > 2.5 → 100 · 1.5–2.5 → 70 · 1.0–1.5 → 40 · < 1.0 → 10 |
| **S_FearGreed** | 20–60 → 100 · < 20 → 80 · 60–75 → 50 · > 75 → 20 | 40–80 → 100 · > 80 → 80 · 25–40 → 50 · < 25 → 20 |

### A.5 Rubrik Fundamental IDX
| Metrik | Kondisi → Poin |
|---|---|
| PER | 0 < PER ≤ 15 → 100 · 15–25 → 60 · > 25 → 25 · ≤ 0 (rugi) → 0 |
| PBV | ≤ 2.0 → 100 · 2.0–4.0 → 50 · > 4.0 → 20 |
| ROE | ≥ 12% → 100 · 8–12% → 60 · 0–8% → 30 · < 0 → 0 |
| NPM | ≥ 15% → 100 · 8–15% → 70 · 0–8% → 40 · < 0 → 0 |
| EPS Growth YoY | ≥ 20% → 100 · 10–20% → 80 · 0–10% → 50 · < 0 → 10 |
| Revenue Growth YoY | ≥ 15% → 100 · 5–15% → 70 · 0–5% → 40 · < 0 → 10 |
| DER | ≤ 1.0 → 100 · 1.0–2.0 → 50 · > 2.0 → 10 · **sektor perbankan: tidak dinilai** |
| Dividend Yield | ≥ 4% → 100 · 2–4% → 70 · 0–2% → 40 · tidak membagi dividen → 20 |

Sub-skor: `S_Valuation` = rata-rata(PER, PBV) · `S_Profitability` = rata-rata(ROE, NPM) · `S_Growth` = rata-rata(EPS, Revenue) · `S_Health_Div` = rata-rata(DER, Dividend). Metrik `null` dikeluarkan dari rata-rata (lihat 5.4-C).

### A.6 Risiko, Waktu & Biaya per Strategi
| Strategi | Batas Jarak SL | TTL Entry | Max Holding (forward-test) |
|---|---|---|---|
| Scalping | 0.4% – 1.5% | 30 menit | 4 jam |
| Intraday | 0.8% – 3.0% | 2 jam (Kripto) / 3 jam bursa (IDX) | 24 jam (Kripto) / tutup sesi hari itu (IDX) |
| Breakout | 1.0% – 5.0% | 4 jam (Kripto) / 1 hari bursa (IDX) | 5 hari (Kripto) / 5 hari bursa (IDX) |
| Swing | 3.0% – 8.0% | 48 jam (Kripto) / 3 hari bursa (IDX) | 20 hari (Kripto) / 20 hari bursa (IDX) |

| Biaya Default (sesuaikan dengan akun/broker) | Nilai |
|---|---|
| Kripto (perpetual, taker) | 0.05% per sisi + slippage 0.02% per sisi |
| IDX beli | 0.15% + slippage 1 fraksi harga |
| IDX jual | 0.25% (termasuk PPh final 0.1%) + slippage 1 fraksi harga |

Funding rate selama posisi kripto terbuka belum dihitung di v1 (dicatat sebagai keterbatasan forward-test).
