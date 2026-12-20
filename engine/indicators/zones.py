"""Deterministic S&R + OB + Fibonacci Confluence Zone builder (PLAN_V1.1 §6.2 S6–S7)."""
from __future__ import annotations

from dataclasses import dataclass

from engine.indicators.fibonacci import FibRetracement
from engine.indicators.order_blocks import OrderBlock
from engine.indicators.sr_detector import SRZone


@dataclass(frozen=True)
class ConfluenceZone:
    direction: str  # "LONG" | "SHORT"
    low: float
    high: float
    confluence_count: int
    components: tuple[str, ...]  # subset of ("ob", "fib", "sr")
    has_fresh_ob: bool
    ob_low: float | None
    ob_high: float | None
    sr_touches: int
    width_atr: float
    fib_invalidation: float | None

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2.0

    def to_overlay_dict(self) -> dict[str, float | int | list[str]]:
        return {
            "low": round(self.low, 8),
            "high": round(self.high, 8),
            "confluence_count": self.confluence_count,
            "components": list(self.components),
        }


@dataclass(frozen=True)
class _ZoneComp:
    kind: str  # "ob" | "fib" | "sr"
    low: float
    high: float
    sr_touches: int = 0
    is_fresh_ob: bool = False


def _overlaps(a: _ZoneComp, b: _ZoneComp, tol: float) -> bool:
    return max(a.low, b.low) <= min(a.high, b.high) + tol + 1e-12


def build_confluence_zones(
    *,
    direction: str,
    atr_setup: float,
    impulse_extreme: float,
    order_block: OrderBlock | None,
    fib: FibRetracement | None,
    setup_sr_zones: list[SRZone],
    overlap_tol_atr: float = 0.1,
    min_confluence: int = 2,
    max_width_atr: float = 1.0,
) -> list[ConfluenceZone]:
    """
    S7: Combines fresh OB (S4), Fib golden zone (S5), and Setup TF S&R (S6) into all
    valid deterministic confluence zones meeting `min_confluence` and `max_width_atr`.
    """
    if atr_setup <= 0:
        return []
    if fib is not None and fib.invalidated:
        return []

    tol = overlap_tol_atr * atr_setup
    ob_comps: list[_ZoneComp] = []
    fib_comps: list[_ZoneComp] = []
    sr_comps: list[_ZoneComp] = []

    if order_block is not None and order_block.direction == direction and not order_block.is_mitigated:
        ob_comps.append(
            _ZoneComp("ob", order_block.low, order_block.high, is_fresh_ob=order_block.is_fresh)
        )
    if fib is not None and fib.direction == direction:
        fib_comps.append(_ZoneComp("fib", fib.golden_low, fib.golden_high))

    target_sr_kind = "SUPPORT" if direction == "LONG" else "RESISTANCE"
    for z in setup_sr_zones:
        if z.kind != target_sr_kind:
            continue
        if direction == "LONG" and z.low >= impulse_extreme:
            continue
        if direction == "SHORT" and z.high <= impulse_extreme:
            continue
        sr_comps.append(_ZoneComp("sr", z.low, z.high, sr_touches=z.touches))

    # Build candidate groups with at most one component per type ("ob", "fib", "sr")
    candidates: list[list[_ZoneComp]] = []
    for o in ob_comps:
        candidates.append([o])
    for f in fib_comps:
        candidates.append([f])
    for s in sr_comps:
        candidates.append([s])

    # Pairs
    for o in ob_comps:
        for f in fib_comps:
            if _overlaps(o, f, tol):
                candidates.append([o, f])
        for s in sr_comps:
            if _overlaps(o, s, tol):
                candidates.append([o, s])
    for f in fib_comps:
        for s in sr_comps:
            if _overlaps(f, s, tol):
                candidates.append([f, s])

    # Triples (mutually overlapping)
    for o in ob_comps:
        for f in fib_comps:
            if not _overlaps(o, f, tol):
                continue
            for s in sr_comps:
                if _overlaps(o, s, tol) and _overlaps(f, s, tol):
                    candidates.append([o, f, s])

    if not candidates:
        return []

    def _compute_bounds(grp: list[_ZoneComp]) -> tuple[float, float]:
        if len(grp) == 1:
            return grp[0].low, grp[0].high
        z_low = max(c.low for c in grp)
        z_high = min(c.high for c in grp)
        if z_low > z_high:
            # Disjoint only within tolerance: widen intersection symmetrically to bridge the gap
            mid = (z_low + z_high) / 2.0
            half = max((z_low - z_high) / 2.0, tol * 0.5)
            z_low = max(min(c.low for c in grp), mid - half)
            z_high = min(max(c.high for c in grp), mid + half)
        return z_low, z_high

    valid_zones: list[ConfluenceZone] = []
    for grp in candidates:
        count = len(grp)
        if count < min_confluence:
            continue
        z_low, z_high = _compute_bounds(grp)
        width_atr = (z_high - z_low) / atr_setup
        if width_atr > max_width_atr + 1e-9:
            continue
        kinds = tuple(sorted(c.kind for c in grp))
        ob_item = next((c for c in grp if c.kind == "ob"), None)
        sr_item = next((c for c in grp if c.kind == "sr"), None)
        valid_zones.append(
            ConfluenceZone(
                direction=direction,
                low=z_low,
                high=z_high,
                confluence_count=count,
                components=kinds,
                has_fresh_ob=bool(ob_item and ob_item.is_fresh_ob),
                ob_low=ob_item.low if ob_item else None,
                ob_high=ob_item.high if ob_item else None,
                sr_touches=sr_item.sr_touches if sr_item else 0,
                width_atr=round(width_atr, 4),
                fib_invalidation=fib.invalidation_level if fib else None,
            )
        )

    if not valid_zones:
        return []

    # Prefer highest confluence_count, then fresh OB, then highest S&R touches, then tighter zone
    valid_zones.sort(
        key=lambda z: (z.confluence_count, int(z.has_fresh_ob), z.sr_touches, -z.width_atr),
        reverse=True,
    )
    return valid_zones


def build_confluence_zone(**kwargs) -> ConfluenceZone | None:
    """Returns the single highest-ranked valid confluence zone, or None."""
    zones = build_confluence_zones(**kwargs)
    return zones[0] if zones else None
