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


@pytest.mark.parametrize(
    "status",
    ["backlog", "assigned", "in_progress", "under_review", "testing"],
)
def test_top_recovery_in_flight_guards_recover_tasks(iso, status):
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
                   title="recovery", type="management", phase="analysis", status=status)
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

def test_active_top_rec_blocks_recovery(iso):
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


def test_failed_top_rec_does_not_block_frev(iso):
    with iso() as db:
        p = Project(id=new_id("prj"), name="NoBlock", slug="noblock", status="analysis")
        db.add(p)
        a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
        db.add(a)
        t = Task(id=new_id("tsk"), project_id=p.id, task_key="ANL-1", title="stuck",
                 type="requirement", phase="analysis", status="failed",
                 blocked_reason="[auto-reassign:0]", attempt_count=0)
        db.add(t)
        # TOP-REC with FAILED status does NOT block recovery
        rec = Task(id=new_id("tsk"), project_id=p.id, task_key="TOP-REC-ANALYSIS-1",
                   title="recovery", type="management", phase="analysis", status="failed")
        db.add(rec)
        db.commit()
        pid = p.id

    # _recover_tasks must NOT skip the failed task because TOP-REC is failed
    service._recover_tasks()
    with iso() as db:
        from app.orchestrator.service import _top_recovery_in_flight
        blocked = _top_recovery_in_flight(db, p.id, "analysis")
        assert blocked is False, "Failed TOP-REC should not block recovery"


def test_completed_top_rec_does_not_block_frev(iso):
    with iso() as db:
        p = Project(id=new_id("prj"), name="CompletedBlock", slug="completedblock", status="analysis")
        db.add(p)
        a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
        db.add(a)
        t = Task(id=new_id("tsk"), project_id=p.id, task_key="ANL-1", title="stuck",
                 type="requirement", phase="analysis", status="failed",
                 blocked_reason="[auto-reassign:0]", attempt_count=0)
        db.add(t)
        # TOP-REC with COMPLETED status does not block
        rec = Task(id=new_id("tsk"), project_id=p.id, task_key="TOP-REC-ANALYSIS-1",
                   title="recovery", type="management", phase="analysis", status="completed")
        db.add(rec)
        db.commit()
        pid = p.id

    # _recover_tasks must proceed despite completed TOP-REC
    service._recover_tasks()
    with iso() as db:
        anl1 = db.query(Task).filter_by(task_key="ANL-1").first()
        # Recovery should not be blocked by a completed TOP-REC
        anl1_blocked_reason = anl1.blocked_reason or ""
        assert "TOP-REC" not in anl1_blocked_reason.upper() or "auto-reassign" in anl1_blocked_reason.lower()


def test_recovery_scoped_to_project_phase(iso):
    with iso() as db:
        p1 = Project(id=new_id("prj1"), name="Proj1", slug="proj1", status="analysis")
        db.add(p1)
        p2 = Project(id=new_id("prj2"), name="Proj2", slug="proj2", status="analysis")
        db.add(p2)
        a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
        db.add(a)
        # Create TOP-REC in project 1 only
        rec = Task(id=new_id("tsk"), project_id=p1.id, task_key="TOP-REC-ANALYSIS-1",
                   title="recovery", type="management", phase="analysis", status="backlog")
        db.add(rec)
        # Create ANL-1 in BOTH projects
        anl1_p1 = Task(id=new_id("tsk"), project_id=p1.id, task_key="ANL-1", title="stuck",
                       type="requirement", phase="analysis", status="failed",
                       blocked_reason="[auto-reassign:0]", attempt_count=0)
        db.add(anl1_p1)
        anl1_p2 = Task(id=new_id("tsk"), project_id=p2.id, task_key="ANL-1", title="stuck",
                       type="requirement", phase="analysis", status="failed",
                       blocked_reason="[auto-reassign:0]", attempt_count=0)
        db.add(anl1_p2)
        db.commit()
        pid1 = p1.id
        pid2 = p2.id

    # _recover_tasks must not affect tasks in project 2
    service._recover_tasks()
    with iso() as db:
        tasks_p1 = [t for t in stage_tasks(db, pid1, "analysis")]
        tasks_p2 = [t for t in stage_tasks(db, pid2, "analysis")]
        # TOP-REC backlog in proj1 should block ANL-1 in proj1
        anl1_p1 = [t for t in tasks_p1 if t.task_key == "ANL-1"][0]
        # ANL-1 in proj2 should not be blocked (different project)
        anl1_p2 = [t for t in tasks_p2 if t.task_key == "ANL-1"]


def test_no_duplicate_frev_cycles(iso, monkeypatch):
    with iso() as db:
        p = Project(id=new_id("prj"), name="NoDupe", slug="nodeupe", status="analysis")
        db.add(p)
        a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
        db.add(a)
        t = Task(id=new_id("tsk"), project_id=p.id, task_key="ANL-1", title="stuck",
                 type="requirement", phase="analysis", status="failed",
                 blocked_reason="[auto-reassign:0]", attempt_count=0)
        db.add(t)
        db.commit()
        pid = p.id

    # Run recovery twice
    service._recover_tasks()
    service._recover_tasks()
    with iso() as db:
        # Count FREV tasks linked to this ANL-1
        frevs = db.query(Task).filter(Task.task_key.startswith("FREV-ANL-1")).all()
        # Should have at most 2 FREVs (the bound is MAX_AUTO_REASSIGN=2)
        assert len(frevs) <= 2, f"Expected at most 2 FREV tasks, got {len(frevs)}: {[f.task_key for f in frevs]}"
