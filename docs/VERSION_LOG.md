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
