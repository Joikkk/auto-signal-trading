"""
Isolated IDX Sidecar Engine (`fzn0x/idx`) for Auto-Signal Trading.

Strictly scoped to Indonesian equities (BEI / IDX). Zero coupling with Crypto
screening, OB Radar, or `/performance` modules.
"""
from engine.idx_sidecar.adapter import IdxSidecarAdapter, IdxUpstreamError
from engine.idx_sidecar.metrics import SidecarMetricsRegistry
from engine.idx_sidecar.store import IdxSnapshotStore, get_idx_session_status, get_ttl_for_endpoint
from engine.idx_sidecar.validation import IdxValidationError, validate_idx_ticker

__all__ = [
    "IdxSidecarAdapter",
    "IdxSnapshotStore",
    "IdxUpstreamError",
    "IdxValidationError",
    "SidecarMetricsRegistry",
    "get_idx_session_status",
    "get_ttl_for_endpoint",
    "validate_idx_ticker",
]
