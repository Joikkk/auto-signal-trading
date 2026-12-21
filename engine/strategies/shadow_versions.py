"""
Shadow versions: re-run older v1.1 rule sets inside the live engine on the same data.

`shadow_versions.versions` in strategy_params.yaml maps a version label to parameter overrides and
the SC2 board-gate placement. Signals produced this way carry their own strategy_version, are marked
`rule_breakdown.shadow = true`, send no notifications and are hidden from the board; their forward
test uses the version's own rules (timeouts, Watch Zone MISSED rule).
"""
from __future__ import annotations

import copy
from typing import Any

_CACHE: dict[tuple[int, str], dict[str, Any]] = {}


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    for k, v in (over or {}).items():
        if v is None:
            base.pop(k, None)
        elif isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = copy.deepcopy(v)
    return base


def shadow_version_labels(params: dict[str, Any]) -> list[str]:
    sv = params.get("shadow_versions") or {}
    if not sv.get("enabled"):
        return []
    main = str(params.get("strategy_version"))
    return [str(v) for v in (sv.get("versions") or {}) if str(v) != main]


def is_shadow_version(params: dict[str, Any], version: str | None) -> bool:
    return str(version or "") in shadow_version_labels(params)


def board_gate_of(params: dict[str, Any], version: str) -> str:
    cfg = ((params.get("shadow_versions") or {}).get("versions") or {}).get(version) or {}
    return str(cfg.get("board_gate", "after_context"))


def variant_params(params: dict[str, Any], version: str) -> dict[str, Any]:
    """Full parameter set for `version` (main params + overrides). Cached per params object."""
    key = (id(params), version)
    if key in _CACHE:
        return _CACHE[key]
    cfg = ((params.get("shadow_versions") or {}).get("versions") or {}).get(version)
    if cfg is None:
        return params
    p = _merge(copy.deepcopy({k: v for k, v in params.items() if k != "shadow_versions"}), cfg.get("overrides") or {})
    p["strategy_version"] = version
    p["shadow_versions"] = params.get("shadow_versions")
    _CACHE[key] = p
    return p


def params_for_version(params: dict[str, Any], version: str | None) -> dict[str, Any]:
    """Params to evaluate a stored signal with (its own shadow rules, else the main params)."""
    if version and is_shadow_version(params, version):
        return variant_params(params, str(version))
    return params


def is_shadow_signal(signal: dict[str, Any] | None) -> bool:
    rb = (signal or {}).get("rule_breakdown") or {}
    return bool(isinstance(rb, dict) and rb.get("shadow"))
