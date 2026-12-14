"""M1 reliability regressions.

Covers the failure cases the M1 audit found: a stale writer must not publish or
invalidate a checkpoint, two checkpoint writers must never share a folder, a
stale worker must not fail a task, a rejected running transition must not keep
the session id, recovery must move the ownership epoch, and the watchdog must
write the lifecycle state and the legacy status together.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import (
    Agent,
    Project,
    Task,
    TaskCheckpoint,
    TaskExecution,
    TaskStateTransition,
    new_id,
    now_ms,
)
from app.opencode.fake import FakeOpenCode
from app.orchestrator import checkpoints, service
from app.orchestrator.checkpoints import CheckpointWriteRejected, save_checkpoint
from app.orchestrator.lifecycle import set_owner


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    """Isolate the database, the session factory and the checkpoint root."""
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'm1r.db'}", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False,
                           future=True)
    monkeypatch.setattr("app.db.SessionLocal", factory)
    monkeypatch.setattr(checkpoints, "checkpoint_root", lambda: tmp_path / "checkpoints")
    return factory


def _world(factory, tmp_path, *, instance_id="inst_a", epoch=1, state="running",
           evidence=None):
    ws = tmp_path / "ws"
    (ws / "backend").mkdir(parents=True)
    (ws / "backend" / "main.py").write_text("print('one')\n", encoding="utf-8")
    db = factory()
    project = Project(id=new_id("prj"), name="R", slug=new_id("r"),
                      status="development", workspace_path=str(ws))
    agent = Agent(id=new_id("agt"), agent_key="backend-developer", name="BD",
                  status="idle")
    db.add_all([project, agent])
    db.commit()
    task = Task(id=new_id("tsk"), project_id=project.id, task_key="DEV-R",
                title="reliability", type="development", phase="development",
                status="in_progress", assigned_agent_id=agent.id,
                attempt_count=1)
    db.add(task)
    db.commit()
    exe = TaskExecution(id=new_id("exe"), task_id=task.id, agent_id=agent.id,
                        status="running", state=state, instance_id=instance_id,
                        ownership_epoch=epoch, locked_at=now_ms(),
                        heartbeat_at=now_ms())
    db.add(exe)
    db.commit()
    return db, project, agent, task, exe, ws


def _save(db, project, agent, task, exe, ws, **kw):
    owner_instance = kw.pop("owner_instance", exe.instance_id)
    owner_epoch = kw.pop("owner_epoch", exe.ownership_epoch)
    row = save_checkpoint(
        db, execution=exe, task=task, project=project, agent=agent,
        owner_instance_id=owner_instance, owner_epoch=owner_epoch,
        workspace=str(ws), kind=kw.pop("kind", "pre_session"),
        grants=kw.pop("grants", ["backend/**"]), **kw,
    )
    db.refresh(exe)
    return row


# ---------------------------------------------------------------------------
# checkpoint ownership and concurrent writers
# ---------------------------------------------------------------------------

def test_foreign_instance_cannot_write_a_checkpoint(iso, tmp_path):
    db, project, agent, task, exe, ws = _world(iso, tmp_path)

    with pytest.raises(CheckpointWriteRejected):
        _save(db, project, agent, task, exe, ws, owner_instance="inst_other")

    db.refresh(exe)
    assert exe.checkpoint_id is None
    assert exe.checkpoint_state is None
    assert db.query(TaskCheckpoint).count() == 0
    assert not (checkpoints.checkpoint_root() / exe.id).exists()
    db.close()


def test_stale_epoch_cannot_replace_the_winning_checkpoint(iso, tmp_path):
    db, project, agent, task, exe, ws = _world(iso, tmp_path)
    first = _save(db, project, agent, task, exe, ws)
    assert exe.checkpoint_id == first.id

    # A new owner takes the execution over and the epoch moves.
    assert set_owner(db, exe.id, "inst_b", expected_epoch=None) is True

    # The old worker still believes it owns epoch 1.
    with pytest.raises(CheckpointWriteRejected):
        _save(db, project, agent, task, exe, ws,
              owner_instance="inst_a", owner_epoch=1)

    db.expire_all()
    row = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert row.instance_id == "inst_b"
    assert row.ownership_epoch == 2
    assert row.checkpoint_id == first.id
    assert row.checkpoint_state == "complete"
    assert db.query(TaskCheckpoint).count() == 1
    db.close()


def test_concurrent_writers_never_share_a_folder(iso, tmp_path):
    db, project, agent, task, exe, ws = _world(iso, tmp_path)
    # Another writer already took sequence 1 on disk.
    taken = checkpoints.checkpoint_root() / exe.id / "1"
    taken.mkdir(parents=True)
    marker = taken / "manifest.json"
    marker.write_text('{"owner": "winner"}', encoding="utf-8")

    row = _save(db, project, agent, task, exe, ws)

    assert row.seq == 2
    assert Path(row.manifest_path).parent.name == "2"
    assert json.loads(marker.read_text(encoding="utf-8")) == {"owner": "winner"}
    assert db.query(TaskCheckpoint).count() == 1
    db.close()


def test_an_old_checkpoint_never_resets_the_current_pointer(iso, tmp_path):
    db, project, agent, task, exe, ws = _world(iso, tmp_path)
    first = _save(db, project, agent, task, exe, ws, kind="pre_session")
    second = _save(db, project, agent, task, exe, ws, kind="post_task")
    assert second.seq == 2 and exe.checkpoint_id == second.id

    checkpoints.mark_invalid(db, first, "manifest_missing")

    db.refresh(exe)
    assert first.invalidated_at is not None
    assert exe.checkpoint_id == second.id
    assert exe.checkpoint_state == "complete"
    db.close()


# ---------------------------------------------------------------------------
# stale worker and session id
# ---------------------------------------------------------------------------

def test_stale_worker_cannot_fail_the_task(iso, tmp_path, monkeypatch):
    db, project, agent, task, exe, ws = _world(
        iso, tmp_path, instance_id="inst_old", epoch=2)
    # Another process owns the dispatcher now.
    monkeypatch.setattr(service, "_instance_id", "inst_new")
    before = task.status

    service._fail(db, task, agent, exe, "connection reset by peer", "ses_stale")

    db.refresh(task)
    assert task.status == before
    assert task.attempt_count == 1
    assert db.query(TaskStateTransition).filter_by(execution_id=exe.id).count() == 0
    db.close()


def test_a_terminal_execution_cannot_fail_the_task(iso, tmp_path):
    db, project, agent, task, exe, ws = _world(iso, tmp_path)
    exe.state = "cancelled"
    exe.status = "interrupted"
    db.commit()

    service._fail(db, task, agent, exe, "execution timed out", "ses_x")

    db.refresh(task)
    assert task.status == "in_progress"
    assert db.query(TaskStateTransition).filter_by(execution_id=exe.id).count() == 0
    db.close()


@pytest.mark.asyncio
async def test_rejected_running_transition_never_records_the_session(
        iso, tmp_path, monkeypatch):
    ws = tmp_path / "exec-ws"
    (ws / "backend").mkdir(parents=True)
    (ws / "backend" / "app.py").write_text("print('ok')", encoding="utf-8")
    db = iso()
    project = Project(id=new_id("prj"), name="T", slug="t", workspace_path=str(ws),
                      status="development")
    agent = Agent(id=new_id("agt"), agent_key="backend-developer", name="BD",
                  status="idle")
    db.add_all([project, agent])
    db.commit()
    task = Task(id=new_id("tsk"), project_id=project.id, task_key="DEV-T",
                title="t", type="development", phase="development",
                status="backlog", assigned_agent_id=agent.id,
                definition_of_done="x")
    db.add(task)
    db.commit()
    ids = (task.id, project.id, agent.id)
    db.close()

    real_transition = service.transition
    took_over: list[bool] = []

    def takeover(db_, execution, to_state, **kw):
        # A recovery cancels the attempt right before the running transition.
        if to_state == "running" and not took_over:
            took_over.append(True)
            (db_.query(TaskExecution).filter_by(id=execution.id)
             .update({"state": "cancelled"}, synchronize_session=False))
            db_.commit()
        return real_transition(db_, execution, to_state, **kw)

    fake = FakeOpenCode()
    old_oc = service._oc
    service._oc = fake
    monkeypatch.setattr(service, "transition", takeover)
    consumer = asyncio.create_task(service._event_consumer())
    try:
        await asyncio.wait_for(service._execute(*ids), timeout=20)
    finally:
        service._oc = old_oc
        consumer.cancel()

    assert took_over, "the takeover injection did not run"
    assert fake.prompts == [], "a rejected attempt must never be prompted"
    with iso() as db:
        exe = db.query(TaskExecution).filter_by(task_id=ids[0]).one()
        assert exe.state == "cancelled"
        assert exe.session_id is None
    db.close()


# ---------------------------------------------------------------------------
# recovery takeover and watchdog
# ---------------------------------------------------------------------------

def test_recover_on_boot_bumps_the_epoch(iso, tmp_path, monkeypatch):
    db, project, agent, task, exe, ws = _world(
        iso, tmp_path, instance_id="inst_dead", epoch=4)
    monkeypatch.setattr(service, "_instance_id", "inst_new")

    service.recover_on_boot(db)

    db.expire_all()
    row = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert row.state == "cancelled"
    assert row.instance_id == "inst_new"
    assert row.ownership_epoch == 5
    last = (db.query(TaskStateTransition)
            .filter_by(execution_id=exe.id)
            .order_by(TaskStateTransition.created_at.desc())
            .first())
    assert last.reason_code == "restart_orphan"
    assert last.detail["ownership_epoch_after"] == 5
    db.close()


def test_watchdog_writes_state_and_legacy_status_together(iso, tmp_path, monkeypatch):
    # The row must belong to this process; a standby never closes a foreign row.
    db, project, agent, task, exe, ws = _world(
        iso, tmp_path, instance_id=service._instance_id)
    exe.heartbeat_at = now_ms() - (21 * 60 * 1000)
    db.commit()
    task_id, exe_id = task.id, exe.id
    db.close()

    monkeypatch.setattr(service, "db_session", iso)
    monkeypatch.setattr(service, "_sessions", {})
    service._watchdog_stale_executions()

    with iso() as db:
        row = db.query(TaskExecution).filter_by(id=exe_id).one()
        assert row.state == "cancelled"
        assert row.status == "interrupted"
        assert row.finished_at is not None
        t = db.query(Task).filter_by(id=task_id).one()
        assert t.status == "backlog"
        history = (db.query(TaskStateTransition)
                   .filter_by(execution_id=exe_id)
                   .order_by(TaskStateTransition.created_at.desc())
                   .first())
        assert history.reason_code == "watchdog_stale"
    db.close()
