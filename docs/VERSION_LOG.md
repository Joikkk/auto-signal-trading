# Log Versi Strategi (`strategy_version`)

Setiap perubahan logika sinyal **wajib** menaikkan `strategy_version` di
`engine/config/strategy_params.yaml`, supaya data forward test di halaman
Performance bisa dipisah per versi.

| Versi | Mulai berlaku | Isi |
|---|---|---|
| `v1.0.0` | awal | Pipeline lama (`engine.pipeline: v1_0`). |
| `v1.1.0-dev.1` | B1 (`fde7744`) s/d `3cfb8e0` | Pipeline v1.1 Tahap B + tuning trigger (`185238c`) + revisi C0 (`939b5d3`). **Catatan:** beberapa perubahan logika terjadi di dalam label ini tanpa naik versi, jadi data `dev.1` adalah campuran beberapa kondisi logika. |
| `v1.1.0-dev.2` | commit SC2 gate (21 Des 2026) | Gerbang skor 65 setelah konteks (live = backtest), aturan MISSED Watch Zone di TP1, filter bukti E2 (flag, default off), bonus `sr_touches` dihapus dari `zone_quality`. Lihat `git log`. |
