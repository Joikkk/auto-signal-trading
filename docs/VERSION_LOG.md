# Log Versi Strategi (`strategy_version`)

Setiap perubahan logika sinyal **wajib** menaikkan `strategy_version` di
`engine/config/strategy_params.yaml`, supaya data forward test di halaman
Performance bisa dipisah per versi.

| Versi | Mulai berlaku | Isi |
|---|---|---|
| `v1.0.0` | awal | Pipeline lama (`engine.pipeline: v1_0`). |
| `v1.1.0-dev.1` | B1 (`fde7744`) s/d `3cfb8e0` | Pipeline v1.1 Tahap B + tuning trigger (`185238c`) + revisi C0 (`939b5d3`). **Catatan:** beberapa perubahan logika terjadi di dalam label ini tanpa naik versi, jadi data `dev.1` adalah campuran beberapa kondisi logika. |
| `v1.1.0-dev.2` | 21 Des 2026 (`e508d24` s/d push batch ini) | **Logika sinyal:** (1) gerbang skor 65 dicek SETELAH konteks di live runner (sama dengan backtest); (2) Watch Zone (`limit_watch`/`zone_limit`) baru MISSED kalau harga sampai TP1 sebelum terisi (`entry.watch_zone_missed_at_tp1: true`), di live, backtest, dataset, dan web; (3) bonus `sr_touches` di `zone_quality` dimatikan (`scoring.zone_sr_touches_bonus: false`, IC E2 −0.14); (4) filter bukti E2 (`evidence_filters`) tersedia tapi **OFF**; (5) `UUSDT` dikecualikan dari universe kripto. **Riset:** dataset ambil histori penuh (tanpa batas 40k bar) + cek cakupan cache, universe IDX diurutkan likuiditas, baris NO_FILL disimpan (`filled=0`), kolom `strategy_version`; kalibrasi E4 walk-forward, holdout E5 hanya dengan `--run-holdout` (sekali per versi, dikunci); `filter_study.py` baru. |
| `v1.1.0-dev.3` | 21 Des 2026 | **Aturan TIMEOUT hybrid** (sama di live forward test, backtester, dan build_dataset): scalping tetap 4 jam; intraday crypto 3 hari (dulu 24 jam) & IDX 3 hari bursa (dulu tutup hari yang sama); breakout crypto 14 hari (dulu 5) & IDX 10 hari bursa (dulu 5); swing **tanpa timeout** (`disable_timeout: true`, `max_hold_until = NULL`) — jalan sampai SL atau TP akhir. Riset: trade yang datanya habis sebelum exit dicatat `OPEN` (bukan TIMEOUT) dan tidak ikut kalibrasi. Hold IDX untuk exec 1h dihitung per hari bursa (5 bar 1h per hari). Logika entry tidak berubah. |

### Riset terpisah: S/R Reaction engine (`sr_reaction.version: sr-0.1`)
Tidak mengubah sinyal live (live tetap memakai pipeline v1.1 di atas), jadi `strategy_version` tidak naik.
Arah di TF bias, zona (S/R, FVG, Order Block, Fib, level breakout yang berbalik peran) di TF lokasi,
entry saat ada reaksi candle (engulfing / pin bar / micro break) di TF timing. SL di luar zona TF lokasi,
minimal 0,5 ATR dan minimal biaya/0,2 (fee <= 0,2R). Paket: scalping 1H>15m>1m (1 tahun, 12 koin
volatilitas menengah tanpa BTC/ETH), intraday 4H>1H>5m & 15m, swing 1D>4H>15m & 1H, breakout
1D>4H>15m & 1H, position 1W>1D>4H. Alat: `engine.research.build_sr_dataset` + `engine.research.sr_report`.

### Riset `sr-0.2` (tidak mengubah live)
Hasil sr-0.1: semua paket rugi; win rate 38–41% = setara masuk acak (peluang +1,5R sebelum -1R pada
random walk = 40%), kerugian ≈ fee. Perubahan: (1) kolom varian **trailing stop** (aktif setelah +1R,
2,5 ATR lokasi, tanpa TP tetap); (2) arah **struktur market** di TF bias (HH/HL, LH/LL, ChoCH = "awal")
dicatat berdampingan dengan EMA 20/50, riset tidak memfilter arah (`trend_gate: none`) supaya semua
kombinasi bisa dibandingkan di laporan; (3) paket pembanding **trend_1d / trend_4h** (Donchian 20 hari /
60 bar 4H, stop 2 ATR, trailing 3 ATR). Simulator trailing & TP tetap divalidasi di random walk tanpa
tren: hasil ≈ 0 (tidak ada bias).


### Riset `tv-0.1` "Indikator TradingView trial" (tidak mengubah live)
Sumber: Pine Script **Smart Money Concepts [LuxAlgo]** (© LuxAlgo, lisensi CC BY-NC-SA 4.0 — dipakai untuk
riset pribadi non-komersial) dan strategi **"30 Days"** (Supertrend 15/5). Port Python di
`engine/strategies/tv_trial.py`: struktur internal (5) & swing (50), BOS/CHoCH, Order Block internal &
swing seperti indikator (hanya 5 OB terbaru yang masih hidup per jenis). Alur: OB di TF lokasi (besar) →
harga menyentuh OB → konfirmasi BOS/CHoCH internal di TF timing (kecil) dalam 48 bar → entry. SL di bawah
/atas titik sapuan sejak sentuhan (+0,2 ATR kecil, minimal 1 ATR kecil dan fee ≤ 0,2R). OB batal kalau
candle **close** tembus (kolom `ob_wicked` = 1 kalau wick sudah tembus, artinya di TradingView OB itu
sudah hilang). Supertrend, warna candle (tren internal), struktur swing & EMA dicatat sebagai kolom filter.
Paket: `tv_1h_5m` (4H>1H>5m), `tv_4h_15m` (1D>4H>15m), `tv_1d_1h` (1W>1D>1H). Validasi random walk murni:
hasil ≈ −fee (tidak ada bias melihat masa depan).

### Live `trend-0.1` — trend following forward test (berjalan berdampingan dengan v1.1)
Strategi baru di screening utama kripto, label versi sendiri `trend-0.1` (parameter v1.1 tidak berubah,
jadi `strategy_version` v1.1 tetap `v1.1.0-dev.3`).
- `trend_1d`: close harian tembus high/low 20 hari → LONG/SHORT; stop awal 2 ATR; keluar trailing stop
  3 ATR yang digeser tiap close harian (UTC). Tanpa filter arah. Koin minimal 200 hari data.
- `trend_4h`: close 4H tembus high/low 60 candle; stop 2 ATR; trailing 3 ATR tiap close 4H. Hanya jika
  EMA 20/50 DAN struktur (HH/HL, termasuk ChoCH) di 1D searah.
- Memindai SEMUA koin (sejak 21 Des 2026 malam, `only_liquid: false`). Koin likuid (volume 24 jam ≥ batas
  stage-1) = tier `signal`, koin tidak likuid = tier `watchlist` (label "Likuiditas Rendah"). TANPA batas
  jumlah sinyal harian (`max_new_per_day_per_direction: null`). Semua sinyal trend (termasuk watchlist)
  dikirim ke Telegram/Inbox beserta notifikasi hasil (SL/TRAIL); penyaringan lewat skor minimal tiap user
  (skor trend tetap 80) dan batas Telegram per jam di Settings. Satu posisi terbuka per koin per strategi.
- Tidak ada TP tetap: TP1–TP3 di sinyal = referensi 1R/2R/3R. Hasil keluar: `SL` (stop awal) atau
  `TRAIL` (stop sudah bergeser). Tanpa timeout. Skor tampilan tetap 80 (bukan skor probabilitas).
- Forward test memakai candle 5m: isi di open candle 5m pertama setelah terbit; stop dicek dulu, trailing
  hanya bergeser saat candle menutup bar 1D/4H — sama dengan backtest (diuji paritas di test_trend_live).
- WAJIB: jalankan `supabase/migrations/20261222000001_trend.sql` di Supabase (tipe strategi baru,
  outcome TRAIL, kolom trail_stop/trail_best/exit_price). Tanpa itu, sinyal trend gagal disimpan (dicatat
  di log), v1.1 tetap jalan.

### Shadow versions (dev.1 & dev.2 dijalankan ulang di engine yang sama)
`shadow_versions` di YAML: setiap candle baru kripto dinilai sekali lagi dengan aturan dev.1 dan dev.2
memakai data yang sama (tanpa download tambahan). Sinyalnya disimpan dengan `strategy_version` masing-masing,
ditandai `rule_breakdown.shadow = true`, TIDAK dikirim ke Telegram/Inbox dan disembunyikan dari papan
utama; terlihat di halaman Performance (pilih versinya). Perbedaan yang direproduksi:
- dev.1: gerbang skor 65 di skor teknikal SEBELUM konteks, bonus `sr_touches` aktif, Watch Zone MISSED
  memakai aturan 0,45 lama, timeout lama (intraday 24 jam, breakout 5 hari, swing 20 hari).
- dev.2: gerbang setelah konteks, bonus mati, Watch Zone MISSED di TP1, timeout lama.
- dev.3 = versi utama. Cap korelasi & cooldown dihitung per versi. Versi utama selalu diterbitkan dulu.
Catatan: dev.1 asli adalah campuran beberapa kondisi logika; shadow dev.1 memakai kondisi terakhirnya.
Hanya kripto. WAJIB migration `20261222000002_shadow_versions.sql` (unique index per versi); tanpa itu
sinyal shadow pada candle yang sama dengan versi utama dilewati (duplikat), sisanya tetap jalan.

### Live `v1.0.0-intraday` — intraday kripto kembali ke algoritma awal (21 Des 2026, ~23:45 WIB)
Permintaan pemilik: intraday memakai filter/sortir/analisa versi awal (sebelum evaluasi M1–M6) supaya call
banyak; performa dievaluasi bertahap.
- Algoritma v1.0.0 dibekukan apa adanya dari commit `f254ab1` ke `engine/legacy_v10/` (file disalin utuh,
  hanya import diarahkan ke paket itu) + `params_v1_0_0.yaml`. Adapter: `engine/strategies/legacy_intraday.py`.
- Aturan v1.0: 15m/1h/4h, volume ≥ 1,3× MA20, tren EMA exec searah + (di zona S&R / ≤1 ATR / pola candle
  atau chart), SL 0,8–3% dari swing terkonfirmasi, RR TP1 ≥ 1,5, gerbang `max(teknikal, konteks, gabungan) ≥ 65`
  (konteks = F&G + perubahan 24 jam, seperti v1.0). Tanpa rem regime, veto, atau cap korelasi.
- Publish & forward test memakai aturan sekarang: timeout intraday **3 hari (tidak diubah)**, TTL 120 menit,
  cooldown 120 menit per versi, TP 1/3 + BE setelah TP1. Koin tidak likuid = tier `watchlist` tetapi tetap
  dikirim ke Telegram (`rule_breakdown.notify_all_tiers`).
- Hanya **250 pair paling likuid** (volume 24 jam) yang dianalisa untuk intraday v1.0 (`top_n_liquid: 250`),
  untuk menghindari koin tipis yang mudah dimanipulasi.
- **Status (22 Des 2026):** **DIMATIKAN** (`legacy_intraday.enabled: false`). Sinyal lama tetap tersimpan & tampil di Performance; intraday kripto utama otomatis kembali ke `v1.1.0-dev.3`.
- v1.1 intraday utama (dev.3) berjalan kembali; shadow dev.1/dev.2 tetap berjalan. Breakout & swing tetap v1.1 dev.3.
- Web Performance: TIMEOUT dengan `realized_r > 0` masuk tab TP/BEP/Trail, `≤ 0` masuk tab SL (label status
  tetap "Tutup Timeout"). Win rate memang sudah dihitung dari tanda `realized_r` (TIMEOUT ikut).

### Modul Baru `smc-ob-0.1` — SMC Order Block + Engulfing / CHoCH & Matrix 16 Kombinasi (22 Des 2026)
Strategi deterministik baru khusus kripto (berjalan berdampingan tanpa mengubah `v1.1.0-dev.3`, `v1.0.0-intraday`, maupun `trend-0.1`):
- **Arsitektur 3-Stage ringan:**
  - Stage 1 (`WATCHLIST` di SQLite + `public.ob_watchlist`, **tidak ditampilkan di UI**): scan HTF hanya saat candle HTF tutup (`D1_H1`, `H4_M15`, `H1_M5`; tanpa `M15->M1`), wajib searah `EMA 50/200`, flag `EMA 21` (`NORMAL`/`CAUTION`), OB + FVG + BOS Pivot-5. Pruning otomatis jika body close HTF tembus batas luar OB (wick tidak membatalkan), EMA 50/200 berbalik, atau `entry_count >= 2`.
  - Stage 2 (`PREPARE_FOR_ENTRY`, **ditampilkan di UI papan utama**): hanya memantau koin di `WATCHLIST`; saat harga masuk zona HTF OB, memicu refinement LTF OB + FVG terbuka (fallback 50% HTF OB).
  - Stage 3 (`SIGNAL_ENTRY`): konfirmasi Track A (Strong/Weak Engulfing + filter candle abnormal `> 2.0x ATR` jadi Limit Fibo 50%) atau Track B (LTF CHoCH Pivot-3 + LTF OB+FVG Limit Order), TTL Limit 15 candle LTF (`CANCELED`), anti-retest LTF OB sama, maks 2 entry/HTF OB.
- **Matrix Backtest 16 Kombinasi:** `engine/research/backtest_smc_matrix.py` menguji `2 Track (A/B) × 2 SL (SL_50_ATR, SL_100_ATR) × 4 TP (TP_RR_2, TP_RR_3, TP_RR_5, TP_FIBO_786)` tanpa spread, dengan fee standar kripto, dan breakdown `NORMAL` vs `CAUTION`.
- **Migration (opsional untuk live Stage 2 UI & Stage 3 DB):** `supabase/migrations/20261223000001_smc_ob.sql` (idempoten; membuat tabel `public.ob_watchlist` & menambah tipe `smc_ob`).
