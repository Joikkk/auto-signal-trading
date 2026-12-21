"""D3 Research Trial Logger — appends every M5/M6/U2/E2-E4 run to engine/data/research/trials.csv."""
from __future__ import annotations

import csv
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.config_loader import get_research_dir

DEFAULT_TRIALS_PATH = get_research_dir() / "trials.csv"

TRIAL_COLUMNS = [
    "timestamp_utc",
    "git_commit",
    "config_hash",
    "run_kind",
    "run_id",
    "market",
    "strategy",
    "pipeline",
    "period",
    "flags",
    "n_signals",
    "n_filled",
    "tp1_first_rate",
    "expectancy_r",
    "profit_factor",
    "max_drawdown_r",
    "avg_hold_bars",
    "timeout_pct",
    "notes",
]


def get_git_commit_short() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def compute_config_hash(params: dict[str, Any]) -> str:
    raw = json.dumps(params, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def log_trial_row(
    *,
    run_kind: str,
    run_id: str,
    market: str,
    strategy: str,
    pipeline: str,
    period: str,
    flags: list[str] | str,
    params: dict[str, Any],
    summary: dict[str, Any],
    notes: str = "",
    trials_path: Path | None = None,
) -> Path:
    path = trials_path or DEFAULT_TRIALS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not path.exists() or path.stat().st_size == 0

    flags_str = ";".join(flags) if isinstance(flags, list) else str(flags)
    row = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": get_git_commit_short(),
        "config_hash": compute_config_hash(params),
        "run_kind": run_kind,
        "run_id": run_id,
        "market": market,
        "strategy": strategy,
        "pipeline": pipeline,
        "period": period,
        "flags": flags_str,
        "n_signals": summary.get("n_signals", summary.get("total_signals", 0)),
        "n_filled": summary.get("n_filled", summary.get("filled_signals", summary.get("filled", 0))),
        "tp1_first_rate": summary.get("tp1_first_rate", 0.0),
        "expectancy_r": summary.get("expectancy_r", 0.0),
        "profit_factor": summary.get("profit_factor", 0.0),
        "max_drawdown_r": summary.get("max_drawdown_r", 0.0),
        "avg_hold_bars": summary.get("avg_hold_bars", 0.0),
        "timeout_pct": summary.get("timeout_pct", 0.0),
        "notes": notes,
    }
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=TRIAL_COLUMNS)
        if write_header:
            writer.writeheader()
        writer.writerow(row)
    return path
