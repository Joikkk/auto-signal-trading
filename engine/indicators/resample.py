"""IDX daily partial-bar filtering (I1) and completed-week W-FRI resampling (I4)."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd

WIB = ZoneInfo("Asia/Jakarta")


def drop_partial_idx_1d_bar(
    df_1d: pd.DataFrame, now_wib: datetime | None = None
) -> pd.DataFrame:
    """
    I1: On an IDX trading day before 16:15 WIB, drop the last 1D bar if its calendar date
    in WIB is today (market hasn't closed yet).
    """
    if df_1d is None or df_1d.empty or "ts_ms" not in df_1d.columns:
        return df_1d
    now = now_wib.astimezone(WIB) if now_wib is not None else datetime.now(WIB)
    if now.weekday() >= 5:
        return df_1d
    if (now.hour, now.minute) >= (16, 15):
        return df_1d

    today_str = now.strftime("%Y-%m-%d")
    last_ts = int(df_1d["ts_ms"].iloc[-1])
    last_date_wib = datetime.fromtimestamp(last_ts / 1000.0, tz=timezone.utc).astimezone(WIB).strftime("%Y-%m-%d")
    if last_date_wib == today_str:
        return df_1d.iloc[:-1].copy()
    return df_1d


def resample_weekly(
    df_1d: pd.DataFrame,
    now_wib: datetime | None = None,
) -> pd.DataFrame:
    """
    I4: Resamples 1D OHLCV DataFrame into weekly (W-FRI) candles:
    first open, max high, min low, last close, sum volume.
    STRICTLY returns only completed weeks (never includes an in-progress week).
    """
    if df_1d is None or df_1d.empty or "ts_ms" not in df_1d.columns:
        return pd.DataFrame(columns=["ts_ms", "open", "high", "low", "close", "volume"])

    work = df_1d.copy()
    work["_dt"] = pd.to_datetime(work["ts_ms"], unit="ms", utc=True).dt.tz_convert(WIB)
    work = work.set_index("_dt").sort_index()

    agg = work.resample("W-FRI").agg(
        {
            "ts_ms": "last",
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
        }
    ).dropna(subset=["open", "high", "low", "close"])

    if agg.empty:
        return pd.DataFrame(columns=["ts_ms", "open", "high", "low", "close", "volume"])

    # Determine reference cutoff: a W-FRI bin ending on date D is complete only if
    # D is strictly before today's WIB date, OR D == today and WIB >= 16:15 (or weekend).
    if now_wib is not None:
        ref = now_wib.astimezone(WIB)
        completed_mask = []
        for idx_dt in agg.index:
            bin_date = idx_dt.date()
            ref_date = ref.date()
            if bin_date < ref_date:
                completed_mask.append(True)
            elif bin_date == ref_date and (ref.weekday() >= 5 or (ref.hour, ref.minute) >= (16, 15)):
                completed_mask.append(True)
            else:
                completed_mask.append(False)
        agg = agg[completed_mask]
    else:
        # When called purely on historical data without `now_wib`, drop the last week
        # if the last daily candle's weekday is before Friday (i.e. week not yet ended).
        last_bar_dt = work.index[-1]
        if last_bar_dt.weekday() < 4:  # Mon(0)..Thu(3) -> in-progress week
            agg = agg.iloc[:-1]

    if agg.empty:
        return pd.DataFrame(columns=["ts_ms", "open", "high", "low", "close", "volume"])

    out = agg.reset_index(drop=True)
    out["ts_ms"] = out["ts_ms"].astype("int64")
    return out[["ts_ms", "open", "high", "low", "close", "volume"]]
