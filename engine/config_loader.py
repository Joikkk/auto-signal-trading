from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PARAMS_PATH = Path(__file__).resolve().parent / "config" / "strategy_params.yaml"


def load_env() -> None:
    load_dotenv(REPO_ROOT / ".env")


def load_strategy_params(path: Path = DEFAULT_PARAMS_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def get_research_dir() -> Path:
    """
    Research outputs (datasets, OHLCV cache, trials.csv, holdout locks).
    Docker sets ENGINE_DATA_DIR=/app/data, which is mounted to engine/data on the host, so files
    survive `docker compose up --build` and are visible on the laptop. Outside Docker: engine/data.
    """
    return Path(os.getenv("ENGINE_DATA_DIR", str(REPO_ROOT / "engine" / "data"))) / "research"


def get_data_dir() -> Path:
    raw = os.getenv("ENGINE_DATA_DIR", str(REPO_ROOT / "engine" / "data"))
    data_dir = Path(raw)
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir
