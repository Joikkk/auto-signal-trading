from __future__ import annotations

import logging
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from engine.config_loader import get_data_dir
from engine.storage.supabase_repo import SupabaseRepo

logger = logging.getLogger(__name__)


def run_weekly_pg_dump(max_keep: int = 8) -> Path | None:
    """
    Runs optional weekly `pg_dump` to local disk if `SUPABASE_DB_URL` and `pg_dump` are available.
    Keeps the latest `max_keep` backups per PRD v1.1 Section 3.2.
    """
    db_url = os.getenv("SUPABASE_DB_URL", "").strip()
    if not db_url or not shutil.which("pg_dump"):
        return None

    backup_dir = get_data_dir() / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_file = backup_dir / f"supabase_backup_{stamp}.dump"

    subprocess.run(
        ["pg_dump", "--format=custom", f"--file={out_file}", db_url],
        check=True,
        timeout=300,
    )
    dumps = sorted(backup_dir.glob("supabase_backup_*.dump"), reverse=True)
    for old in dumps[max_keep:]:
        old.unlink(missing_ok=True)
    logger.info("Weekly pg_dump saved to %s (keeping %d latest)", out_file, min(len(dumps), max_keep))
    return out_file


def run_daily_maintenance(repo: SupabaseRepo) -> dict[str, int]:
    stats = repo.summarize_and_prune_old_data()
    logger.info("Daily maintenance completed: %s", stats)
    return stats
