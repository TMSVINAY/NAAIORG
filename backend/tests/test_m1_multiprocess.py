"""Real multi-process tests for Phase 3 M1.

These spawn separate operating-system processes with their own SQLAlchemy
engine, all against one SQLite file. They are not simulations: `subprocess`
starts a second Python interpreter, so the duplicate-claim guard is exercised
across process boundaries.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import time
from pathlib import Path

WORKER = Path(__file__).resolve().parent / "mp_claim_worker.py"


def _run(*args: str, timeout: int = 90) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(WORKER), *args],
        capture_output=True, text=True, timeout=timeout,
    )


def _prepare(db_path: Path) -> None:
    result = _run("prepare", str(db_path))
    assert result.returncode == 0, result.stderr
    assert "PREPARED" in result.stdout


def _spawn(*args: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, str(WORKER), *args],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


def test_two_processes_claim_one_task(tmp_path):
    db_path = tmp_path / "mp.db"
    _prepare(db_path)

    start_at = time.time() + 3.0
    first = _spawn("claim", str(db_path), str(start_at))
    second = _spawn("claim", str(db_path), str(start_at))
    out1, err1 = first.communicate(timeout=90)
    out2, err2 = second.communicate(timeout=90)
    assert first.returncode == 0, err1
    assert second.returncode == 0, err2

    results = sorted([out1.strip(), out2.strip()])
    won = [r for r in results if r.startswith("WON:")]
    lost = [r for r in results if r.startswith("LOST:")]
    assert len(won) == 1, f"expected exactly one winner, got {results}"
    assert len(lost) == 1, f"expected exactly one loser, got {results}"

    con = sqlite3.connect(db_path)
    try:
        rows = con.execute(
            "select id, state, status from task_executions where task_id = 'tsk_mp'"
        ).fetchall()
        assert len(rows) == 1, rows
        assert rows[0][1] == "dispatching"
        assert rows[0][2] == "running"
        history = con.execute(
            "select from_state, to_state from task_state_transitions "
            "where task_id = 'tsk_mp' order by created_at"
        ).fetchall()
        assert history == [(None, "pending"), ("pending", "dispatching")], history
    finally:
        con.close()


def test_two_processes_lease_one_dispatcher(tmp_path):
    db_path = tmp_path / "lease.db"
    _prepare(db_path)

    start_at = time.time() + 3.0
    first = _spawn("lease", str(db_path), str(start_at))
    second = _spawn("lease", str(db_path), str(start_at))
    out1, err1 = first.communicate(timeout=90)
    out2, err2 = second.communicate(timeout=90)
    assert first.returncode == 0, err1
    assert second.returncode == 0, err2

    results = sorted([out1.strip(), out2.strip()])
    assert results == ["LOST", "WON"], results

    con = sqlite3.connect(db_path)
    try:
        rows = con.execute(
            "select id, status from orchestrator_leases"
        ).fetchall()
        assert rows == [("dispatcher", "active")], rows
    finally:
        con.close()
