"""Migration check for Phase 3 M1, run in its own process.

Alembic resolves the database from ``ORCH_DB_PATH`` at import time, so this
check runs in a subprocess with its own environment.

It builds a database with history at the Phase 2 head, inserts legacy rows,
upgrades to the M1 head, checks the backfill and the new objects, downgrades
back, and upgrades again. Exit code 0 means every check passed.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

PHASE2 = "b3d7e1a9c5f2"


def _upgrade(to: str) -> None:
    from alembic import command
    from app.db import _alembic_config

    command.upgrade(_alembic_config(), to)


def _downgrade(to: str) -> None:
    from alembic import command
    from app.db import _alembic_config

    command.downgrade(_alembic_config(), to)


def _seed_legacy(db_path: str) -> None:
    """Rows exactly as a Phase 2 database would hold them."""
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "insert into projects (id, name, slug, description, priority, status, progress_pct,"
            " created_at, updated_at) values ('prj_old','Old','old','', 'medium','development',40, 1, 1)"
        )
        con.execute(
            "insert into agents (id, agent_key, name, designation, role_description,"
            " responsibilities, prohibited, assigned_tools, permission_rules, level, model_tier,"
            " steps_limit, write_scope, status, completed_task_count, deliverables, last_action,"
            " next_action, created_at, updated_at)"
            " values ('agt_old','backend-developer','BD','','', '[]','[]','[]','[]', 3,"
            " 'worker', 30, '[]','idle', 2, '[]','','', 1, 1)"
        )
        con.execute(
            "insert into tasks (id, project_id, task_key, title, description, type, status,"
            " priority, definition_of_done, depends_on, attempt_count, max_attempts,"
            " created_at, updated_at)"
            " values ('tsk_old','prj_old','DEV-1','old task','','development','in_progress',"
            " 'medium','', '[]', 2, 3, 1, 1)"
        )
        rows = [
            ("exe_run", "running", 1000, None),
            ("exe_ok", "succeeded", 2000, 1500),
            ("exe_bad", "interrupted", None, 1200),
        ]
        for exe_id, status, finished, locked in rows:
            con.execute(
                "insert into task_executions (id, task_id, agent_id, status, attempt,"
                " locked_at, created_at, updated_at, finished_at, error, result_summary)"
                " values (?, 'tsk_old', 'agt_old', ?, 1, ?, 1000, 1000, ?, null, 'kept')",
                (exe_id, status, locked or 900, finished),
            )
        con.commit()
    finally:
        con.close()


def _counts(db_path: str) -> dict:
    con = sqlite3.connect(db_path)
    try:
        return {
            "projects": con.execute("select count(*) from projects").fetchone()[0],
            "agents": con.execute("select count(*) from agents").fetchone()[0],
            "tasks": con.execute("select count(*) from tasks").fetchone()[0],
            "executions": con.execute("select count(*) from task_executions").fetchone()[0],
        }
    finally:
        con.close()


def main() -> int:
    db_path = sys.argv[1]
    # Must be set before `app.db` / `app.config` are imported: the settings
    # object and the Alembic URL are created at import time.
    os.environ["ORCH_DB_PATH"] = db_path
    os.environ["ORCH_SECRET_KEY_PATH"] = str(Path(db_path).with_suffix(".key"))
    os.environ["ORCH_DISPATCH_ENABLED"] = "0"

    _upgrade(PHASE2)
    _seed_legacy(db_path)
    before = _counts(db_path)

    _upgrade("head")

    from app.config import get_settings

    resolved = get_settings().db_path.resolve()
    assert resolved == Path(db_path).resolve(), (resolved, db_path)

    con = sqlite3.connect(db_path)
    try:
        revision = con.execute("select version_num from alembic_version").fetchone()[0]
        assert revision == "h2b3c4d5e6f7", revision
        states = dict(con.execute("select id, state from task_executions").fetchall())
        assert states == {
            "exe_run": "running",
            "exe_ok": "completed",
            "exe_bad": "failed",
        }, states
        epochs = {r[0] for r in con.execute(
            "select coalesce(ownership_epoch, -1) from task_executions").fetchall()}
        assert epochs == {0}, epochs
        assert con.execute("select count(*) from task_state_transitions").fetchone()[0] == 0
        assert con.execute("select count(*) from orchestrator_leases").fetchone()[0] == 0
        indexes = {r[0] for r in con.execute(
            "select name from sqlite_master where type='index'").fetchall()}
        assert {"uq_active_exec", "uq_running_exec", "ix_tst_task",
                "ix_checkpoint_task"} <= indexes, sorted(indexes)
        tables = {r[0] for r in con.execute(
            "select name from sqlite_master where type='table'").fetchall()}
        assert "task_checkpoints" in tables, sorted(tables)
        assert "completion_evidence" in tables, sorted(tables)
        execution_columns = {r[1] for r in con.execute(
            "pragma table_info(task_executions)").fetchall()}
        assert {"checkpoint_id", "checkpoint_state"} <= execution_columns, \
            sorted(execution_columns)
        # Historical text is untouched.
        assert con.execute(
            "select status from task_executions where id = 'exe_bad'").fetchone()[0] == "interrupted"
        assert con.execute(
            "select result_summary from task_executions where id = 'exe_ok'").fetchone()[0] == "kept"
    finally:
        con.close()
    assert _counts(db_path) == before, (_counts(db_path), before)

    _downgrade(PHASE2)
    con = sqlite3.connect(db_path)
    try:
        tables = {r[0] for r in con.execute(
            "select name from sqlite_master where type='table'").fetchall()}
        assert "task_state_transitions" not in tables
        assert "orchestrator_leases" not in tables
        assert "task_checkpoints" not in tables
        assert "completion_evidence" not in tables
        cols = {r[1] for r in con.execute("pragma table_info(task_executions)").fetchall()}
        assert "state" not in cols and "ownership_epoch" not in cols, sorted(cols)
        assert "checkpoint_id" not in cols and "checkpoint_state" not in cols, sorted(cols)
        assert con.execute("select count(*) from task_executions").fetchone()[0] == 3
        assert con.execute(
            "select status from task_executions where id = 'exe_ok'").fetchone()[0] == "succeeded"
    finally:
        con.close()

    _upgrade("head")
    assert _counts(db_path) == before
    con = sqlite3.connect(db_path)
    try:
        assert con.execute(
            "select state from task_executions where id = 'exe_ok'").fetchone()[0] == "completed"
    finally:
        con.close()

    print("MIGRATION_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
