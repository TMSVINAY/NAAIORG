"""Run Alembic upgrade/downgrade/upgrade checks on a disposable SQLite file."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def run_alembic(db_path: Path, *args: str) -> None:
    env = os.environ.copy()
    env["ORCH_DB_PATH"] = str(db_path)
    env["ORCH_DISPATCH_ENABLED"] = "0"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND), env=env, capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise SystemExit(f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="orch-migration-check-") as tmp:
        db_path = Path(tmp) / "migration.db"
        run_alembic(db_path, "upgrade", "head")
        con = sqlite3.connect(db_path)
        try:
            revision = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            tables = {row[0] for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            assert revision == "i3c4d5e6f7g8", revision
            assert {"projects", "tasks", "audit_log", "completion_evidence"} <= tables, sorted(tables)
        finally:
            con.close()
        run_alembic(db_path, "downgrade", "base")
        con = sqlite3.connect(db_path)
        try:
            tables = {row[0] for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )}
            assert tables <= {"alembic_version"}, sorted(tables)
        finally:
            con.close()
        run_alembic(db_path, "upgrade", "head")
        con = sqlite3.connect(db_path)
        try:
            assert con.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "i3c4d5e6f7g8"
        finally:
            con.close()
    print("MIGRATION_CHECK_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
