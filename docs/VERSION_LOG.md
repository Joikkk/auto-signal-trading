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
