"""Run the Phase 3 M1 migration check in its own process."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

WORKER = Path(__file__).resolve().parent / "m1_migration_worker.py"


def test_migration_with_history_upgrade_downgrade_upgrade(tmp_path):
    db_path = tmp_path / "history.db"
    result = subprocess.run(
        [sys.executable, str(WORKER), str(db_path)],
        capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, (result.stdout or "") + (result.stderr or "")
    assert "MIGRATION_OK" in result.stdout
