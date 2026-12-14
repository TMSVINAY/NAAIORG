"""Checkpoint persistence, integrity, retention and recovery decisions.

Each test uses its own SQLite file and its own checkpoint root, so nothing
leaks between tests or into the shared suite database.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.governance.policy import is_hard_denied
from app.models import (
    Agent,
    FileClaim,
    Project,
    Task,
    TaskCheckpoint,
    TaskExecution,
    TaskStateTransition,
    new_id,
)
from app.orchestrator import checkpoints, service
from app.orchestrator.checkpoints import (
    body_hash,
    choose_resume,
    load_manifest,
    manifest_hash,
    save_checkpoint,
    validate_checkpoint,
)


def _factory(tmp_path: Path, monkeypatch):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'ckp.db'}", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    monkeypatch.setattr(checkpoints, "checkpoint_root", lambda: tmp_path / "checkpoints")
    return factory


def _workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "backend").mkdir(parents=True)
    (ws / "backend" / "main.py").write_text("print('one')\n", encoding="utf-8")
    (ws / "README.md").write_text("# project\n", encoding="utf-8")
    return ws


def _setup(factory, ws: Path, *, session_id="ses_ckp"):
    db = factory()
    project = Project(id=new_id("prj"), name="CKP", slug=new_id("ckp"),
                      status="development", workspace_path=str(ws))
    agent = Agent(id=new_id("agt"), agent_key="backend-developer", name="BD", status="idle")
    db.add_all([project, agent])
    db.commit()
    task = Task(id=new_id("tsk"), project_id=project.id, task_key="DEV-CKP",
                title="ckp", type="development", phase="development",
                status="in_progress", assigned_agent_id=agent.id)
    db.add(task)
    db.commit()
    exe = TaskExecution(id=new_id("exe"), task_id=task.id, agent_id=agent.id,
                        status="running", state="running",
                        instance_id="inst_ckp", ownership_epoch=3,
                        session_id=session_id)
    db.add(exe)
    db.commit()
    return db, project, agent, task, exe


def _save(db, project, agent, task, exe, ws, **kw):
    row = save_checkpoint(
        db, execution=exe, task=task, project=project, agent=agent,
        owner_instance_id=exe.instance_id, owner_epoch=exe.ownership_epoch,
        workspace=str(ws), kind=kw.pop("kind", "pre_session"),
        grants=kw.pop("grants", ["backend/**", "reports/**"]), **kw,
    )
    db.refresh(exe)
    return row


# ---------------------------------------------------------------------------
# write
# ---------------------------------------------------------------------------

def test_save_writes_manifest_blobs_and_row(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)

    row = _save(db, project, agent, task, exe, ws)

    assert row is not None
    assert exe.checkpoint_state == "complete"
    assert exe.checkpoint_id == row.id
    assert row.seq == 1 and row.kind == "pre_session"
    assert row.file_count == 2
    assert row.workspace_path == str(ws.resolve())

    manifest_path = Path(row.manifest_path)
    assert manifest_path.exists() and manifest_path.name == "manifest.json"
    assert not (manifest_path.parent / "manifest.json.tmp").exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    # Identity fields from design §10.1.
    assert manifest["version"] == 1
    assert manifest["checkpoint_id"] == row.id
    assert manifest["execution"]["id"] == exe.id
    assert manifest["execution"]["ownership_epoch"] == 3
    assert manifest["execution"]["instance_id"] == "inst_ckp"
    assert manifest["task"]["task_key"] == "DEV-CKP"
    assert manifest["task"]["project_id"] == project.id
    assert manifest["agent"]["agent_key"] == "backend-developer"
    assert manifest["session"]["session_id"] == "ses_ckp"
    assert manifest["grants_in_force"] == ["backend/**", "reports/**"]
    assert manifest["workspace"]["root"] == str(ws.resolve())
    assert manifest["completed_at"]

    # Integrity hashes are real and self-consistent.
    assert manifest["integrity"]["body_sha256"] == body_hash(manifest)
    assert manifest["integrity"]["manifest_sha256"] == manifest_hash(manifest)
    assert row.manifest_sha256 == manifest["integrity"]["manifest_sha256"]

    # Every blob exists and hashes to the declared value.
    for entry in manifest["workspace"]["files"]:
        blob = manifest_path.parent / entry["blob"]
        assert blob.exists()
        assert len(blob.read_bytes()) == entry["size"]

    ok, reason = validate_checkpoint(db, row, project=project)
    assert (ok, reason) == (True, "ok")
    db.close()


def test_manifest_records_observed_claims_and_session(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)
    db.add(FileClaim(id=new_id("clm"), project_id=project.id, task_id=task.id,
                     agent_id=agent.id, session_id="ses_ckp",
                     path="backend/main.py"))
    db.commit()

    row = _save(db, project, agent, task, exe, ws)
    manifest, _ = load_manifest(row)
    claims = manifest["claims_observed"]
    assert [(c["path"], c["task_id"], c["session_id"]) for c in claims] == [
        ("backend/main.py", task.id, "ses_ckp")
    ]
    db.close()


def test_hard_deny_file_is_hashed_but_never_blobbed(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    (ws / ".env").write_text("SECRET=1\n", encoding="utf-8")
    assert is_hard_denied(".env")
    db, project, agent, task, exe = _setup(factory, ws)

    row = _save(db, project, agent, task, exe, ws)
    manifest, _ = load_manifest(row)
    entry = next(f for f in manifest["workspace"]["files"] if f["path"] == ".env")
    assert entry["sha256"]
    assert entry["blob"] is None
    assert list((Path(row.manifest_path).parent / "blobs").glob("*env*")) == []

    # A changed hard-deny path can never be restored.
    (ws / ".env").write_text("SECRET=2\n", encoding="utf-8")
    decision = choose_resume(db, exe, project)
    assert decision["decision"] == "restart_clean"
    db.close()


# ---------------------------------------------------------------------------
# partial and corrupt writes are rejected
# ---------------------------------------------------------------------------

def test_missing_manifest_is_invalid(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)
    row = _save(db, project, agent, task, exe, ws)

    Path(row.manifest_path).unlink()
    ok, reason = validate_checkpoint(db, row, project=project)
    assert ok is False and reason == "manifest_missing"

    decision = choose_resume(db, exe, project)
    assert decision["decision"] == "restart_clean"
    db.refresh(row)
    assert row.invalidated_at is not None
    assert row.invalid_reason == "manifest_missing"
    assert exe.checkpoint_state == "invalid"
    db.close()


def test_interrupted_write_is_not_a_checkpoint(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)
    row = _save(db, project, agent, task, exe, ws)

    (Path(row.manifest_path).parent / "manifest.json.tmp").write_text("{", encoding="utf-8")
    ok, reason = validate_checkpoint(db, row, project=project)
    assert (ok, reason) == (False, "incomplete_write")
    db.close()


def test_tampered_blob_is_rejected(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)
    row = _save(db, project, agent, task, exe, ws)

    manifest, _ = load_manifest(row)
    entry = next(f for f in manifest["workspace"]["files"] if f["path"] == "README.md")
    blob = Path(row.manifest_path).parent / entry["blob"]
    blob.write_bytes(b"tampered")

    ok, reason = validate_checkpoint(db, row, project=project)
    assert ok is False and reason.startswith("blob_hash_mismatch")
    assert choose_resume(db, exe, project)["decision"] == "restart_clean"
    db.close()


def test_tampered_manifest_hash_is_rejected(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)
    row = _save(db, project, agent, task, exe, ws)

    path = Path(row.manifest_path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["task"]["status"] = "completed"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    ok, reason = validate_checkpoint(db, row, project=project)
    assert ok is False and reason in ("manifest_hash_mismatch", "body_hash_mismatch")
    db.close()


def test_unknown_version_is_rejected(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)
    row = _save(db, project, agent, task, exe, ws)

    path = Path(row.manifest_path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["version"] = 99
    manifest["integrity"]["body_sha256"] = body_hash(manifest)
    manifest["integrity"]["manifest_sha256"] = manifest_hash(manifest)
    path.write_text(json.dumps(manifest), encoding="utf-8")

    ok, reason = validate_checkpoint(db, row, project=project)
    assert (ok, reason) == (False, "unknown_version")
    db.close()


def test_workspace_root_mismatch_is_rejected(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)
    row = _save(db, project, agent, task, exe, ws)

    other = Project(id=new_id("prj"), name="Other", slug=new_id("o"),
                    workspace_path=str(tmp_path / "elsewhere"))
    ok, reason = validate_checkpoint(db, row, project=other)
    assert (ok, reason) == (False, "workspace_root_mismatch")
    db.close()


# ---------------------------------------------------------------------------
# retention
# ---------------------------------------------------------------------------

def test_retention_keeps_the_newest_two_complete_checkpoints(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)

    paths = []
    for kind in ("pre_session", "post_task", "resume"):
        row = _save(db, project, agent, task, exe, ws, kind=kind)
        paths.append(Path(row.manifest_path).parent)

    rows = (db.query(TaskCheckpoint)
            .filter(TaskCheckpoint.task_id == task.id)
            .order_by(TaskCheckpoint.seq)
            .all())
    assert [r.seq for r in rows] == [2, 3]
    assert [r.kind for r in rows] == ["post_task", "resume"]
    assert not paths[0].exists(), "the oldest checkpoint folder is pruned"
    assert paths[1].exists() and paths[2].exists()
    # The newest valid checkpoint is never the one removed.
    assert validate_checkpoint(db, rows[-1], project=project)[0] is True
    db.close()


# ---------------------------------------------------------------------------
# resume decision gates
# ---------------------------------------------------------------------------

def test_choose_resume_requires_matching_workspace(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)
    _save(db, project, agent, task, exe, ws)

    assert choose_resume(db, exe, project)["decision"] == "resume_prompt"

    (ws / "backend" / "main.py").write_text("print('two')\n", encoding="utf-8")
    decision = choose_resume(db, exe, project)
    assert decision["decision"] == "restore_then_resume"
    assert decision["reason"] == "workspace_differs"
    db.close()


def test_choose_resume_without_checkpoint_is_clean_restart(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)

    decision = choose_resume(db, exe, project)
    assert decision == {"decision": "restart_clean", "reason": "no_valid_checkpoint",
                        "checkpoint_id": None}
    db.close()


def test_live_claim_by_another_task_forces_repair(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)
    _save(db, project, agent, task, exe, ws)

    other = Task(id=new_id("tsk"), project_id=project.id, task_key="DEV-OTHER",
                 title="other", type="development", status="in_progress")
    db.add(other)
    db.commit()
    db.add(FileClaim(id=new_id("clm"), project_id=project.id, task_id=other.id,
                     path="backend/main.py"))
    db.commit()

    decision = choose_resume(db, exe, project)
    assert decision["decision"] == "needs_repair"
    assert decision["reason"] == "claim_held:backend/main.py"

    # The checkpoint itself is still valid: claims are read live at resume time.
    row = checkpoints.latest_checkpoint(db, exe.id)
    assert validate_checkpoint(db, row, project=project)[0] is True
    db.close()


def test_a_checkpoint_alone_never_resumes_a_task(tmp_path, monkeypatch):
    """recover_on_boot reads the checkpoint, records the decision, never resumes."""
    factory = _factory(tmp_path, monkeypatch)
    ws = _workspace(tmp_path)
    db, project, agent, task, exe = _setup(factory, ws)
    row = _save(db, project, agent, task, exe, ws)

    # The old process died with the row still active.
    service.recover_on_boot(db)
    db.expire_all()
    exe_row = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert exe_row.state == "cancelled"
    assert exe_row.checkpoint_state == "complete"

    history = (db.query(TaskStateTransition)
               .filter_by(execution_id=exe.id)
               .order_by(TaskStateTransition.created_at.desc())
               .first())
    assert history.reason_code == "restart_orphan"
    assert history.detail["checkpoint_id"] == row.id
    assert history.detail["resume_decision"] == "resume_prompt"
    assert history.detail["resume_reason"] == "workspace_matches"
    # No new execution was created for the task.
    assert db.query(TaskExecution).filter_by(task_id=task.id).count() == 1
    db.close()
