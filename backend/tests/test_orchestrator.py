"""Orchestrator tests with FakeOpenCode (architecture-v2 §8).

Runs against an isolated temporary database so it cannot pollute the shared
session-scoped test DB used by org/intake tests.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import Agent, Approval, AgentQuestion, Project, Task, TaskDependency, TaskExecution, new_id
from app.opencode.fake import FakeOpenCode
from app.orchestrator import service
from app.orchestrator.report import parse_task_report
from app.orchestrator.stages import (
    create_approval,
    create_stage_tasks,
    load_dev_plan,
    recompute_progress,
    validate_dev_plan,
)
from app import models  # noqa: F401  (register tables)


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite+pysqlite:///{tmp_path / 'iso.db'}", future=True)
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False, future=True)
    monkeypatch.setattr("app.db.SessionLocal", factory)
    return factory


# ---------------------------------------------------------------------------
# report parser
# ---------------------------------------------------------------------------

def test_parse_report_done():
    r = parse_task_report("""prose before
=== TASK REPORT ===
TASK: DEV-1
STATUS: DONE
FILES CHANGED:
 - backend/app.py
 - tests/test_app.py
SUMMARY: implemented thing
VERIFICATION:
 - command: pytest
   result: 3 passed
KNOWN LIMITATIONS:
 - none
OPEN QUESTIONS:
 - none
=== END REPORT ===
trailing prose""")
    assert r.present and r.status == "DONE"
    assert r.files_changed == ["backend/app.py", "tests/test_app.py"]
    assert r.summary == "implemented thing"
    assert "3 passed" in r.verification


def test_parse_report_blocked_and_needs_clarification():
    r = parse_task_report("=== TASK REPORT ===\nSTATUS: BLOCKED\nSUMMARY: waiting on X\n=== END REPORT ===")
    assert r.status == "BLOCKED" and r.summary == "waiting on X"
    r = parse_task_report("=== TASK REPORT ===\nSTATUS: NEEDS_CLARIFICATION\n"
                          "OPEN QUESTIONS:\n - what currency?\n=== END REPORT ===")
    assert r.status == "NEEDS_CLARIFICATION" and r.open_questions == ["what currency?"]


def test_parse_report_garbage():
    assert not parse_task_report("hello there, no report").present
    assert not parse_task_report("").present


def test_parse_report_no_files():
    r = parse_task_report("=== TASK REPORT ===\nSTATUS: DONE\nFILES CHANGED:\n - (none)\n=== END REPORT ===")
    assert r.files_changed == []


# ---------------------------------------------------------------------------
# dev plan validation
# ---------------------------------------------------------------------------

def test_validate_dev_plan_ok():
    plan = validate_dev_plan([{"task_key": "DEV-1", "title": "x", "assigned_agent": "backend-developer",
                               "depends_on": [], "type": "development"}])
    assert plan[0]["task_key"] == "DEV-1"


def test_validate_dev_plan_rejects_garbage():
    with pytest.raises(ValueError):
        validate_dev_plan({"not": "a list"})
    with pytest.raises(ValueError):
        validate_dev_plan([{"task_key": "D1", "title": "x"}, {"task_key": "D1", "title": "y"}])
    with pytest.raises(ValueError):
        validate_dev_plan([])


def test_load_dev_plan_fallback(tmp_path):
    project = Project(name="P", slug="p", workspace_path=str(tmp_path))
    (tmp_path / "architecture").mkdir()
    plan, warning = load_dev_plan(project)
    assert plan and warning
    (tmp_path / "architecture" / "dev-plan.json").write_text("not json", encoding="utf-8")
    plan, warning = load_dev_plan(project)
    assert plan and warning
    (tmp_path / "architecture" / "dev-plan.json").write_text(
        '[{"task_key":"DEV-1","title":"t","assigned_agent":"backend-developer"}]', encoding="utf-8")
    plan, warning = load_dev_plan(project)
    assert warning is None and plan[0]["task_key"] == "DEV-1"


# ---------------------------------------------------------------------------
# stage driver
# ---------------------------------------------------------------------------

def _mk_project(db, slug, tmp_path=None):
    p = Project(id=new_id("prj"), name="Stage", slug=slug, status="analysis",
                workspace_path=str(tmp_path) if tmp_path else None)
    db.add(p)
    db.commit()
    return p


def test_stage_driver_analysis_gate(iso, tmp_path):
    # _stage_driver no longer auto-advances; user must manually start next phase.
    with iso() as db:
        p = _mk_project(db, "stage-driver", tmp_path)
        from app.models import TaskDeliverable, new_id
        for t in create_stage_tasks(db, p, "analysis"):
            t.status = "completed"
            db.add(TaskDeliverable(id=new_id("dlv"), task_id=t.id,
                    project_id=p.id, kind="other", title=t.task_key,
                    files_changed=[], summary="done"))
        db.commit()
        service._stage_driver()
        pid = p.id
    with iso() as db:
        p = db.query(Project).filter_by(id=pid).first()
        # No auto-advancement: project stays in analysis status
        assert p.status == "analysis"
        # No approval records created by stage driver alone
        assert db.query(Approval).filter_by(project_id=pid).count() == 0


def test_stage_driver_advance_on_approval(iso, tmp_path):
    # With explicit approval, _stage_driver still does not auto-advance.
    # The project remains in its current status; user must manually start next phase.
    with iso() as db:
        p = _mk_project(db, "stage-advance", tmp_path)
        from app.models import TaskDeliverable, new_id
        for t in create_stage_tasks(db, p, "analysis"):
            t.status = "completed"
            db.add(TaskDeliverable(id=new_id("dlv"), task_id=t.id,
                    project_id=p.id, kind="other", title=t.task_key,
                    files_changed=[], summary="done"))
        db.commit()
        p.status = "awaiting_analysis_approval"
        a = create_approval(db, p, "analysis", "gate", "")
        a.status = "approved"
        db.commit()
        pid = p.id
        service._stage_driver()
    with iso() as db:
        p = db.query(Project).filter_by(id=pid).first()
        from app.orchestrator.stages import LEGACY_STATUS_MAP
        normalised = LEGACY_STATUS_MAP.get(p.status, p.status)
        assert p.status == normalised
        # No architecture-phase tasks auto-created even with approval
        assert len(db.query(Task).filter_by(project_id=pid, phase="architecture").all()) == 0


def test_stage_driver_development_from_plan(iso, tmp_path):
    # _stage_driver does not auto-advance from architecture to development.
    # The project stays in awaiting_architecture_approval until user explicitly starts development.
    (tmp_path / "architecture").mkdir()
    (tmp_path / "architecture" / "dev-plan.json").write_text(
        '[{"task_key":"DEV-1","title":"backend","assigned_agent":"backend-developer",'
        '"depends_on":[],"type":"development","definition_of_done":"x"},'
        '{"task_key":"DEV-2","title":"frontend","assigned_agent":"frontend-developer",'
        '"depends_on":["DEV-1"],"type":"development","definition_of_done":"y"}]',
        encoding="utf-8")
    with iso() as db:
        p = _mk_project(db, "dev-plan-stage", tmp_path)
        p.status = "awaiting_architecture_approval"
        from app.models import TaskDeliverable, new_id
        for t in create_stage_tasks(db, p, "architecture"):
            t.status = "completed"
            db.add(TaskDeliverable(id=new_id("dlv"), task_id=t.id,
                    project_id=p.id, kind="other", title=t.task_key,
                    files_changed=[], summary="done"))
        db.commit()
        a = create_approval(db, p, "architecture", "gate", "")
        a.status = "approved"
        db.commit()
        pid = p.id
        service._stage_driver()
    with iso() as db:
        p = db.query(Project).filter_by(id=pid).first()
        from app.orchestrator.stages import LEGACY_STATUS_MAP
        normalised = LEGACY_STATUS_MAP.get(p.status, p.status)
        assert p.status == normalised
        # No development-phase tasks auto-created
        tasks = db.query(Task).filter_by(project_id=pid, phase="development").all()
        assert {t.task_key for t in tasks} == set()


# ---------------------------------------------------------------------------
# full execution with FakeOpenCode
# ---------------------------------------------------------------------------

def _mk_task(db, ws, slug, agent_key, task_key, phase, type_):
    p = Project(id=new_id("prj"), name=slug, slug=slug, workspace_path=str(ws), status=phase)
    a = Agent(id=new_id("agt"), agent_key=agent_key, name=agent_key, status="idle")
    db.add_all([p, a])
    db.commit()
    t = Task(id=new_id("tsk"), project_id=p.id, task_key=task_key, title="t",
             type=type_, phase=phase, status="backlog", assigned_agent_id=a.id,
             definition_of_done="x")
    db.add(t)
    db.commit()
    return t.id, p.id, a.id


@pytest.mark.asyncio
async def test_execute_task_success(iso, tmp_path):
    ws = tmp_path / "exec-ws"
    (ws / "backend").mkdir(parents=True)
    (ws / "backend" / "app.py").write_text("print('ok')", encoding="utf-8")
    with iso() as db:
        ids = _mk_task(db, ws, "exec", "backend-developer", "DEV-1", "development", "development")

    fake = FakeOpenCode()
    fake.script_next(
        "=== TASK REPORT ===\nTASK: DEV-1\nSTATUS: DONE\nFILES CHANGED:\n - backend/app.py\n"
        "SUMMARY: built API\nVERIFICATION:\n - command: pytest\n   result: ok\n"
        "KNOWN LIMITATIONS:\n - none\nOPEN QUESTIONS:\n - none\n=== END REPORT ===")
    old_oc = service._oc
    service._oc = fake
    consumer = asyncio.create_task(service._event_consumer())
    try:
        await asyncio.wait_for(service._execute(*ids), timeout=20)
    finally:
        service._oc = old_oc
        consumer.cancel()
    with iso() as db:
        t = db.query(Task).filter_by(id=ids[0]).first()
        assert t.status == "completed", t.status
        assert t.summary == "built API"
        exe = db.query(TaskExecution).filter_by(task_id=t.id).first()
        assert exe.status == "succeeded" and exe.agent_id == ids[2]
        a = db.query(Agent).filter_by(id=ids[2]).first()
        assert a.status == "idle" and a.completed_task_count == 1
        assert any("DEV-1" in p for _, p in fake.prompts)


@pytest.mark.asyncio
async def test_execute_task_needs_clarification_creates_question(iso, tmp_path):
    ws = tmp_path / "exec-ws2"
    ws.mkdir(parents=True)
    with iso() as db:
        ids = _mk_task(db, ws, "exec2", "business-analyst", "ANL-1", "analysis", "requirement")
    fake = FakeOpenCode()
    fake.script_next("=== TASK REPORT ===\nSTATUS: NEEDS_CLARIFICATION\n"
                     "OPEN QUESTIONS:\n - Which currency should amounts use?\n=== END REPORT ===")
    old_oc = service._oc
    service._oc = fake
    consumer = asyncio.create_task(service._event_consumer())
    try:
        await asyncio.wait_for(service._execute(*ids), timeout=20)
    finally:
        service._oc = old_oc
        consumer.cancel()
    with iso() as db:
        t = db.query(Task).filter_by(id=ids[0]).first()
        assert t.status == "blocked"
        q = db.query(AgentQuestion).filter_by(project_id=ids[1]).first()
        assert q and "currency" in q.question
        # The question is handled by the autonomous decision engine; no human
        # approval row is created.
        assert db.query(Approval).filter_by(project_id=ids[1]).first() is None


@pytest.mark.asyncio
async def test_execute_task_retry_on_missing_report(iso, tmp_path):
    ws = tmp_path / "exec-ws3"
    ws.mkdir(parents=True)
    with iso() as db:
        ids = _mk_task(db, ws, "exec3", "backend-developer", "DEV-9", "development", "development")
    fake = FakeOpenCode()
    fake.script_next("I did not follow instructions at all.")
    old_oc = service._oc
    service._oc = fake
    consumer = asyncio.create_task(service._event_consumer())
    try:
        await asyncio.wait_for(service._execute(*ids), timeout=20)
    finally:
        service._oc = old_oc
        consumer.cancel()
    with iso() as db:
        t = db.query(Task).filter_by(id=ids[0]).first()
        # First failure stops the task; review starts from _recover_tasks.
        assert t.status == "failed" and t.attempt_count == 1
        assert db.query(TaskExecution).filter_by(task_id=t.id).first().status == "failed"


def test_recompute_progress(iso, tmp_path):
    with iso() as db:
        p = _mk_project(db, "progress", tmp_path)
        db.add_all([
            Task(id=new_id("tsk"), project_id=p.id, task_key="A", title="a", status="completed"),
            Task(id=new_id("tsk"), project_id=p.id, task_key="B", title="b", status="backlog"),
        ])
        db.commit()
        recompute_progress(db, p)
        assert p.progress_pct == 50


@pytest.mark.asyncio
async def test_execute_task_blocked_on_missing_deliverable(iso, tmp_path):
    ws = tmp_path / "exec-ws-missing"
    ws.mkdir(parents=True)
    # Note: backend/app.py is NOT created, so the claimed file is missing.
    with iso() as db:
        ids = _mk_task(db, ws, "execm", "backend-developer", "DEV-M", "development", "development")
    fake = FakeOpenCode()
    fake.script_next(
        "=== TASK REPORT ===\nTASK: DEV-M\nSTATUS: DONE\nFILES CHANGED:\n - backend/app.py\nSUMMARY: built API\nVERIFICATION:\n - command: pytest\n   result: ok\nKNOWN LIMITATIONS:\n - none\nOPEN QUESTIONS:\n - none\n=== END REPORT ===")
    old_oc = service._oc
    service._oc = fake
    consumer = asyncio.create_task(service._event_consumer())
    try:
        await asyncio.wait_for(service._execute(*ids), timeout=20)
    finally:
        service._oc = old_oc
        consumer.cancel()
    with iso() as db:
        t = db.query(Task).filter_by(id=ids[0]).first()
        assert t.status == "blocked", t.status
        assert "missing" in (t.blocked_reason or "").lower()
        exe = db.query(TaskExecution).filter_by(task_id=t.id).first()
        assert exe.status == "failed"
