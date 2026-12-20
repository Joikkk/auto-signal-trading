"""Unit tests for v1.1 Tahap B §6.2 deterministic structure (S1–S7)."""
from __future__ import annotations

import pandas as pd

from engine.indicators.structure import (
    bias_gate_passes,
    detect_structural_trend,
    get_role_pivots,
)


def _df_from_hlc(highs: list[float], lows: list[float], closes: list[float], opens: list[float] | None = None, vols: list[float] | None = None) -> pd.DataFrame:
    n = len(closes)
    opens = opens or closes
    vols = vols or [1000.0] * n
    return pd.DataFrame(
        {
            "ts_ms": [1_700_000_000_000 + i * 3600_000 for i in range(n)],
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": vols,
        }
    )


def test_s1_pivot_anti_lookahead_and_structural_trend():
    # Construct a clear UP sequence: L1(90) -> H1(110) -> L2(95) -> H2(120)
    # Followed by only 3 trailing bars after H2: with N=5, H2 is NOT confirmed yet; with N=3, H2 IS confirmed.
    closes = [
        100, 98, 96, 94, 92, 90,  # idx 5 = L1 (90)
        93, 97, 101, 105, 108, 110,  # idx 11 = H1 (110)
        107, 104, 101, 98, 96, 95,  # idx 17 = L2 (95)
        99, 104, 109, 114, 118, 120,  # idx 23 = H2 (120)
        117, 115, 114,  # only 3 right bars (idx 24, 25, 26)
    ]
    highs = [c + 1.0 for c in closes]
    lows = [c - 1.0 for c in closes]
    df = _df_from_hlc(highs, lows, closes)

    # Setup N=5: pivot at idx 23 needs idx 28 -> must NOT be confirmed at len=27
    pivots_setup = get_role_pivots(df, role="setup")
    assert all(p.index != 23 for p in pivots_setup), "Pivot must not be used before N right bars close"

    # Exec N=3: pivot at idx 23 needs idx 26 -> confirmed at len=27
    pivots_exec = get_role_pivots(df, role="exec")
    assert any(p.index == 23 and p.kind == "HIGH" for p in pivots_exec)
    assert detect_structural_trend(df, window_n=3) == "UP"

    # Add 2 more trailing bars so idx 23 is confirmed for N=5 as well
    closes_more = closes + [113, 112]
    df_more = _df_from_hlc([c + 1.0 for c in closes_more], [c - 1.0 for c in closes_more], closes_more)
    assert detect_structural_trend(df_more, window_n=5) == "UP"

    # Hard bias gate
    assert bias_gate_passes("LONG", "UP") is True
    assert bias_gate_passes("LONG", "NEUTRAL") is True
    assert bias_gate_passes("LONG", "DOWN") is False
    assert bias_gate_passes("SHORT", "UP") is False
    assert bias_gate_passes("SHORT", "DOWN") is True
