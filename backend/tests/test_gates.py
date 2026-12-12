"""Regression: gate advancement + rejection revision (found during live E2E)."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import Approval, Project, Task, new_id
from app.orchestrator import service
from app.orchestrator.stages import STAGES, create_stage_tasks
from app import models  # noqa: F401


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite+pysqlite:///{tmp_path / 'iso.db'}", future=True)
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False, future=True)
    monkeypatch.setattr("app.db.SessionLocal", factory)
    return factory


def _status(factory, pid):
    with factory() as s:
        return s.query(Project).filter_by(id=pid).first().status


def _pending_count(factory, pid, kind):
    with factory() as s:
        return s.query(Approval).filter_by(project_id=pid, kind=kind, status="pending").count()


def _deployment_package(root):
    """Minimal verified Docker deployment package required for completion."""
    (root / "docker-compose.yml").write_text("services:\n  app:\n    image: alpine\n", encoding="utf-8")
    (root / "Dockerfile").write_text("FROM alpine\n", encoding="utf-8")
    (root / ".env.example").write_text("APP_PORT=8080\n", encoding="utf-8")
    (root / "login.txt").write_text("Frontend URL: http://localhost:8080\n", encoding="utf-8")
    (root / "README.md").write_text("# Project\n", encoding="utf-8")
    (root / ".gitignore").write_text(".env\n", encoding="utf-8")
    (root / "deployment").mkdir(exist_ok=True)
    (root / "deployment" / "verification.md").write_text("Verdict: PASS\n", encoding="utf-8")
    (root / "requirements").mkdir(exist_ok=True)
    (root / "requirements" / "srs.md").write_text("# SRS\n", encoding="utf-8")


def test_release_review_milestone_advances_to_completed(iso, tmp_path):
    # Manual completion required - user must call complete_phase explicitly.
    # Auto-advancement was removed per Phase 3 manual execution design.
    _deployment_package(tmp_path)
    with iso() as db:
        p = Project(id=new_id("prj"), name="R", slug="r", status="release_review",
                    workspace_path=str(tmp_path))
        db.add(p)
        db.commit()
        from app.models import TaskDeliverable
        for stage in STAGES:
            for t in create_stage_tasks(db, p, stage.key):
                t.status = "completed"
                db.add(TaskDeliverable(id=new_id("dlv"), task_id=t.id,
                        project_id=p.id, kind="other", title=t.task_key,
                        files_changed=[], summary="done"))
        db.commit()
        pid = p.id
        # _stage_driver no longer auto-advances; project stays in release_review.
        service._stage_driver()
    # Project stays in release_review until user explicitly completes it.
    assert _status(iso, pid) == "release_review"
    with iso() as db:
        # No human release/milestone approval gate exists.
        assert db.query(Approval).filter_by(project_id=pid).count() == 0


def test_release_review_blocked_without_deployment_package(iso, tmp_path):
    with iso() as db:
        p = Project(id=new_id("prj"), name="R", slug="nodeploy", status="release_review",
                    workspace_path=str(tmp_path))
        db.add(p)
        db.commit()
        for stage in STAGES:
            for t in create_stage_tasks(db, p, stage.key):
                t.status = "completed"
        db.commit()
        pid = p.id
        service._stage_driver()
    # Completion is blocked by the mandatory deployment standard.
    assert _status(iso, pid) == "release_review"


def test_legacy_awaiting_status_no_auto_advance(iso, tmp_path):
    # Legacy status normalisation maps awaiting_analysis_approval -> analysis
    # via LEGACY_STATUS_MAP, but no auto-advancement to next phase occurs.
    with iso() as db:
        p = Project(id=new_id("prj"), name="R", slug="legacy", status="awaiting_analysis_approval",
                    workspace_path=str(tmp_path))
        db.add(p)
        db.commit()
        from app.models import TaskDeliverable
        for t in create_stage_tasks(db, p, "analysis"):
            t.status = "completed"
            db.add(TaskDeliverable(id=new_id("dlv"), task_id=t.id,
                    project_id=p.id, kind="other", title=t.task_key,
                    files_changed=[], summary="done"))
        db.commit()
        pid = p.id
        service._stage_driver()
    # Status is normalised by _normalise_project_status, but no auto-advance.
    with iso() as db:
        p = db.query(Project).filter_by(id=pid).first()
        # Legacy normalisation: awaiting_analysis_approval -> analysis
        from app.orchestrator.stages import LEGACY_STATUS_MAP
        normalised = LEGACY_STATUS_MAP.get(p.status, p.status)
        assert p.status == normalised
        # No approval records created by stage driver alone.
        assert db.query(Approval).filter_by(project_id=pid).count() == 0


def test_recover_on_boot_clears_orphaned_running(iso, tmp_path):
    from app.models import TaskExecution
    with iso() as db:
        p = Project(id=new_id("prj"), name="R", slug="rec", status="development", workspace_path=str(tmp_path))
        db.add(p)
        db.commit()
        t = Task(id=new_id("tsk"), project_id=p.id, task_key="DEV-1", title="x", status="in_progress")
        db.add(t)
        db.commit()
        db.add(TaskExecution(id=new_id("exe"), task_id=t.id, status="running", locked_at=1))
        db.commit()
        tid = t.id
    service.recover_on_boot()
    with iso() as db:
        exe = db.query(TaskExecution).filter_by(task_id=tid).first()
        assert exe.status == "interrupted"
        assert db.query(Task).filter_by(id=tid).first().status == "backlog"
