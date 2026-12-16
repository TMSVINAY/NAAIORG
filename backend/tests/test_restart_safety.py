"""Restart-safe orchestration tests using isolated SQLite databases."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import (
    Agent,
    Project,
    Task,
    TaskExecution,
    TaskStateTransition,
    new_id,
    now_ms,
)
from app.orchestrator import checkpoints, service
from app.orchestrator.lifecycle import set_owner
from app.tasks.engine import claim_execution, complete_execution, fail_execution


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'restart.db'}", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    monkeypatch.setattr("app.db.SessionLocal", factory)
    monkeypatch.setattr(checkpoints, "checkpoint_root", lambda: tmp_path / "checkpoints")
    monkeypatch.setattr(service, "_instance_id", "inst_new")
    service._busy_agents.clear()
    service._agent_runs.clear()
    service._scheduled_tasks.clear()
    service._watchdog_released_tasks.clear()
    return factory


def _seed(factory, *, task_status="in_progress"):
    db = factory()
    project = Project(id=new_id("prj"), name="Restart", slug=new_id("restart"),
                      status="development")
    agent = Agent(id=new_id("agt"), agent_key="backend-developer", name="BD", status="working")
    db.add_all([project, agent])
    db.commit()
    task = Task(id=new_id("tsk"), project_id=project.id, task_key="DEV-R",
                title="restart task", type="development", phase="development",
                status=task_status, assigned_agent_id=agent.id, attempt_count=1)
    db.add(task)
    db.commit()
    ids = (project.id, agent.id, task.id)
    return db, project, agent, task, ids


def test_clean_restart_adopts_orphan_and_never_leaves_task_in_progress(iso):
    db, project, agent, task, ids = _seed(iso)
    exe = TaskExecution(
        id=new_id("exe"), task_id=task.id, agent_id=agent.id, status="running",
        state="running", instance_id="inst_dead", ownership_epoch=3,
        locked_at=now_ms(), heartbeat_at=now_ms(),
    )
    db.add(exe)
    db.commit()
    exe_id = exe.id
    db.close()

    service.recover_on_boot()

    with iso() as db:
        exe_row = db.query(TaskExecution).filter_by(id=exe_id).one()
        assert exe_row.state == "cancelled"
        assert exe_row.instance_id == "inst_new"
        assert exe_row.ownership_epoch == 4
        task_row = db.query(Task).filter_by(id=ids[2]).one()
        assert task_row.status == "backlog"
        last = (db.query(TaskStateTransition).filter_by(execution_id=exe_id)
                .order_by(TaskStateTransition.created_at.desc()).first())
        assert last.reason_code == "restart_orphan"
        assert last.detail["resume_decision"] == "restart_clean"
        assert last.detail["ownership_epoch_after"] == 4
        assert db.query(TaskExecution).filter_by(task_id=ids[2]).count() == 1
        transitions_before = db.query(TaskStateTransition).filter_by(execution_id=exe_id).count()

    # Repeated recovery is idempotent based on database state.
    service.recover_on_boot()
    with iso() as db:
        assert db.query(TaskStateTransition).filter_by(execution_id=exe_id).count() == transitions_before
        assert db.query(Task).filter_by(id=ids[2]).one().status == "backlog"


def test_duplicate_dispatch_rejected_and_old_worker_loses_after_takeover(iso):
    db, project, agent, task, ids = _seed(iso, task_status="backlog")
    exe = claim_execution(db, task, agent.id, None, instance_id="inst_old")
    with pytest.raises(RuntimeError):
        claim_execution(db, task, agent.id, None, instance_id="inst_other")

    # Expired lease takeover changes ownership epoch.
    assert set_owner(db, exe.id, "inst_new", expected_epoch=1) is True
    db.expire_all()
    stale = db.query(TaskExecution).filter_by(id=exe.id).one()
    old_epoch = 1
    # Old worker cannot fail or complete with its stale owner/epoch.
    assert fail_execution(db, stale, "stale fail", retry=False,
                          owner_instance_id="inst_old", owner_epoch=old_epoch) is False
    assert complete_execution(db, stale, "stale done",
                              owner_instance_id="inst_old", owner_epoch=old_epoch) is False
    fresh = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert fresh.state == "dispatching" and fresh.instance_id == "inst_new"
    assert fresh.ownership_epoch == 2
    db.close()


def test_duplicate_recovery_does_not_create_duplicate_frev_tasks(iso, monkeypatch):
    db, project, agent, task, ids = _seed(iso, task_status="failed")
    task.blocked_reason = "execution failed"
    review_agent = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CAIO", status="idle")
    db.add(review_agent)
    db.commit()
    project.status = "analysis"
    db.commit()
    db.close()

    monkeypatch.setattr(service, "db_session", iso)
    service._recover_tasks()
    service._recover_tasks()

    with iso() as db:
        reviews = db.query(Task).filter(
            Task.project_id == ids[0], Task.task_key.like("FREV-%")
        ).all()
        assert len(reviews) == 1
        assert reviews[0].status == "backlog"
