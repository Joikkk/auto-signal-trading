"""Cycle-level Correlation Cap (C5) and IDX Sector Cap (I7) (PLAN_V1.1 §6.5 V9, §6.7 C5, §6.8 I7)."""
from __future__ import annotations

from typing import Any


def apply_crypto_correlation_cap(
    drafts: list[Any],
    *,
    existing_counts_1h: dict[str, int],
    max_per_hour_per_direction: int = 3,
    enabled: bool = True,
) -> tuple[list[Any], list[Any]]:
    """
    C5: Sorts cycle drafts by confidence_score descending and keeps up to
    `max_per_hour_per_direction` per direction (accounting for DB signals published
    in the last 60 minutes). Returns (accepted, skipped_cap).
    """
    ranked = sorted(drafts, key=lambda d: float(getattr(d, "confidence_score", 0.0)), reverse=True)
    if not enabled:
        return ranked, []

    counts = {k: int(v) for k, v in existing_counts_1h.items()}
    accepted: list[Any] = []
    skipped: list[Any] = []

    for d in ranked:
        # Watchlist tier signals do not consume signal-tier correlation quota
        if getattr(d, "tier", "signal") != "signal":
            accepted.append(d)
            continue
        direction = str(getattr(d, "direction", "LONG"))
        used = counts.get(direction, 0)
        if used >= max_per_hour_per_direction:
            skipped.append(d)
        else:
            counts[direction] = used + 1
            accepted.append(d)

    return accepted, skipped


def apply_idx_sector_cap(
    drafts_with_sector: list[tuple[Any, str | None]],
    *,
    max_per_sector: int = 2,
    enabled: bool = True,
) -> tuple[list[tuple[Any, str | None]], list[tuple[Any, str | None]]]:
    """
    I7: Keeps at most `max_per_sector` signals per sector per EOD scan, choosing highest
    confidence_score first. Assets without a sector share the 'UNKNOWN' bucket.
    Returns (accepted, skipped_cap).
    """
    ranked = sorted(
        drafts_with_sector,
        key=lambda pair: float(getattr(pair[0], "confidence_score", 0.0)),
        reverse=True,
    )
    if not enabled:
        return ranked, []

    counts: dict[str, int] = {}
    accepted: list[tuple[Any, str | None]] = []
    skipped: list[tuple[Any, str | None]] = []

    for draft, sector in ranked:
        key = (sector or "").strip().upper() or "UNKNOWN"
        used = counts.get(key, 0)
        if used >= max_per_sector:
            skipped.append((draft, sector))
        else:
            counts[key] = used + 1
            accepted.append((draft, sector))

    return accepted, skipped
