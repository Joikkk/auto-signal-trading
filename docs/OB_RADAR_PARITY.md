# Deterministic OB Radar & Screener — Parity Notes & Indicator Guide (v2.0.0-ob-radar)

> **Mode Operasi:** 100% Deterministik, **No Auto-Trade / No Signal Calls**. Seluruh eksekusi order otomatis, auto-entry, TP/SL otomatis, dan pembuatan sinyal buy/sell call dinonaktifkan melalui `ob_radar.disable_all_signal_calls: true` dan `ob_radar.disable_auto_trade: true` di `engine/config/strategy_params.yaml`.

---

## 1. Pasangan Timeframe Independen (Tanpa H1/M5 Baru)

| Group | HTF (OB & Context) | LTF (Bounce & CHoCH) | Tag Telegram |
| :--- | :--- | :--- | :--- |
| **`2H`** | `2h` | `15m` (`M15`) | `[2H][BOUNCE]`, `[2H][BOUNCE_WITH_CHOCH]` |
| **`H4`** | `4h` | `15m` (`M15`) | `[H4][BOUNCE]`, `[H4][BOUNCE_WITH_CHOCH]` |
| **`D1`** | `1d` | `1h` (`H1`) | `[D1][BOUNCE]`, `[D1][BOUNCE_WITH_CHOCH]` |

Setiap grup berdiri independen di UI (`ObRadarBoard.tsx`) maupun output Telegram.

---

## 2. Pine Script → Python Parity Notes

### A. OB Source #1 — `Order Blocks & Breaker Blocks` (LuxAlgo)
- **Sumber Pine:** `Order_Blocks_&_Breaker_Blocks.txt` (`length=10`, `showBull=3`, `showBear=3`, `useBody=false`)
- **Implementasi Python:** `detect_ob_breaker_blocks()` di `engine/indicators/ob_radar_indicators.py`
- **Parity:**
  - `swings(10)` memakai `upper = highest(high, 10)` dan `lower = lowest(low, 10)` secara kausal (`high[i-10] > upper -> os=0`, `low[i-10] < lower -> os=1`).
  - Bullish OB terbentuk saat `close > top.y` (belum `crossed`), mencari candle dengan `min` terendah pada `[top.x + 1 .. i - 1]`. Bearish OB simetris saat `close < btm.y`.
  - **Breaker Block:** Bullish OB berubah `breaker=True` saat `min(open, close) < btm`; dihapus jika sesudahnya `close > top`. Bearish OB berubah `breaker=True` saat `max(open, close) > top`; dihapus jika sesudahnya `close < btm`. Flag `is_breaker` diteruskan ke state `BROKEN` di Radar.

### B. OB Source #2 — `Order Block Detector` (LuxAlgo Volume Pivot)
- **Sumber Pine:** `Order_Block_Detector.txt` (`length=5`, `bull_ext_last=3`, `bear_ext_last=3`, `mitigation='Wick'`)
- **Implementasi Python:** `detect_ob_volume_detector()` di `engine/indicators/ob_radar_indicators.py`
- **Parity:**
  - `phv = ta.pivothigh(volume, 5, 5)` dievaluasi strictly kausal pada bar `i` untuk kandidat pivot di `p = i - 5`.
  - Bullish OB (`phv and os == 1`): `[low[p], hl2[p]]`. Bearish OB (`phv and os == 0`): `[hl2[p], high[p]]`.
  - Mitigasi: `Wick` (`lowest(low, 5) < btm` / `highest(high, 5) > top`) atau `Close` (`lowest(close, 5)` / `highest(close, 5)`).

### C. OB Source #3 — `Smart Money Concepts` (LuxAlgo)
- **Sumber Pine:** `SMC_Lux_Algo.txt` (`swingsLengthInput=50`, `internal=5`, `atrMeasure=ta.atr(200)`, `highVolatilityBar=(high-low) >= 2*atrMeasure`)
- **Implementasi Python:** `detect_ob_smc_luxalgo()` di `engine/indicators/ob_radar_indicators.py` (memakai `run_luxalgo_structure` di `engine/strategies/smc_ob_luxalgo.py`).
- **Parity & Skoring:**
  - Internal OB (`max 5`) & Swing OB (`max 5`) keduanya dilacak dengan `parsedHigh`/`parsedLow` swap pada bar volatilitas tinggi dan mitigasi `Close`.
  - Dalam skoring `X/3`, seluruh OB dari `SMC_LUXALGO` yang overlap pada klaster yang sama **dihitung maksimal +1 poin** (1 poin per indikator).

### D. `Stoch RSI`
- **Sumber Pine:** `Stoch_RSI.txt` (`lengthRSI=14`, `lengthStoch=14`, `smoothK=3`, `smoothD=3`)
- **Implementasi Python:** `compute_stoch_rsi()` di `engine/indicators/ob_radar_indicators.py`
- **Parity:** `rsi1 = Wilder RSI(14)` → `stoch(rsi1, 14)` → `k = SMA(3)` → `d = SMA(3)`. Label: `OVERSOLD` (`k <= 20`), `OVERBOUGHT` (`k >= 80`), `NEUTRAL` (`20 < k < 80`).

---

## 3. Panduan Baca Indikator Native (Non-Call)

1. **Ichimoku Cloud (9 / 26 / 52, displacement 26):**
   - **Posisi terhadap Kumo:** `ABOVE_KUMO` (struktur bullish), `BELOW_KUMO` (struktur bearish), `INSIDE_KUMO` (area transisi / range).
   - **Kumo Twist:** Persilangan `Senkou A` & `Senkou B` masa depan (`BULLISH_TWIST` / `BEARISH_TWIST`) sebagai peringatan dini perubahan rezim tren.
   - **Konteks Non-Call:** Digunakan sebagai filter konteks apakah pantulan OB searah struktur awan atau sedang berada di dalam konsolidasi.
2. **ADX (+DI / -DI, Wilder 14):**
   - `ADX < 20`: `SIDEWAYS` / choppy — rawan whipsaw, pantulan OB lebih berisiko gagal.
   - `20 <= ADX < 25`: `WEAK_TREND` — tren mulai terbentuk.
   - `ADX >= 25`: `STRONG_TREND` — arah dominan ditentukan oleh `+DI > -DI` (naik) atau `-DI > +DI` (turun).
3. **EMA 21, EMA 50, EMA 200:**
   - `BULL_FULL`: `EMA 21 > EMA 50 > EMA 200` (uptrend sehat).
   - `BULL_CAUTION`: `EMA 50 > EMA 200` namun `EMA 21 <= EMA 50` (pullback dalam / momentum melemah).
   - `BEAR_FULL` / `BEAR_CAUTION`: simetris untuk downtrend.

---

## 4. Aturan Skoring `X/3`, 2-Stage Bounce (Close Body + ATR), & Pinning

- **Skoring `X/3`:** Klaster OB searah dalam toleransi `0.5 * HTF_ATR` digabung dan diberi skor `len(distinct_sources)` (`1/3`, `2/3`, atau `3/3`).
- **2-Stage Bounce:**
  1. `IN_RANGE`: Harga saat ini atau close LTF terakhir berada di dalam `[ob_low, ob_high]`.
  2. `BOUNCE`: Harga menyentuh OB dalam 16 bar LTF terakhir, lalu **body close LTF** keluar searah pantulan dengan jarak `>= 0.25 * LTF_ATR` (menolak wick tipis/noise), belum ada CHoCH LTF.
  3. `BOUNCE_WITH_CHOCH`: Memenuhi `BOUNCE` + terkonfirmasi **CHoCH berbasis `close` body** di LTF pasangan (`M15` untuk `2H`/`H4`, `H1` untuk `D1`) dengan jarak breakout `>= 0.20 * LTF_ATR`.
  4. `BROKEN`: Body close HTF menembus sisi luar OB atau `is_breaker=True` dari OB Source #1.
- **Urutan Pinning Internal per Grup (`2H`, `H4`, `D1`):**
  1. **Pinned #1:** `BOUNCE_WITH_CHOCH` (`3/3` → `1/3`)
  2. **Pinned #2:** `BOUNCE` (`3/3` → `1/3`)
  3. **Main List:** `IN_RANGE` (`3/3` → `2/3` → `1/3`)
  4. **Terpisah:** `BROKEN` / Breaker (`3/3` → `1/3`)
