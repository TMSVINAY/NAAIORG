from __future__ import annotations

import time as _time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401
from app.db import Base
from app.models import Agent, Project, Task, new_id, now_ms
from app.orchestrator import service
from app.orchestrator.stages import stage_tasks


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite+pysqlite:///{tmp_path / 'iso.db'}", future=True)
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False, future=True)
    monkeypatch.setattr("app.db.SessionLocal", factory)
    return factory


def test_stalled_project_handed_to_top_agent(iso):
    with iso() as db:
        p = Project(id=new_id("prj"), name="Stalled", slug="stalled", status="analysis")
        db.add(p)
        a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
        db.add(a)
        t = Task(id=new_id("tsk"), project_id=p.id, task_key="ANL-1", title="stuck",
                 type="requirement", phase="analysis", status="blocked",
                 blocked_reason="[auto-restart:2]", attempt_count=2)
        db.add(t)
        db.commit()
        pid = p.id
        p.stall_first_seen_at = now_ms() - 10 * 60 * 1000
        db.commit()

    service._recover_stalled_projects()
    with iso() as db:
        tasks = stage_tasks(db, pid, "analysis")
        keys = {t.task_key for t in tasks}
        assert "TOP-REC-ANALYSIS-1" in keys
        rec = [t for t in tasks if t.task_key == "TOP-REC-ANALYSIS-1"][0]
        assert rec.assigned_agent_id is not None
        stuck = [t for t in tasks if t.task_key == "ANL-1"][0]
        assert stuck.status == "backlog"
        assert "[top-agent-recovery]" in (stuck.blocked_reason or "")
        proj = db.query(Project).filter_by(id=pid).first()
        assert proj.stall_first_seen_at is not None


def test_stall_state_persists_across_calls(iso):
    with iso() as db:
        p = Project(id=new_id("prj"), name="Stalled2", slug="stalled2", status="analysis")
        db.add(p)
        a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
        db.add(a)
        t = Task(id=new_id("tsk"), project_id=p.id, task_key="ANL-1", title="stuck",
                 type="requirement", phase="analysis", status="blocked",
                 blocked_reason="[auto-restart:2]", attempt_count=2)
        db.add(t)
        db.commit()
        pid = p.id
        assert p.stall_first_seen_at is None

    service._recover_stalled_projects()
    with iso() as db:
        proj = db.query(Project).filter_by(id=pid).first()
        assert proj.stall_first_seen_at is not None
        tasks = stage_tasks(db, pid, "analysis")
        assert "TOP-REC-ANALYSIS-1" not in {t.task_key for t in tasks}


def test_failed_task_not_reset_by_top_recovery(iso):
    with iso() as db:
        p = Project(id=new_id("prj"), name="Stalled3", slug="stalled3", status="analysis")
        db.add(p)
        a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
        db.add(a)
        t = Task(id=new_id("tsk"), project_id=p.id, task_key="ANL-1", title="failed-stuck",
                 type="requirement", phase="analysis", status="failed",
                 blocked_reason="[auto-reassign:1]", attempt_count=2)
        db.add(t)
        db.commit()
        pid = p.id
        p.stall_first_seen_at = now_ms() - 10 * 60 * 1000
        db.commit()

    service._recover_stalled_projects()
    with iso() as db:
        tasks = stage_tasks(db, pid, "analysis")
        assert "TOP-REC-ANALYSIS-1" in {t.task_key for t in tasks}
        stuck = [t for t in tasks if t.task_key == "ANL-1"][0]
        # Failed task must keep its status (not reset to backlog).
        assert stuck.status == "failed"


def test_per_project_capacity_gate_skips_saturated_project(iso, monkeypatch):
    # Simulate a fully saturated system for this project's agents.
    service._agent_runs.clear()
    service._busy_agents.clear()
    # Force global capacity to 0 by claiming a fake run.
    service._agent_runs["fake-agent"] = 999
    monkeypatch.setattr("app.orchestrator.service.get_settings", lambda: type("S", (), {"max_concurrent_executions": 1})())
    try:
        with iso() as db:
            p = Project(id=new_id("prj"), name="Sat", slug="sat", status="analysis")
            db.add(p)
            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)
            t = Task(id=new_id("tsk"), project_id=p.id, task_key="ANL-1", title="stuck",
                     type="requirement", phase="analysis", status="blocked",
                     blocked_reason="[auto-restart:2]", attempt_count=2)
            db.add(t)
            db.commit()
            pid = p.id
            p.stall_first_seen_at = now_ms() - 10 * 60 * 1000
            db.commit()

        service._recover_stalled_projects()
        with iso() as db:
            proj = db.query(Project).filter_by(id=pid).first()
            # Saturated -> clock reset, no recovery triggered.
            assert proj.stall_first_seen_at is None
            tasks = stage_tasks(db, pid, "analysis")
            assert "TOP-REC-ANALYSIS-1" not in {t.task_key for t in tasks}
    finally:
        service._agent_runs.clear()


def test_top_recovery_in_flight_guards_recover_tasks(iso):
    with iso() as db:
        p = Project(id=new_id("prj"), name="Guarded", slug="guarded", status="analysis")
        db.add(p)
        a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
        db.add(a)
        t = Task(id=new_id("tsk"), project_id=p.id, task_key="ANL-1", title="stuck",
                 type="requirement", phase="analysis", status="failed",
                 blocked_reason="[auto-reassign:0]", attempt_count=0)
        db.add(t)
        rec = Task(id=new_id("tsk"), project_id=p.id, task_key="TOP-REC-ANALYSIS-1",
                   title="recovery", type="management", phase="analysis", status="backlog")
        db.add(rec)
        db.commit()
        pid = p.id

    # _recover_tasks must skip the failed task while recovery is in flight.
    service._recover_tasks()
    with iso() as db:
        stuck = [t for t in stage_tasks(db, pid, "analysis") if t.task_key == "ANL-1"][0]
        assert stuck.status == "failed"
        assert stuck.attempt_count == 0


def test_tick_triggers_stall_recovery(iso, monkeypatch):
    with iso() as db:
        p = Project(id=new_id("prj"), name="TickStalled", slug="tickstalled", status="analysis")
        db.add(p)
        a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
        db.add(a)
        t = Task(id=new_id("tsk"), project_id=p.id, task_key="ANL-1", title="stuck",
                 type="requirement", phase="analysis", status="blocked",
                 blocked_reason="[auto-restart:2]", attempt_count=2)
        db.add(t)
        db.commit()
        pid = p.id
        p.stall_first_seen_at = now_ms() - 10 * 60 * 1000
        db.commit()

    old_oc = service._oc
    service._oc = None
    service._agent_runs.clear()
    service._busy_agents.clear()
    service._scheduled_tasks.clear()
    try:
        service._tick()
    finally:
        service._oc = old_oc

    with iso() as db:
        tasks = stage_tasks(db, pid, "analysis")
        assert "TOP-REC-ANALYSIS-1" in {t.task_key for t in tasks}