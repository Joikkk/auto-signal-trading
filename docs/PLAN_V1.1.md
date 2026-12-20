# Auto-Signal Trading — Rencana v1.1 (Gabungan)

**Top-Down MTF · Pullback ke Zona Confluence · Trigger Ketat · TP Dinamis · Rem Rezim · Skor Terkalibrasi**

| | |
|---|---|
| Simpan sebagai | `docs/PLAN_V1.1.md` |
| Menggantikan | `docs/OVERHAUL_V2.md` (hapus dari repo) dan teks "PLAN v1.1.0" sebelumnya |
| Hubungan dengan PRD | Addendum PRD v1.1. Kalau bertentangan, **dokumen ini yang berlaku** untuk item yang disebut di sini. |
| Tanggal | 20 Desember 2026 |
| Versi strategi | Tahap A: tidak naik versi · Tahap B: `v1.1.0` · Tahap C: `v1.2.0` · Tahap D: `v1.3.0` |

Label cakupan:

- **[BERSAMA]** berlaku untuk kripto dan IDX.
- **[KRIPTO]** hanya Binance USDⓈ-M perpetual, boleh LONG dan SHORT.
- **[IDX]** hanya saham BEI, **LONG saja**. Tidak boleh ada logika short di jalur IDX.

---

## Ringkasan untuk pemilik (non-teknis)

Rencana ini mengubah cara sistem mencari entry. Sebelumnya sistem masuk setelah ada candle besar. Sekarang sistem **menunggu harga turun kembali ke zona yang kuat**, lalu masuk saat ada candle konfirmasi. Setiap sinyal harus lolos 8 lapis saringan, berurutan:

1. **Kelayakan aset:** cukup likuid, data lengkap.
2. **Rezim pasar:** BTC atau IHSG tidak sedang jatuh tajam, funding kripto tidak ekstrem.
3. **Arah besar (Bias TF):** tren searah.
4. **Struktur & zona (Setup TF):** ada break of structure yang kuat, lalu zona pullback tempat Order Block, Fibonacci 0,5–0,618, dan Support/Resistance bertemu.
5. **Trigger (Exec TF):** harga menyentuh zona, lalu ada candle konfirmasi yang ukurannya wajar dan **tidak terlambat**.
6. **Rencana trade:** SL di luar struktur, TP di depan resistance berikutnya, R:R TP1 ≥ 1,5 setelah biaya.
7. **Veto:** terlalu jauh dari rata-rata, RSI ekstrem, terlalu banyak sinyal searah dalam satu jam, dan sejenisnya.
8. **Skor:** semua poin dihitung dengan aturan tertulis. Nanti skor ini **dikalibrasi** dengan data, supaya skor 80 benar-benar lebih sering menang daripada skor 65.

Urutan pengerjaannya:

1. **Tahap A** — perbaiki cara mengukur hasil dan backtester. Ini dikerjakan **lebih dulu**, karena tanpa ini kita tidak bisa tahu apakah v1.1 lebih baik.
2. **Tahap B** — bangun mesin v1.1 ini. Semua komponen bisa dinyalakan atau dimatikan.
3. **Uji per komponen.** Komponen yang tidak terbukti membantu dimatikan.
4. **Tahap C** — kalibrasi skor dengan data.
5. **Tahap D** — machine learning (opsional, kalau datanya cukup).

Yang **disesuaikan** dari plan v1.1 kamu ada di §2. Jumlah sinyal akan turun. Itu memang tujuannya: lebih sedikit, tapi lebih teliti.

---

## 0. Aturan kerja untuk AI agent

1. **Urutan pengerjaan:** Tahap A → B → (uji U1–U5) → C → D. Di dalam tahap, kerjakan per ID. **Satu ID = satu commit/PR kecil**, dengan ID di pesan commit.
2. **Setelah setiap ID**, jalankan:
   - `cd engine && pytest`
   - `cd engine && python -m compileall -q .`
   - kalau menyentuh web: `cd web && npm run build`
3. **Aturan yang tidak boleh dilanggar** (dari `AGENTS.md`):
   - Biaya runtime Rp 0, **tanpa memanggil API LLM saat runtime**.
   - Trade plan dan skor di `signals` immutable (trigger DB). Jangan diubah supaya plan bisa diedit.
   - **Anti-lookahead:** pivot sah setelah N bar kanan tutup. TF Setup/Bias hanya memakai candle yang sudah tutup pada waktu keputusan.
   - Secret hanya di `.env` Local Runner.
4. **Jalur lama tetap ada.** Pertahankan `evaluate_strategy` v1.0 dan tambahkan jalur baru `evaluate_strategy_v11`. Pilih jalur dengan `engine.pipeline: v1_0 | v1_1` di YAML, supaya backtester bisa membandingkan keduanya pada data yang sama.
5. **Feature flag wajib.** Setiap komponen baru yang menentukan apakah sinyal terbit harus punya flag di `strategy_params.yaml`, supaya bisa diuji on/off (U2). Default ditulis di setiap ID dan dirangkum di §12.
6. **Versi:**
   - Selama Tahap B dikerjakan, pakai `strategy_version: "v1.1.0-dev.N"`.
   - Naikkan N setiap kali logika sinyal berubah.
   - Jadikan `v1.1.0` saat rilis.
   - **Jangan hapus data lama.** Bedakan per versi.
7. **Transparansi:** setiap lapis saringan, setiap poin skor, dan setiap veto dicatat di `rule_breakdown` (§6.7, SC3).
8. **Kalau definisi di sini tidak jelas atau bertentangan dengan kode,** berhenti dan tulis catatan di PR. Jangan menebak.

---

## 1. Target dan metrik

| Metrik | Definisi | Peran |
|---|---|---|
| **Expectancy** | rata-rata `realized_r` setelah biaya, dari trade yang SELESAI | **Metrik utama** |
| **TP1-first rate** | trade yang menyentuh TP1 sebelum SL, dibagi trade yang menyentuh TP1 atau SL/TIMEOUT | Pembanding dengan baseline acak |
| **Baseline acak** | aturan SL/TP sama, entry di waktu acak (M5) | Batas minimum yang harus dikalahkan |
| **Kalibrasi skor** | bucket skor lebih tinggi menghasilkan TP1-first rate dan expectancy lebih tinggi | Ukuran "skor akurat" (E4) |
| Win rate | `realized_r > 0` | Sekunder, karena bias selama trade masih OPEN |

Konteks: entry acak dengan SL 1R dan TP1 1,5R menang sekitar 35–40% (simulasi random walk). Win rate < 10% di v1.0 sebagian besar berasal dari cara pengukuran (Tahap A) dan sebagian dari kualitas entry (Tahap B).

---

## 2. Penyesuaian terhadap plan v1.1 asli

| Plan asli | Di dokumen ini | Alasan |
|---|---|---|
| Langsung implementasi lalu backtest v1.0 vs v1.1 | **Tahap A dulu** (pengukuran + backtester) | Backtester lama memanggil `evaluate_strategy(confirm_df=None, bias_df=None)`, jadi MTF, rem BTC, dan batas korelasi tidak akan teruji |
| Komponen baru tanpa flag | Setiap komponen punya flag + uji ablasi (U2) | Supaya tahu komponen mana yang membantu, dan mengurangi overfitting |
| Bug lama tidak disebut | Diperbaiki di §6.1 (B1–B9) | Pembulatan TP1 makin sering menolak saat TP di-snap ke struktur; skor gabungan terdongkrak F&G |
| OB/Fib/BOS deskriptif | Definisi numerik dan anti-lookahead (S1–S7) | Supaya agent tidak menafsirkan sendiri |
| Entry di close candle konfirmasi | Entry band dibatasi dekat zona + anti-chase numerik (T2, R1) | Mencegah R membengkak dan entry telat |
| Konfirmasi: engulfing atau close menembus high | Tetap, ditambah body min/max, volume, lokasi close; dua tipe diuji terpisah | Engulfing di TF kecil cenderung bising |
| Breakout ikut aturan pullback umum | Breakout = **break & retest** level yang ditembus (T5), varian `close` tetap ada | Pullback breakout terjadi ke level yang ditembus, bukan ke OB/Fib |
| TP dinamis | Aturan snap dan fallback diperjelas, R:R dihitung setelah biaya (R3) | Hasilnya deterministik |
| BTC brake "Strong" | Definisi numerik + histeresis, TF mengikuti horizon strategi (C4) | Status tidak berkedip-kedip |
| Batas korelasi 3–5 sinyal per jam | Default 3, per arah, rolling 60 menit (C5); IDX: batas per sektor (I7) | IDX juga punya risiko korelasi |
| Koin non-likuid: tetap scan + buffer ATR + label | Tetap di-scan dan diberi label, tapi masuk **tier `watchlist`**: tanpa notifikasi, tidak di statistik utama (B8) | Spread, slippage, dan manipulasi tidak terlihat di candle; buffer lebar memperkecil R:R |
| Skor gabungan ≥ 65 | Tetap, **ditambah** teknikal ≥ 60 dan konteks harus nyata (SC2) | Tanpa ini, sentimen F&G menambah sekitar 20 poin gratis |
| Belum ada | Sentimen derivatif per koin, veto funding, IDX EOD/biaya/fundamental, kalibrasi skor | Kualitas filter dan skor |

---

## 3. Arsitektur pipeline sinyal v1.1

```
[1] Kelayakan aset      → B8, I1, I4                (tier: signal / watchlist / skip)
[2] Rezim pasar         → C4 (BTC), I6 (IHSG), C2 (funding), V8 (volatilitas)
[3] Bias TF             → S1 (tren bias)                         gagal → stop
[4] Setup TF            → S1–S7 (struktur, BOS, impulse, OB, Fib, S&R, confluence)
[5] Exec TF trigger     → T1–T5 (sentuh zona, anti-chase, candle konfirmasi)
[6] Rencana trade       → R1–R4 (entry band, SL struktural, TP dinamis, biaya)
[7] Veto                → V1–V9
[8] Skor + konteks      → SC1–SC2, C1 (derivatif), I5 (fundamental)
[9] Batas korelasi      → C5 (kripto per jam), I7 (IDX per sektor)
[10] Terbit             → insert signals + signal_performance, notifikasi
```

**Struktur modul baru** (saran):

| File | Isi |
|---|---|
| `engine/indicators/structure.py` | S1–S3: pivot per peran TF, tren struktur, BOS/ChoCH, impulse |
| `engine/indicators/order_blocks.py` | S4 |
| `engine/indicators/fibonacci.py` | S5 |
| `engine/indicators/zones.py` | S7: zona confluence (memakai `sr_detector.py` untuk S6) |
| `engine/indicators/regime.py` | C4, I6, V8: rezim + histeresis |
| `engine/indicators/resample.py` | I4: resample mingguan |
| `engine/strategies/triggers.py` | T1–T5 |
| `engine/strategies/targets.py` | R3: TP dinamis |
| `engine/strategies/vetoes.py` | V1–V9 |
| `engine/strategies/scorer_v11.py` | SC1 |
| `engine/strategies/pipeline_v11.py` | `evaluate_strategy_v11(...)` yang merangkai semuanya dan mengembalikan `SignalDraft` |

`risk_manager.py` diperluas untuk R1, R2, dan R4. Fungsi lama tetap ada untuk jalur v1.0.

---

## 4. Timeframe per strategi

Di YAML, kunci `confirm` sekarang berarti **Setup TF**. Nama kunci tidak diubah supaya kompatibel.

| Strategi | Pasar | Bias TF | Setup TF (`confirm`) | Exec TF | Kapan dievaluasi |
|---|---|---|---|---|---|
| Intraday | KRIPTO | 4H | 1H | 15m | setiap candle 15m tutup |
| Breakout | KRIPTO | 1D | 4H | 1H | setiap candle 1H tutup |
| Swing | KRIPTO | 1W | 1D | 4H | setiap candle 4H tutup |
| Breakout | IDX | 1D EMA50/200 | 1W (resample) | 1D | sekali per hari bursa, 17:15 WIB |
| Swing | IDX | 1D EMA50/200 | 1W (resample) | 1D | sekali per hari bursa, 17:15 WIB |
| Scalping | — | — | — | — | **tidak dijalankan** |

Nilai di `strategy_params.yaml` sudah sesuai tabel ini. Yang salah adalah hardcode di `runners/main.py` (diperbaiki di C3 dan I4).

---

## 5. Tahap A — Pengukuran yang benar (tanpa naik versi)

Logika sinyal **tidak** berubah di tahap ini.

### M1 [BERSAMA] Forward test berbasis candle

**Sekarang:** `run_monitor_cycle` (`runners/main.py`) memakai `assets.last_price` sebagai open=high=low=close.

**Ubah:**

1. Buat modul `engine/evaluation/candle_feed.py` dengan fungsi `fetch_closed_candles(market, symbol, timeframe, since_ts_ms)`. Fungsi ini hanya mengembalikan candle yang **sudah tutup**, urut naik.
   - [KRIPTO] TF 5m lewat `BinanceFuturesProvider.fetch_ohlcv`.
   - [IDX] TF 1d lewat `yf.download` batch, hanya untuk simbol yang punya baris PENDING/OPEN. Candle hari ini dianggap tutup setelah **16:15 WIB**.
2. Tambah kolom `signal_performance.last_eval_candle_ts`. Proses candle sejak nilai itu, satu per satu:
   - Panggil `step_forward_test` dengan OHLC asli dan `now = waktu tutup candle`.
   - Kalau `last_eval_candle_ts` masih null: [KRIPTO] mulai dari candle 5m pertama yang dibuka pada atau setelah `signals.created_at`; [IDX] mulai dari candle harian pertama setelah tanggal `signals.candle_time`.
3. Status validitas (INVALIDATED/MISSED) dan active trade memakai min low / max high candle sejak sinyal dibuat. `last_price` hanya untuk tampilan.
4. Jadwal: loop candle tiap 300 detik ([KRIPTO], ±10 detik setelah kelipatan 5 menit). [IDX] sekali sehari setelah 16:15 WIB. Loop 30 detik yang lama tetap ada hanya untuk tampilan live.

**Selesai bila:**
- Wick menyentuh SL tapi close di atasnya menghasilkan `SL`.
- Candle sebelum `created_at` tidak dipakai.
- Menjalankan ulang tanpa candle baru tidak mengubah apa pun.

### M2 [BERSAMA] TIMEOUT

1. `step_forward_test`, fase OPEN: kalau waktu tutup candle ≥ `max_hold_until`, tutup sisa leg di `close`, dengan `outcome = "TIMEOUT"`.
2. `simulate_signal_outcome`: hasilkan `TIMEOUT` setelah `max_hold_bars` bar.
3. `backtest/cli.py`: isi `max_hold_bars` dari `_bars_for_strategy`.
4. Ganti tes `test_forward_test_no_timeout_runs_until_sl_or_tp` dengan `test_forward_test_timeout_closes_at_max_hold`.

### M3 [BERSAMA] R dari rencana + MAE

- `R_plan = entry_max − stop_loss` (LONG) atau `stop_loss − entry_min` (SHORT).
- Semua R (leg, SL, TIMEOUT, `highest_r_reached`, `fees_r`) dibagi `R_plan`. Harga fill tetap realistis (open kalau gap ke dalam zona, kalau tidak, batas zona).
- Kolom baru: `signal_performance.r_plan`, `signal_performance.lowest_r_reached`.
- Perbarui tes golden `test_evaluation_simulator_golden_table_5_7` dan `test_incremental_forward_test_matches_section_5_7`. Jelaskan perubahan angkanya di PR.

### M4 [BERSAMA] Halaman Performance yang jujur

File `web/src/app/performance/page.tsx`:

1. **Hapus filter keras** `confidence_score >= 75`. Ganti dengan filter: skor, `strategy_version` (default terbaru), pasar, strategi, arah, tier (default `signal`).
2. **Kategori status:**
   - **SELESAI** = SL, TP1_BE, TP2_BE, TP3, TIMEOUT
   - **TERKUNCI** = OPEN dengan `tp1_hit_at` terisi
   - **BERJALAN** = OPEN tanpa TP1
   - PENDING, NO_FILL
3. **KPI paling atas:** expectancy (dengan n, dan peringatan kalau n < 50), TP1-first rate (TERKUNCI ikut dihitung) dibanding baseline acak, lalu win rate sebagai sekunder.
4. **Histogram `highest_r_reached` untuk trade SL:** bucket <0,25 / 0,25–0,5 / 0,5–1,0 / 1,0–1,5.
5. **Tabel bucket skor:** 60–69 / 70–79 / 80–89 / 90+, masing-masing dengan n, TP1-first rate, dan expectancy.
6. Filter dilakukan server-side per versi, dengan paginasi (bukan `limit(500)`).

### M5 [BERSAMA] Baseline entry acak

Buat CLI `engine/research/random_baseline.py`:

- Pilih bar acak (dengan seed), bangun plan dengan **fungsi plan yang sama** dengan jalur yang diuji (v1.0 atau v1.1 R1–R3), **tanpa** gerbang dan skor, lalu simulasikan (biaya, TIMEOUT, R_plan aktif).
- Output: CSV dan upsert ke tabel `research_baselines`.

**Selesai bila:** deterministik dengan seed yang sama; pada random walk sintetis, TP1-first rate berada di 33–42%.

### M6 [BERSAMA] Backtester = logika live

File `engine/backtest/cli.py`:

1. **Data MTF per peran.** Untuk bar exec `i` dengan waktu tutup `T_i`, Setup dan Bias = candle yang waktu tutupnya ≤ `T_i`. Buat helper `closed_upto(df, timeframe, t_close_ms)`.
2. **Mode multi-simbol yang berjalan urut waktu** di semua simbol sekaligus. Dibutuhkan untuk C5 (batas korelasi) dan I7 (batas sektor).
3. **Data rezim:** muat BTCUSDT (C4) dan `^JKSE` (I6) dengan aturan `closed_upto` yang sama.
4. `tick_size` sungguhan, biaya, `max_hold_bars` (M2), R_plan (M3).
5. Pilihan `--pipeline v1_0|v1_1`, dan `--flags` untuk menimpa flag YAML (dipakai U2).
6. **Konteks di backtest:**
   - [KRIPTO] funding dan F&G historis kalau tersedia (E1); kalau tidak, `context_available = false`.
   - [IDX] selalu `false`, karena tidak ada fundamental point-in-time historis.
7. **Output CSV per sinyal** (semua fitur, sub-skor, outcome, MFE/MAE) dan ringkasan: n, n fill, TP1-first rate, expectancy, profit factor, max drawdown dalam R, rata-rata lama tahan, % TIMEOUT, ditampilkan berdampingan dengan baseline acak.

**Selesai bila:** tes paritas, yaitu draft dari backtester sama persis dengan draft runner live pada potongan data yang sama.

---

## 6. Tahap B — Mesin entry v1.1 (`v1.1.0`)

### 6.1 [BERSAMA] Perbaikan bug dan dasar

| ID | Perubahan | File | Selesai bila |
|---|---|---|---|
| **B1** | Toleransi pembulatan TP: tolak hanya kalau `rr < min_rr_tp1 − tick/R − 1e-9`. `tick`: [IDX] `get_idx_tick_size(tp1)`, [KRIPTO] `tick_size`. | `risk_manager.py`, `targets.py` | IDX close 1000, swing low 955, ATR 20 (jalur v1.0) → plan ada, R:R ≈ 1,45 |
| **B2** | `context_available` di `SignalDraft` dan kolom DB. Konteks dianggap tidak tersedia kalau [KRIPTO] funding atau OI/L/S tidak ada, atau [IDX] kelengkapan fundamental < 0,5. Kalau tidak tersedia: gabungan = teknikal, `context_score` diisi 50 (kolom NOT NULL) tapi tidak dipakai untuk gerbang. Pisahkan `apply_context(draft, data, params)` dari evaluasi teknikal, supaya data konteks hanya diambil untuk simbol yang punya draft. Board mode Sentimen/Fundamental menyembunyikan `context_available = false`. | `multi_strategy.py`, `pipeline_v11.py`, `scorer.py`, `main.py`, `supabase_repo.py`, `web/src/app/page.tsx` | Tes: kripto tanpa data derivatif → gabungan = teknikal |
| **B3** | Zona major penghalang termasuk zona yang sedang ditempati harga. LONG: `z.low > E_max` **atau** (RESISTANCE dan `z.low ≤ E_max < z.high`); SHORT simetris. Headroom tanpa zona apa pun → `headroom_known = false`, poin dibatasi (SC1). | `risk_manager.py`, `targets.py` | Tes: harga di dalam Major Resistance → ditolak |
| **B4** | Klaster S&R dibandingkan dengan **rata-rata klaster**; lebar zona ≤ `indicators.sr_max_zone_width_atr × ATR` (default 1,0). | `sr_detector.py` | Tes pivot bertangga → semua zona ≤ 1 ATR |
| **B5** | Pola candle jalur v1.0: marubozu butuh body ≥ 0,5 ATR, engulfing ≥ 0,3 ATR; hammer/shooting star STRONG hanya di zona dan setelah gerakan berlawanan. | `candlestick_patterns.py` | Marubozu body 0,2 ATR tidak terdeteksi |
| **B6** | `vol_ma_20 = volume.shift(1).rolling(20, min_periods=20).mean()` (tanpa candle sekarang). Juga di `web/src/lib/chart-analyzer.ts`. | `ta_core.py` | Volume 2× rata-rata 20 bar sebelumnya → `vol_ratio == 2.0` |
| **B7** | Satu sinyal per candle: unique index `(asset_id, strategy_type, direction, candle_time)`, cek di `has_active_or_cooldown_signal`, pelanggaran unique ditangani tanpa crash. | `supabase_repo.py`, migration | Sinyal kedua dengan `candle_time` sama ditolak |
| **B8** | Tier likuiditas. [KRIPTO] volume 24 jam < `min_quote_volume_24h_usd` → di-scan, tapi draft masuk sebagai `tier = 'watchlist'` dengan label "Likuiditas Rendah": tanpa Telegram/Inbox, tersembunyi di Top 50 (ada toggle), tidak masuk KPI default. [IDX] FCA, harga < `min_price_idr`, atau nilai transaksi < minimum → **tidak dievaluasi**. `upsert_assets` tetap berjalan untuk semua aset. | `main.py`, `dispatcher.py`, `web/src/app/page.tsx`, performance | Tes: koin < $5 juta → tier watchlist, tanpa notifikasi |
| **B9** | Badge analisa on-demand di halaman chart diberi label "Analisa cepat browser — bukan sinyal engine"; mengunci trade dari sana butuh checkbox konfirmasi. | `web/src/app/chart/[symbol]/page.tsx` | Build lulus |

### 6.2 [BERSAMA] Definisi struktur (deterministik, anti-lookahead)

Semua fungsi menerima DataFrame yang **hanya berisi candle tertutup** dan hanya melihat ke belakang.

#### S1 Pivot dan tren struktur

- Pivot memakai `detect_confirmed_pivots` dengan N per peran: `structure.pivot_n.setup = 5`, `structure.pivot_n.exec = 3`, `structure.pivot_n.bias = 5`. Pivot di indeks `i` baru boleh dipakai pada bar ≥ `i + N`.
- **Tren struktur** dihitung dari dua pivot high terakhir (H1, H2) dan dua pivot low terakhir (L1, L2) yang sudah terkonfirmasi:
  - `UP` kalau H2 > H1 **dan** L2 > L1
  - `DOWN` kalau H2 < H1 **dan** L2 < L1
  - selain itu `RANGE`
- **Tren EMA** tetap memakai `get_tf_trend_status`. Bias IDX memakai proxy EMA50/200.
- **Tren Bias TF** = tren EMA pada Bias TF. Kalau tren bias **berlawanan** arah → stop (gerbang keras).

#### S2 BOS dan ChoCH (Setup TF)

- **BOS bullish:** pada struktur `UP` atau `RANGE`, ada candle yang **close** > pivot high terkonfirmasi terakhir.
- **ChoCH bullish:** pada struktur `DOWN`, ada candle yang close > pivot high terkonfirmasi terakhir (lower high).
- Bearish simetris (hanya [KRIPTO]).
- Simpan `event = {type: BOS|CHOCH, dir, break_idx, broken_level}`.
- Hanya event dalam `structure.max_event_age_bars` bar Setup terakhir (default 30) yang berlaku. Pakai event terbaru yang searah arah evaluasi.
- Flag `structure.allow_choch: true`. Kalau `false`, hanya BOS yang diterima.

#### S3 Impulse (displacement)

- **Titik asal (origin):** low terendah antara pivot high yang ditembus dan `break_idx` (LONG).
- **Ujung impulse:** high tertinggi sejak `break_idx` sampai bar sekarang.
- **Impulse sah** kalau semua syarat ini terpenuhi:
  - `(ujung − origin) ≥ structure.impulse_min_atr × ATR_setup` (default 2,0), **dan**
  - candle BOS punya `body/range ≥ 0,6` **atau** `vol_ratio ≥ structure.impulse_min_vol_ratio` (default 1,5).
- **Anti-lookahead untuk Fibonacci:** kalau `fib.require_confirmed_extreme = true` (default), ujung impulse harus sudah menjadi pivot high **terkonfirmasi** (N bar kanan sudah tutup). Kalau belum, tidak ada setup Fib. Konsekuensinya, pullback yang sangat cepat bisa terlewat. Itu disengaja.

#### S4 Order Block

- **OB bullish:** candle bearish terakhir (`close < open`) di rentang `[origin_idx − ob.lookback_bars, origin_idx]` (default 5 bar).
- **Zona OB:**
  - `ob.zone_mode: full` (default) → `[low, high]` candle OB
  - `body` → `[low, max(open, close)]`
- **Fresh:** sejak bar setelah impulse dimulai sampai **sebelum** bar trigger, tidak ada candle yang low-nya ≤ `OB.high`. Flag `ob.require_fresh: true`. Dengan aturan ini, sentuhan trigger adalah sentuhan pertama.
- **Batal (mitigated)** kalau ada close < `OB.low` setelah OB terbentuk.
- OB bearish simetris (hanya [KRIPTO]).

#### S5 Fibonacci

- `range = ujung − origin`. Kedalaman retracement suatu harga `p`: `r(p) = (ujung − p) / range` (LONG).
- **Golden zone:** `[ujung − 0,618·range, ujung − 0,5·range]`.
- **Batas invalidasi:** `r = fib.invalidation` (default 0,786). Close di luar batas ini → setup batal.
- SHORT simetris (premium zone).

#### S6 Zona S&R

- Pakai `build_sr_zones` (setelah B4) di Setup TF dan Bias TF.
- Zona major = zona dari Setup/Bias TF dengan sentuhan ≥ `major_sr_min_touches` (3).

#### S7 Zona confluence

- **Komponen** (LONG): zona OB fresh (S4), golden zone Fib (S5), dan zona SUPPORT Setup TF (S6) yang berada di bawah ujung impulse.
- Dua komponen dianggap **beririsan** kalau tumpang tindih atau jaraknya ≤ `zone.overlap_tol_atr × ATR_setup` (default 0,1).
- `confluence_count` = jumlah komponen dalam kelompok irisan terbesar (1–3).
- **Zona aktif:**
  - kalau `confluence_count ≥ 2`: irisan dari komponen-komponen itu; kalau irisan kosong karena toleransi, pakai gabungan `[max(low), min(high)]` yang dilebarkan dengan toleransi
  - kalau 1: zona komponen itu
- **Gerbang:** `confluence_count ≥ zone.min_confluence` (default **2**).
- **Lebar zona aktif:** ≤ `zone.max_width_atr × ATR_setup` (default 1,0). Kalau lebih lebar → setup ditolak.

### 6.3 [BERSAMA] Trigger dan anti-chase (Exec TF)

#### T1 Sentuhan zona

- Dalam `trigger.touch_window_bars` bar Exec terakhir (default 3), ada candle yang low-nya ≤ `zone.high` (LONG).
- Sejak sentuhan itu, tidak ada close < `zone.low − 0,1·ATR_exec`.

#### T2 Anti-chase (semua harus lolos)

- Kedalaman retracement pada close trigger `r(close) ≥ anti_chase.min_retrace` (default 0,236). Dengan kata lain, bukan di 0–0,236 dekat pucuk.
- `close_trigger ≤ zone.high + anti_chase.max_close_above_zone_atr × ATR_exec` (default 0,5).
- RSI Exec di close trigger ≤ `anti_chase.rsi_max_long` (default 70) untuk LONG, atau ≥ `rsi_min_short` (30) untuk SHORT.

#### T3 Candle konfirmasi (candle trigger = candle Exec terakhir yang sudah tutup)

- Tipe dipilih lewat `trigger.type: either` (default), `engulfing`, atau `break_prev_high`:
  - **Engulfing bullish:** candle sebelumnya bearish, candle trigger bullish, `open ≤ close_prev`, `close ≥ open_prev`, body ≥ body candle sebelumnya.
  - **Break prev high:** candle bullish dan `close > high` candle sebelumnya.
- **Ukuran body:** `trigger.min_body_atr (0,3) ≤ body/ATR_exec ≤ trigger.max_body_atr (1,5)`.
- **Lokasi close:** close di `trigger.close_location_min` bagian atas range candle (default 0,6; artinya close di 40% teratas).
- **Volume:** `vol_ratio ≥ trigger.min_vol_ratio` (default 1,0; MA tanpa candle sekarang, B6).
- SHORT simetris (hanya [KRIPTO]).

#### T4 Kesegaran sinyal

- Trigger hanya dievaluasi saat candle Exec baru tutup (C3, I1).
- Satu set (event S2 + zona S7) hanya boleh menghasilkan **satu** sinyal per arah. Simpan id set di `rule_breakdown`, dan cek sebelum terbit.

#### T5 Breakout = break & retest

Default `breakout.entry_mode: retest`.

- **Setup:** candle Setup TF close menembus zona RESISTANCE Setup TF dengan sentuhan ≥ 2, **atau** menembus high 20 bar (LONG). Syaratnya `body/range ≥ breakout.min_body_range_ratio` (0,60) **dan** `vol_ratio ≥ min_volume_ratio` (1,8).
- **Zona retest:** `[broken_level − 0,25·ATR_setup, broken_level + 0,25·ATR_setup]`, berlaku dalam `breakout.retest_max_setup_bars` bar Setup (default 5).
- **Trigger:** T1–T3 dijalankan terhadap zona retest. Gerbang S7 (confluence) **tidak** berlaku untuk breakout. Dari T2, syarat kedalaman retracement tidak berlaku (tidak ada Fib), tapi syarat jarak close dari zona dan RSI tetap berlaku.
- **Batal** kalau ada close Setup kembali di bawah `broken_level − 0,25·ATR_setup`.
- Varian `entry_mode: close` = perilaku lama (entry di close breakout). Disimpan untuk uji U2.
- [IDX] Setup = 1W (level mingguan), trigger dan retest di 1D EOD.

### 6.4 [BERSAMA] Rencana trade

#### R1 Entry band

- **`entry.mode: close_band`** (default):
  - `E_max = close_trigger` (LONG, entry terburuk)
  - `E_min = max(zone.low, close_trigger − entry.band_atr × ATR_exec)` (default 0,5)
  - Status awal IDEAL, sama dengan perilaku sekarang.
- **Varian `zone_limit`:** `E_max = min(close_trigger, zone.high)`. Varian ini hanya untuk U2. Sebelum dipakai live, UI harus menampilkan status LATE sebagai "Tunggu di limit order".
- SHORT simetris: `E_min = close_trigger`, `E_max = min(zone.high, close + band·ATR)`.

#### R2 SL struktural

- **Jangkar LONG:** `min(zone.low, OB.low kalau OB termasuk komponen confluence)`.
- Kalau `sl.include_fib_invalidation = true` (default `false`, untuk diuji), jangkar = `min(jangkar, level Fib 0,786)`.
- Breakout: jangkar = `broken_level − 0,25·ATR_setup` atau low candle retest, ambil yang lebih rendah.
- `SL = jangkar − sl_buffer_atr_mult × ATR_exec` (default 0,5).
- Pembulatan sesuai pasar (IDX ke bawah sesuai fraksi harga).
- **Tolak** kalau `sl_pct` di luar `[sl_pct_min, sl_pct_max]` strategi, atau di bawah ambang biaya IDX (I3). **Jangan** menggeser SL supaya masuk batas.

#### R3 TP dinamis

1. **Level target berlawanan** (LONG), dari Setup TF dan Bias TF, diurutkan naik:
   - batas bawah zona RESISTANCE (S6)
   - batas bawah OB bearish fresh
   - pivot high terkonfirmasi

   Semuanya di atas `E_max`. Setiap level dikurangi **front-run buffer**: `t = level − tp.front_run_atr × ATR_exec` (default 0,25).
2. `R = E_max − SL`. `L1` = target pertama.
   - Kalau `L1 < E_max + min_rr_tp1 × R` (setelah toleransi B1) → **tolak** (tidak ada ruang).
3. **TP1** = `clamp(L1, E_max + 1,5R, E_max + tp.tp1_max_r × R)` (default `tp1_max_r` 2,0).
4. **TP2** = target pertama yang ≥ `TP1 + tp.min_gap_r × R` (default 0,5). Kalau tidak ada: `E_max + tp.tp2_fallback_r × R` (2,5), tapi minimal `TP1 + 0,5R`.
5. **TP3** = target berikutnya yang ≥ `TP2 + 0,5R` dari zona major. Kalau tidak ada (blue sky): `E_max + tp.tp3_fallback_r × R` (4,0). Dibatasi maksimal `E_max + tp.tp3_cap_r × R` (5,0).
6. Bulatkan sesuai pasar. Wajib `TP1 < TP2 < TP3`.
7. **R:R setelah biaya:** `rr_net = (TP1 − E_max − biaya_per_unit) / R ≥ min_rr_tp1_net` (default 1,15). Biaya per unit dihitung dengan rumus yang sama seperti `compute_round_trip_fees_r`, dikonversi ke harga. Angka 1,15 sengaja dipilih supaya konsisten dengan I3: biaya maksimal 0,33R, sehingga TP1 1,5R masih menghasilkan `rr_net` ≈ 1,17.
8. Simpan `headroom_r = (L1 − E_max) / R`. Kalau tidak ada level sama sekali, `headroom_known = false`.
9. SHORT simetris.

#### R4 Manajemen setelah TP1 (untuk uji)

- `management.after_tp1`:
  - `breakeven` (default, perilaku sekarang)
  - `minus_half_r` (SL ke −0,5R)
  - `structure` (SL ke pivot low Exec terkonfirmasi terakhir)
  - `none`
- Diterapkan di `simulator.py` dan `forward_test.py` (setelah M1–M3).

### 6.5 [BERSAMA] Veto

Setiap veto dicatat di `rule_breakdown.vetoes` dengan alasan dan nilainya.

| ID | Veto | Cakupan | Default |
|---|---|---|---|
| **V1** | Zona major berlawanan di jalur ke TP1 (B3) | BERSAMA | on (selalu) |
| **V2** | Terlalu jauh dari rata-rata: `|close − EMA20_exec| > vetoes.max_atr_from_ema20 × ATR_exec` (3,0) searah trade | BERSAMA | on |
| **V3** | Tren Bias berlawanan | BERSAMA | on (gerbang keras S1) |
| **V4** | Rezim funding ekstrem (C2) | KRIPTO | on |
| **V5** | Rem BTC (C4) | KRIPTO | on |
| **V6** | Rem IHSG (I6) | IDX | on |
| **V7** | Lonjakan harian candle trigger > `vetoes.idx_max_daily_change_pct` (15%) | IDX | on |
| **V8** | Rezim volatilitas: breakout ditolak kalau `ADX_setup < vetoes.breakout_min_adx` (18); semua strategi ditolak kalau persentil ATR% Setup TF (250 bar) > `vetoes.max_atr_percentile` (95) | BERSAMA | breakout: on, persentil: off |
| **V9** | Batas korelasi (C5) dan batas sektor (I7). Sinyal yang tersingkir dicatat `SKIPPED_CAP` di log, tidak di-insert. | per pasar | on |

### 6.6 [BERSAMA] Skor v1.1

#### SC1 Skor teknikal (0–100)

`tech_score = Σ w_k × S_k`. Bobot awal (prior, dikalibrasi ulang di Tahap C) di `scoring_weights.technical_v11`:

| Komponen | Bobot awal |
|---|---|
| `trend_mtf` | 0,20 |
| `zone_quality` | 0,30 |
| `trigger` | 0,15 |
| `momentum` | 0,10 |
| `room_risk` | 0,15 |
| `participation` | 0,10 |

Setiap `S_k` dihitung dari poin berikut, lalu dibatasi maksimal 100. Semua contoh di bawah untuk LONG; SHORT dicerminkan.

**`trend_mtf`**

| Kondisi | Poin |
|---|---|
| Tren Bias searah | 40 |
| Tren Bias netral | 20 |
| Struktur Setup `UP` | 35 |
| Struktur Setup `RANGE` dengan BOS/ChoCH searah | 20 |
| Struktur Setup `RANGE` saja | 10 |
| Exec: close > EMA20_exec | +15 |
| Exec: close > pivot high Exec terakhir (micro-ChoCH) | +10 |

**`zone_quality`**

| Kondisi | Poin |
|---|---|
| Confluence 3 / 2 / 1 komponen | 50 / 35 / 15 |
| OB fresh termasuk komponen | +15 |
| Lebar zona ≤ 0,5 ATR_setup / ≤ 1,0 ATR_setup | +10 / +5 |
| Sentuhan S&R zona ≥ 3 / = 2 | +15 / +8 |
| Kedalaman sentuhan Fib di 0,5–0,618 / di 0,382–0,5 atau 0,618–0,786 | +10 / +5 |

Untuk breakout: skor dasar 35 untuk "level ditembus dengan displacement", lalu poin sentuhan level dan lebar zona retest dengan aturan yang sama.

**`trigger`**

| Kondisi | Poin |
|---|---|
| Tipe engulfing / break prev high | 45 / 30 |
| Body 0,5–1,2 ATR / 0,3–0,5 atau 1,2–1,5 ATR | +25 / +10 |
| Close di 25% teratas range | +15 |
| `vol_ratio` ≥ 1,5 / ≥ 1,0 | +15 / +8 |

**`momentum`**

| Kondisi | Poin |
|---|---|
| RSI_exec naik dari < 40 dalam 3 bar terakhir, **atau** RSI 40–60 dan naik | 40 |
| RSI 60–70 | 15 |
| MACD histogram Exec naik (`hist > hist_prev`) | +30 |
| MACD histogram > 0 | +10 |
| `ADX_setup` ≥ 20 | +20 |

**`room_risk`**

| Kondisi | Poin |
|---|---|
| R:R ke TP2 ≥ 3,0 / ≥ 2,5 / ≥ 2,0 / lainnya | 40 / 30 / 20 / 10 |
| Headroom ≥ 2,5R / ≥ 1,5R | +30 / +15 |
| Headroom tidak diketahui | maksimal +10 |
| Jarak SL 1,0–3,0 ATR_exec / di luar itu | +20 / +5 |
| Biaya ≤ 0,15R / ≤ 0,25R | +10 / +5 |

**`participation`**

| Kondisi | Poin |
|---|---|
| `vol_ratio` candle BOS ≥ 2,0 / ≥ 1,5 | 40 / 25 |
| Kemiringan OBV Exec (10 bar) searah | +30 |
| Rata-rata volume bar pullback < rata-rata volume bar impulse (pullback sehat) | +30 |

#### SC2 Gerbang terbit (semua harus lolos)

1. Lapis 1–7 lolos (tidak ada veto aktif).
2. `tech_score ≥ general.min_tech_score_to_save` (default 60).
3. `confidence_score ≥ general.min_board_score` (65). `confidence_score` = gabungan kalau `context_available`, kalau tidak = `tech_score`.
4. R:R TP1 ≥ 1,5 (B1) dan `rr_net ≥ 1,15` (R3).

Bobot gabungan teknikal:konteks tetap dari `combined_weights` per strategi dan pasar.

#### SC3 Transparansi (`rule_breakdown`)

Isi wajib:

- `pipeline: "v1_1"`
- `layers` (lolos/gagal per lapis, dengan nilai)
- `structure` (event, origin, ujung impulse, OB, Fib, zona aktif, `confluence_count`)
- `trigger` (tipe, body/ATR, `vol_ratio`, lokasi close)
- `plan` (jangkar SL, level target, `headroom_r`, `rr_net`)
- `vetoes`
- `sub_scores` (poin per aturan)
- `weights`
- `context`
- `timeframes`

`checks` untuk UI tetap ada.

Overlay chart (`chart_overlays`): zona aktif, OB, garis Fib 0,5/0,618/0,786, level target.

#### SC4 Skor yang akurat = skor yang terkalibrasi

Skor di Tahap B masih **prior**. Di Tahap C (E3–E4), bobot diganti berdasarkan data, lalu skor dipetakan ke peluang empiris. Kriteria "akurat" ada di E4.

### 6.7 [KRIPTO] Khusus kripto

#### C1 Sentimen derivatif per koin

1. **Sekali per siklus:** `GET /fapi/v1/premiumIndex` tanpa symbol (semua simbol sekaligus) untuk funding terakhir.
2. **Hanya untuk simbol yang punya draft:**
   - Funding 7 hari: `/fapi/v1/fundingRate?symbol=X&limit=21`, cache 1 jam.
   - OI 24 jam dan L/S: `fetch_symbol_sentiment`.
3. **Fallback kalau circuit Binance terbuka:** Bybit v5 `/v5/market/tickers`, `/v5/market/funding/history`, `/v5/market/open-interest`, `/v5/market/account-ratio`. Verifikasi nama field sebelum dipakai.
4. **Snapshot per jam** untuk 100 simbol paling likuid lewat `LocalDataCache.record_sentiment_snapshot`, plus `upsert_crypto_sentiment`. API hanya menyimpan sekitar 30 hari riwayat OI/L/S, jadi snapshot ini bahan riset E1.

#### C2 Veto funding

Ambang dari skill `crypto-derivatives` Vibe-Trading, dalam desimal per 8 jam:

- **Veto LONG** kalau `(avg_7d > 0,0003 DAN 3 funding terakhir semuanya > 0)` **atau** `latest > 0,0005`.
- **Veto SHORT** kalau `(avg_7d < −0,0002 DAN 3 funding terakhir semuanya < 0)` **atau** `latest < −0,0002`.

#### C3 MTF sungguhan + evaluasi saat candle Exec tutup

- Pemetaan TF dibaca dari config (§4); hapus hardcode di `run_crypto_cycle`.
- Candle 1D (limit 250) dan 1W (limit 120) disimpan di `LocalDataCache`. Refresh setelah candle 1D tutup (00:00 UTC) dan 1W tutup (Senin 00:00 UTC).
- Simpan `last_exec_close_ts` per strategi. Strategi hanya dievaluasi kalau ada candle Exec baru yang tutup.
- Semua TF membuang candle yang belum tutup.

#### C4 Rem BTC (numerik + histeresis)

- **TF rezim:** intraday dan breakout memakai BTCUSDT **4H**; swing memakai **1D**.
- **Strong Bearish:**
  - `EMA20 < EMA50`, **dan**
  - `close < EMA50`, **dan**
  - `ADX(14) ≥ regime.adx_min` (25), **dan**
  - `close − close[6 bar lalu] ≤ −regime.move_atr × ATR` (1,0)
- **Strong Bullish:** kebalikannya.
- **Selain itu:** Netral.
- **Histeresis:** status Strong berlaku sejak 1 candle tutup memenuhi syarat. Status kembali Netral hanya setelah `regime.exit_bars` (2) candle tutup berturut-turut tidak memenuhi syarat. Simpan state di SQLite lokal.
- **Veto:** Strong Bearish memblokir LONG altcoin; Strong Bullish memblokir SHORT altcoin. BTCUSDT sendiri tidak terkena.

#### C5 Batas korelasi

- Per arah, rolling 60 menit, maksimal `correlation.max_signals_per_hour_per_direction` (default 3).
- Kumpulkan semua draft dalam satu siklus, urutkan dari `confidence_score` tertinggi, lalu terbitkan selama kuota masih ada (hitung juga sinyal yang terbit di DB dalam 60 menit terakhir).
- Sisanya dicatat `SKIPPED_CAP`. Hitungannya dicatat di meta heartbeat.

#### C6 Biaya

Tetap memakai `fees.crypto_perp_taker_pct` dan `crypto_slippage_pct` untuk `rr_net` dan `fees_r`.

### 6.8 [IDX] Khusus IDX

#### I1 Hanya candle tutup + scan EOD sekali sehari

- Pada hari bursa sebelum 16:15 WIB, buang candle 1D terakhir kalau tanggalnya hari ini.
- Evaluasi breakout dan swing **sekali per hari bursa** setelah `idx_sessions.eod_scan_time` (17:15). Simpan tanggal scan terakhir. Semua sinyal dari scan ini diberi `is_next_day_plan = true`.
- Di luar jendela itu, loop IDX hanya memperbarui harga. Akhir pekan dan hari libur tidak ada sinyal baru.

#### I2 LONG-only

Semua jalur IDX (pipeline, baseline, dataset, model, opsi ranking) hanya LONG. Tambahkan tes: `market="idx"` tidak pernah menghasilkan SHORT.

#### I3 SL minimum berbasis biaya

- `cost_pct(p) = idx_buy_fee_pct + idx_sell_fee_pct + 2 × idx_slippage_ticks × tick(p) / p × 100`
- Tolak kalau `sl_pct < max(sl_pct_min, general.idx_min_sl_cost_multiple × cost_pct(E_max))` (default 3,0).
- Contoh: harga 1.000 → biaya 1,4% → SL minimal 4,2%. Harga 210 → biaya ≈ 2,3% → SL minimal ≈ 6,9%.

#### I4 Data 2 tahun + Setup mingguan

- `fetch_universe_with_1d_candles`: `period="2y"`, simpan `tail(500)` (sekarang `1y` dan `tail(300)`).
- `resample_weekly(df_1d)` dengan aturan `W-FRI`: open pertama, high maksimum, low minimum, close terakhir, volume dijumlah. **Hanya minggu yang sudah selesai.**
- Setup = mingguan; Exec = 1D; Bias = 1D EMA50/200.

#### I5 Fundamental otomatis mingguan + sektor

- **Job Minggu** untuk aset IDX likuid: `fetch_fundamental_snapshot` dengan jeda 1–2 detik per ticker. Simpan lewat `upsert_idx_fundamental` dan `record_fundamental_snapshot` (point-in-time). Override manual tetap menang.
- **Sektor:** isi `assets.sector` dari snapshot. Ubah `upsert_assets` supaya **tidak menimpa `sector` dengan null**. Sekarang kandidat IDX selalu punya `sector=None`, sehingga sektor ikut terhapus setiap siklus.
- **Sanitasi:** `pbv ≤ 0` → 0, `der < 0` → 0. Kelengkapan < 0,5 → `context_available = false`.
- **Verifikasi satuan** field yfinance (terutama `dividendYield`, `returnOnEquity`, `debtToEquity`) pada 3 saham secara manual sebelum menyimpan massal.

#### I6 Rem IHSG

- `^JKSE` 1D, definisi Strong Bearish dan histeresis sama dengan C4.
- Strong Bearish → blokir LONG IDX.
- Ikutkan `^JKSE` di batch unduhan.

#### I7 Batas sektor

- Maksimal `idx_sector_cap.max_per_sector_per_scan` (default 2) sinyal per sektor per scan EOD. Pilih skor tertinggi.
- Aset tanpa sektor masuk kelompok `UNKNOWN`, dengan batas yang sama.

---

## 7. Uji Tahap B — ablasi dan rilis

| ID | Isi |
|---|---|
| **U1** | Jalankan M5 (baseline acak) dengan plan R1–R3 untuk setiap pasar dan strategi. |
| **U2** | **Ablasi** dengan backtester M6, pipeline `v1_1`: matikan atau ganti **satu** komponen per run, terhadap konfigurasi penuh. Daftar run ada di tabel di bawah. |
| **U3** | Laporan per pasar × strategi × run: n, n fill, TP1-first rate, expectancy, PF, max drawdown dalam R, rata-rata lama tahan, % TIMEOUT, dibandingkan baseline. |
| **U4** | **Aturan keputusan:** komponen dipertahankan kalau mematikannya menurunkan expectancy, **atau** menaikkan drawdown tanpa menaikkan expectancy, pada **fold validasi**. Run dengan n < 30 dianggap tidak meyakinkan. Semua run dicatat di `trials.csv` (D3). |
| **U5** | **Holdout** (KRIPTO: 6 bulan terakhir; IDX: 12 bulan terakhir) dijalankan **sekali** dengan konfigurasi final. Kriteria rilis `v1.1.0` ada di tabel kedua di bawah. Kalau tidak lolos, jangan rilis; tulis laporan. |

**Daftar run ablasi (U2):**

| Run | Perubahan terhadap konfigurasi penuh |
|---|---|
| a | `zone.min_confluence` 2 → 1 |
| b | `ob.require_fresh` off |
| c | `trigger.type` engulfing saja / break prev high saja |
| d | anti-chase off (T2) |
| e | `entry.mode` `zone_limit` |
| f | `sl.include_fib_invalidation` on |
| g | TP dinamis off (TP tetap 1,5/2,5/4R) |
| h | `management.after_tp1` (setiap varian) |
| i | `breakout.entry_mode` `close` |
| j | V2, V4, V5, V6, V7, V8 off (masing-masing) |
| k | batas korelasi off |
| l | pipeline `v1_0` (pembanding) |

**Kriteria rilis `v1.1.0` (U5):**

| Kriteria | [KRIPTO] | [IDX] |
|---|---|---|
| Trade selesai | ≥ 100 | ≥ 50 |
| Expectancy setelah biaya | > 0 | > 0 |
| TP1-first rate | ≥ baseline + 5 poin persen | ≥ baseline + 5 poin persen |
| Profit factor | ≥ 1,1 | ≥ 1,1 |

**Setelah rilis:** forward test minimal 4 minggu atau ≥ 100 trade selesai ([KRIPTO]), dan 3 bulan atau ≥ 50 trade ([IDX]), sebelum menilai.

**Catatan survivorship [IDX]:** `idx_tickers.txt` hanya berisi saham yang ada sekarang, sehingga hasil historis cenderung terlalu bagus. Tulis peringatan ini di setiap laporan IDX.

---

## 8. Tahap C — Kalibrasi skor (`v1.2.0`)

### E1 Dataset riset

Script `engine/research/build_dataset.py` (memakai M6). Satu baris per kandidat sinyal v1.1:

- semua fitur SC1 (poin mentah **dan** nilai mentah)
- indikator mentah
- rezim
- konteks (kalau ada)
- label: `label_tp1_first`, `realized_r`, `mfe_r`, `mae_r`, `bars_held`

Sumber data:

- **[KRIPTO]** klines Binance (paginasi `startTime`) untuk 50 perpetual paling likuid, 2–3 tahun; funding historis `/fapi/v1/fundingRate`; F&G historis dari alternative.me (`limit=0`); OI dan L/S hanya dari snapshot C1, setelah riwayatnya ≥ 3 bulan.
- **[IDX]** 1D 5 tahun lewat yfinance, mingguan hasil resample, dan `^JKSE`. **Tidak boleh** memakai fundamental saat ini untuk baris historis (look-ahead).

### E2 Uji fitur (IC)

- Spearman IC setiap fitur terhadap `realized_r`, per fold waktu (KRIPTO 6 bulan, IDX 12 bulan), per pasar dan strategi.
- Fitur lolos kalau tanda IC konsisten di ≥ 70% fold **dan** |rata-rata IC| ≥ 0,02 (titik awal).

### E3 Bobot baru

- Bobot komponen SC1 ∝ ICIR (rata-rata IC / standar deviasi IC) dari fitur yang lolos, dipotong ≥ 0, lalu dinormalisasi per pasar.
- Simpan di `scoring_weights.technical_v11.crypto` dan `.idx`.
- Aturan poin di dalam komponen boleh disederhanakan kalau ada aturan yang tidak lolos. Catat setiap perubahan.

### E4 Kalibrasi skor → peluang (definisi "skor akurat")

Pada fold validasi, per pasar dan strategi:

1. **Konsisten:** Spearman IC antara `tech_score` dan `realized_r` > 0 di ≥ 70% fold.
2. **Monoton:** pada bucket 60–69 / 70–79 / 80–89 / 90+, TP1-first rate dan expectancy naik dari bucket ke bucket. Boleh ada **satu** pelanggaran kecil (≤ 2 poin persen), dengan n ≥ 30 per bucket. Bucket dengan n < 30 digabung ke bucket di bawahnya.
3. **Lebih baik dari tebakan rata-rata:** pemetaan skor → peluang (isotonic regression pada prediksi out-of-fold) punya Brier score lebih rendah daripada selalu menebak base rate.
4. **Ambang dari data:** `min_board_score` diganti dengan bucket terendah yang expectancy-nya > 0 setelah biaya.
5. **UI:** simpan tabel kalibrasi di `score_calibration` (§10). Tampilkan "Peluang TP1 historis: x% (n=…)" di kartu sinyal dan halaman detail.

### E5 Batas bukti

Holdout E5 sama dengan U5 dan tetap disegel. Semua percobaan dicatat di `trials.csv`. Rilis `v1.2.0` mengikuti kriteria U5.

---

## 9. Tahap D — Meta-labeling LightGBM (`v1.3.0`, opsional)

**Prasyarat:** Tahap C lolos, dan ada ≥ 500 kandidat berlabel per model. Kalau belum terpenuhi, **jangan dikerjakan**.

| ID | Isi |
|---|---|
| **L1** | Model terpisah: `meta_crypto` dan `meta_idx` (IDX hanya LONG). Label = `label_tp1_first`. Strategi sebagai fitur kategorikal. |
| **L2** | Fitur dari E1, ditambah rezim (BTC/IHSG), funding/OI ([KRIPTO], kalau riwayat cukup), dan `cost_pct` ([IDX]). |
| **L3** | Walk-forward dengan purge dan embargo (masing-masing = durasi max hold). Parameter awal: `num_leaves=15`, `min_data_in_leaf=50`, `learning_rate=0.03`, `feature_fraction=0.8`, `bagging_fraction=0.8`, `bagging_freq=1`, `lambda_l2=1.0`, early stopping 100 hanya di fold validasi. |
| **L4** | Kalibrasi isotonic. Ambang `p*` dari validasi, dengan batas bawah `p ≥ (1 + fees_r) / (avg_win_r + 1)`. |
| **L5** | Model disimpan di `engine/models/meta_{market}_{version}.txt` dengan metadata JSON. Sinyal terbit hanya kalau `p ≥ p*`. Simpan `signals.meta_prob`. Kalau file hilang atau fitur tidak cocok → kembali ke aturan, log peringatan. Flag `meta_model.enabled: false`. Latih ulang: kripto bulanan, IDX per kuartal, dengan versi baru setiap kali. Tambahkan `lightgbm` dan `scikit-learn` ke `requirements.txt`. **Tanpa deep learning.** |

---

## 10. Disiplin dan kontrol risiko (mulai Tahap B)

| ID | Isi |
|---|---|
| **D1** | **Benchmark:** kolom `signal_performance.benchmark_return_pct` dan `alpha_pct`. [KRIPTO] BTCUSDT (kosong untuk BTCUSDT sendiri); [IDX] `^JKSE`. Periode dari fill sampai exit, memakai close. Tampilkan rata-rata alpha di halaman Performance. |
| **D2** | **Kill switch:** tabel `strategy_controls`. Job harian per (pasar, strategi, arah, versi): ambil 30 trade SELESAI terakhir. Jeda otomatis kalau expectancy < 0 atau drawdown kumulatif ≥ 10R, lalu kirim notifikasi Inbox/Telegram. Runner mengecek status jeda sebelum menerbitkan sinyal. Melanjutkan lagi hanya manual lewat `/settings` (admin). |
| **D3** | **Log percobaan:** `engine/data/research/trials.csv` berisi waktu, commit, hash config, pasar, strategi, periode, flag, dan metrik. Diisi oleh setiap run M5, M6, U2, E2–E4. |

---

## 11. Perubahan database

Migration baru, misalnya `supabase/migrations/20261221000001_v1_1.sql`. Jangan ubah migration lama.

```sql
-- B2, B8, L5
alter table public.signals add column if not exists context_available boolean not null default true;
alter table public.signals add column if not exists tier text not null default 'signal'
  check (tier in ('signal','watchlist'));
alter table public.signals add column if not exists meta_prob numeric;

-- B7: kalau gagal karena duplikat data lama, buat sebagai partial index
--     "where created_at >= '2026-12-21'"
create unique index if not exists signals_one_per_candle
  on public.signals (asset_id, strategy_type, direction, candle_time);

-- M1, M3, D1
alter table public.signal_performance
  add column if not exists r_plan numeric,
  add column if not exists lowest_r_reached numeric default 0,
  add column if not exists last_eval_candle_ts timestamptz,
  add column if not exists benchmark_return_pct numeric,
  add column if not exists alpha_pct numeric;

-- D2
create table if not exists public.strategy_controls (
  market text not null check (market in ('crypto','idx')),
  strategy_type text not null check (strategy_type in ('scalping','intraday','breakout','swing')),
  direction text not null check (direction in ('LONG','SHORT')),
  is_paused boolean not null default false,
  paused_reason text,
  paused_at timestamptz,
  updated_at timestamptz not null default now(),
  primary key (market, strategy_type, direction)
);

-- M5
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

-- E4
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
```

- **RLS:** ikuti pola yang ada. Baca untuk `authenticated`. `strategy_controls` ditulis admin (`public.is_admin()`). `research_baselines` dan `score_calibration` hanya ditulis engine.
- **Trigger immutability:** tambahkan `tier`, `context_available`, dan `meta_prob` ke daftar kolom yang dijaga `prevent_signal_plan_update()`.
- **Tipe web:** perbarui `web/src/lib/types.ts`.

---

## 12. `strategy_params.yaml` — kunci baru

Kunci lama yang tidak disebut tetap. Semua angka di bawah adalah titik awal yang diuji di U2.

```yaml
strategy_version: "v1.1.0-dev.1"

engine:
  pipeline: "v1_1"                 # v1_0 | v1_1

general:
  min_tech_score_to_save: 60       # SC2
  min_rr_tp1_net: 1.15             # R3, setelah biaya (konsisten dengan I3)
  idx_min_sl_cost_multiple: 3.0    # I3

indicators:
  sr_max_zone_width_atr: 1.0       # B4

patterns:                          # B5 (jalur v1_0)
  marubozu_min_body_atr: 0.5
  engulfing_min_body_atr: 0.3

structure:                         # S1-S3
  pivot_n: { bias: 5, setup: 5, exec: 3 }
  max_event_age_bars: 30
  allow_choch: true
  impulse_min_atr: 2.0
  impulse_min_vol_ratio: 1.5

ob:                                # S4
  lookback_bars: 5
  zone_mode: "full"                # full | body
  require_fresh: true

fib:                               # S5
  golden_low: 0.5
  golden_high: 0.618
  invalidation: 0.786
  require_confirmed_extreme: true

zone:                              # S7
  min_confluence: 2
  overlap_tol_atr: 0.1
  max_width_atr: 1.0

trigger:                           # T1, T3
  type: "either"                   # either | engulfing | break_prev_high
  touch_window_bars: 3
  min_body_atr: 0.3
  max_body_atr: 1.5
  close_location_min: 0.6
  min_vol_ratio: 1.0

anti_chase:                        # T2
  min_retrace: 0.236
  max_close_above_zone_atr: 0.5
  rsi_max_long: 70
  rsi_min_short: 30

entry:                             # R1
  mode: "close_band"               # close_band | zone_limit
  band_atr: 0.5

sl:                                # R2
  include_fib_invalidation: false

tp:                                # R3
  front_run_atr: 0.25
  tp1_max_r: 2.0
  min_gap_r: 0.5
  tp2_fallback_r: 2.5
  tp3_fallback_r: 4.0
  tp3_cap_r: 5.0

management:                        # R4
  after_tp1: "breakeven"           # breakeven | minus_half_r | structure | none

strategies:
  breakout:
    entry_mode: "retest"           # retest | close (T5)
    retest_max_setup_bars: 5

vetoes:                            # V2, V7, V8
  overextended: { enabled: true, max_atr_from_ema20: 3.0 }
  idx_daily_spike: { enabled: true, max_daily_change_pct: 15 }
  breakout_min_adx: { enabled: true, value: 18 }
  max_atr_percentile: { enabled: false, value: 95 }

regime:                            # C4, I6
  btc_brake_enabled: true
  ihsg_brake_enabled: true
  adx_min: 25
  move_atr: 1.0
  move_bars: 6
  exit_bars: 2

crypto_funding:                    # C2
  veto_enabled: true
  overheated_long_avg_7d: 0.0003
  extreme_long_latest: 0.0005
  overheated_short_avg_7d: -0.0002
  extreme_short_latest: -0.0002

correlation:                       # C5
  enabled: true
  max_signals_per_hour_per_direction: 3

idx_sector_cap:                    # I7
  enabled: true
  max_per_sector_per_scan: 2

scoring_weights:
  technical_v11:                   # SC1 (prior, diganti di E3)
    trend_mtf: 0.20
    zone_quality: 0.30
    trigger: 0.15
    momentum: 0.10
    room_risk: 0.15
    participation: 0.10

meta_model:                        # L5
  enabled: false

kill_switch:                       # D2
  enabled: true
  window_trades: 30
  max_drawdown_r: 10
```

---

## 13. Tes

**Diubah** (jelaskan perubahan angka di PR):

- `test_forward_test_no_timeout_runs_until_sl_or_tp` → TIMEOUT (M2)
- `test_evaluation_simulator_golden_table_5_7` dan `test_incremental_forward_test_matches_section_5_7` (M3)
- `test_risk_manager_worst_entry_rr_and_rejections` (B1, B3, I3)
- `test_candlestick_patterns_engulfing_and_marubozu` (B5)
- `test_strategy_params_v1_loaded` (sekarang mengecek `v1.0.0`) → disesuaikan

**Ditambah:**

| Area | Tes |
|---|---|
| Pengukuran | M1 wick SL, candle sebelum `created_at` tidak dipakai, idempoten · M2 TIMEOUT · M3 R terbatas · M5 baseline 33–42% · M6 paritas |
| Struktur | S1 pivot tidak dipakai sebelum N bar kanan · S2 BOS hanya dari close · S3 impulse < 2 ATR ditolak, Fib tidak dibuat dari ujung yang belum terkonfirmasi · S4 OB yang sudah disentuh tidak dipakai · S7 confluence 1 ditolak saat `min_confluence = 2` |
| Trigger | T2 close di Fib 0,1 ditolak · T3 body 1,8 ATR ditolak, body 0,2 ATR ditolak · T4 satu set hanya satu sinyal · T5 retest setelah 6 bar Setup ditolak |
| Rencana | R2 SL di luar batas ditolak (tidak digeser) · R3 resistance di 1,2R ditolak; tidak ada resistance → TP3 = 4R dibatasi 5R; `rr_net` memperhitungkan biaya · I3 IDX SL 2% di harga 1.000 ditolak |
| Rezim | C4 histeresis (butuh 2 bar untuk kembali Netral) · C2 veto funding · I6 rem IHSG |
| Batas | C5 sinyal keempat searah dalam 60 menit tidak terbit · I7 sektor ketiga tidak terbit |
| Lain-lain | B7 dedupe · B8 tier watchlist tanpa notifikasi · I1 bar parsial dibuang · I2 IDX tidak pernah SHORT · I4 resample hanya minggu selesai · D2 kill switch |

---

## 14. Di luar lingkup (jangan dikerjakan)

- Memanggil LLM saat runtime, termasuk "debat agen".
- Deep learning (LSTM, TCN, Transformer, GAN, RL).
- Funding arbitrage.
- Short di IDX dalam bentuk apa pun.
- Elliott Wave, harmonic, chanlun.
- Mengubah atau menghapus sinyal lama, atau melonggarkan trigger immutability.
- Deflated Sharpe/PBO (cukup holdout + log percobaan; boleh ditambahkan nanti).
- Menyamakan analisa on-demand browser dengan engine (B9 hanya memberi label).
- Menggeser SL atau TP supaya sinyal lolos batas.

---

## 15. Opsional — butuh keputusan pemilik

**[IDX] Ranking mingguan top-N (LONG):** setiap Jumat, ranking universe likuid berdasarkan z-score dari momentum 6 bulan, volatilitas 20 hari (lebih rendah lebih baik), likuiditas, dan jarak ke high 52 minggu. Ambil 10 teratas dengan bobot sama, tahan 1 minggu, bandingkan dengan IHSG. Ini mengubah konsep produk, jadi **jangan dikerjakan tanpa persetujuan**.

---

## 16. Asal ide

| Ide | Sumber |
|---|---|
| BOS/ChoCH, OB, FVG sebagai displacement | Vibe-Trading (HKUDS), skill `smc` |
| Rezim funding, voting tren-momentum-volume, eksekusi di open berikutnya, walk-forward | Vibe-Trading: `crypto-derivatives`, `technical-basic`, `backtest-diagnose` |
| Triple-barrier, MFE/MAE, meta-labeling, holdout, kill switch, "exit tidak bisa memperbaiki entry yang buruk" | ML for Trading edisi 3 (Stefan Jansen) |
| Seleksi berbasis IC, CV deret waktu dengan purge | ML for Algorithmic Trading edisi 2 (Stefan Jansen) |
| Argumen lawan → veto, penilaian terhadap benchmark | TradingAgents (Tauric Research) |
| Checklist validasi backtest | awesome-quant, `docs/choosing-backtesting.md` |
| Top-Down MTF, OB + Fib 0,5–0,618, anti-chasing, TP dinamis + front-run, rem BTC, batas korelasi | Plan v1.1 pemilik |
