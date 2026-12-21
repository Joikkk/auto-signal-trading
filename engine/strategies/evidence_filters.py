"""
Evidence filters from Tahap C E2 (feature IC on the 2y crypto intraday dataset):
  fees_r      IC -0.42  (biaya besar relatif ke SL -> hasil jelek)  -> crypto_max_fees_r
  headroom_r  IC +0.25  (ruang ke resistance/support berikut)      -> min_headroom_r
  adx_setup   IC +0.15  (tren di TF setup)                         -> min_adx_setup
  sr_touches  IC -0.14  (level yang sudah sering disentuh melemah) -> max_sr_touches

All thresholds are OFF by default (`evidence_filters.enabled: false`, values null). Turn one on only
after `python -m engine.research.filter_study` shows it improves OUT-OF-SAMPLE expectancy.
Never applied in research_mode (datasets must contain every candidate so the study is unbiased).
"""
from __future__ import annotations

from typing import Any


def _num(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def evidence_filter_reject(
    *,
    market: str,
    fees_r: float | None,
    headroom_r: float | None,
    adx_setup: float | None,
    sr_touches: int | None,
    params: dict[str, Any],
) -> str | None:
    """Returns a reject reason, or None when the candidate passes (or filters are disabled)."""
    cfg = params.get("evidence_filters") or {}
    if not cfg.get("enabled", False):
        return None

    max_fees = _num(cfg.get("crypto_max_fees_r")) if market == "crypto" else _num(cfg.get("idx_max_fees_r"))
    if max_fees is not None and fees_r is not None and float(fees_r) > max_fees:
        return f"ef_fees_r({float(fees_r):.3f}>{max_fees})"

    min_head = _num(cfg.get("min_headroom_r"))
    # headroom_r None = no opposing level found (unlimited room) -> passes
    if min_head is not None and headroom_r is not None and float(headroom_r) < min_head:
        return f"ef_headroom_r({float(headroom_r):.2f}<{min_head})"

    min_adx = _num(cfg.get("min_adx_setup"))
    if min_adx is not None and adx_setup is not None and float(adx_setup) < min_adx:
        return f"ef_adx_setup({float(adx_setup):.1f}<{min_adx})"

    max_touch = _num(cfg.get("max_sr_touches"))
    if max_touch is not None and sr_touches is not None and int(sr_touches) > max_touch:
        return f"ef_sr_touches({int(sr_touches)}>{int(max_touch)})"
    return None
