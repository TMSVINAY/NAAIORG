"""Real multi-process tests for Phase 3 M1.

These spawn separate operating-system processes with their own SQLAlchemy
engine, all against one SQLite file. They are not simulations: `subprocess`
starts a second Python interpreter, so the duplicate-claim guard is exercised
across process boundaries.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

WORKER = Path(__file__).resolve().parent / "mp_claim_worker.py"
RESTART_WORKER = Path(__file__).resolve().parent / "m1_restart_worker.py"
CHECKPOINT_WORKER = Path(__file__).resolve().parent / "mp_checkpoint_worker.py"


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


def _run_checkpoint(*args: str, timeout: int = 90) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CHECKPOINT_WORKER), *args],
        capture_output=True, text=True, timeout=timeout,
    )


def _prepare_checkpoint(db_path: Path, checkpoint_dir: Path) -> None:
    result = _run_checkpoint("prepare", str(db_path), str(checkpoint_dir))
    assert result.returncode == 0, result.stderr
    assert "PREPARED" in result.stdout


def _spawn_checkpoint(*args: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, str(CHECKPOINT_WORKER), *args],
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


def test_restart_recovery_in_a_new_process_reads_the_checkpoint(tmp_path):
    """A second process recovers the state the first process left behind."""
    db_path = tmp_path / "restart.db"
    checkpoint_dir = tmp_path / "checkpoints"

    prepared = subprocess.run(
        [sys.executable, str(RESTART_WORKER), "prepare", str(db_path),
         str(checkpoint_dir)],
        capture_output=True, text=True, timeout=120,
    )
    assert prepared.returncode == 0, prepared.stderr
    checkpoint_id = prepared.stdout.split("CKP=")[1].split()[0].strip()

    recovered = subprocess.run(
        [sys.executable, str(RESTART_WORKER), "recover", str(db_path),
         str(checkpoint_dir)],
        capture_output=True, text=True, timeout=120,
    )
    assert recovered.returncode == 0, recovered.stderr
    fields = dict(line.split("=", 1) for line in recovered.stdout.splitlines()
                  if "=" in line)
    assert fields["STATE"] == "cancelled"
    assert fields["CHECKPOINT_STATE"] == "complete"
    assert fields["REASON"] == "restart_orphan"
    assert fields["DECISION"] == "resume_prompt"
    assert fields["CHECKPOINT_ID"] == checkpoint_id

    # Nothing resumed on its own: no new execution row was created.
    con = sqlite3.connect(db_path)
    try:
        assert con.execute(
            "select count(*) from task_executions where task_id = 'tsk_restart'"
        ).fetchone()[0] == 1
        assert con.execute(
            "select count(*) from task_checkpoints where execution_id = 'exe_restart'"
        ).fetchone()[0] == 1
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


def test_two_processes_write_checkpoints_same_execution(tmp_path):
    """Two real processes write checkpoints for one execution at once.

    The unique-folder allocation must give them distinct sequence numbers and
    distinct folders; neither manifest may be overwritten and both rows must
    land in the database.
    """
    db_path = tmp_path / "cp.db"
    checkpoint_dir = tmp_path / "checkpoints"
    _prepare_checkpoint(db_path, checkpoint_dir)

    start_at = time.time() + 3.0
    first = _spawn_checkpoint("write", str(db_path), str(checkpoint_dir), str(start_at))
    second = _spawn_checkpoint("write", str(db_path), str(checkpoint_dir), str(start_at))
    out1, err1 = first.communicate(timeout=120)
    out2, err2 = second.communicate(timeout=120)
    assert first.returncode == 0, err1
    assert second.returncode == 0, err2

    lines = [out1.strip(), out2.strip()]
    assert all(line.startswith("WROTE:") for line in lines), lines

    parsed = []
    for line in lines:
        fields = {}
        for part in line[len("WROTE:"):].split(":"):
            key, value = part.split("=", 1)
            fields[key] = value
        parsed.append(fields)

    seqs = sorted(int(p["seq"]) for p in parsed)
    assert seqs == [1, 2], seqs
    folders = {p["folder"] for p in parsed}
    assert folders == {"1", "2"}, folders
    ids = {p["id"] for p in parsed}
    assert len(ids) == 2, ids

    # Both manifest files must exist and be valid JSON with distinct ids.
    for p in parsed:
        manifest = checkpoint_dir / "exe_cp" / p["folder"] / "manifest.json"
        assert manifest.is_file(), manifest
        data = json.loads(manifest.read_text(encoding="utf-8"))
        assert data["checkpoint_id"] == p["id"]

    con = sqlite3.connect(db_path)
    try:
        rows = con.execute(
            "select seq, manifest_path from task_checkpoints "
            "where execution_id = 'exe_cp' order by seq"
        ).fetchall()
        assert len(rows) == 2, rows
        assert [r[0] for r in rows] == [1, 2]
        for seq, path in rows:
            assert Path(path).is_file()
    finally:
        con.close()
