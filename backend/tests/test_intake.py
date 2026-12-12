"""Requirement intake tests (architecture-v2 §8, GitHub-only intake)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.intake.extract import extract_text
from app.intake.workspace import slugify, validate_target_directory
from app.models import Project


def test_slugify():
    assert slugify("My Project! 2026") == "my-project-2026"
    assert slugify("   ") == "project"


def test_target_directory_validation(tmp_path, tmp_root):
    # absolute + inside allowed roots (repo or home) -> ok
    d = tmp_root / "some-target"
    p = validate_target_directory(str(d))  # doesn't need to exist if parent does
    assert p.is_absolute()
    # non-absolute rejected
    with pytest.raises(ValueError):
        validate_target_directory("relative/path")
    # empty rejected
    with pytest.raises(ValueError):
        validate_target_directory("   ")


def test_target_directory_outside_roots_rejected(tmp_root):
    # /proc (POSIX) or a clearly-external windows path -> rejected unless home/repo
    external = Path(tmp_root.anchor + "definitely-not-under-home-xyz123")
    with pytest.raises(ValueError):
        validate_target_directory(str(external))


def test_extraction_txt_md():
    text, warns = extract_text(Path("a.txt"), b"hello world")
    assert text == "hello world" and not warns
    text, warns = extract_text(Path("a.md"), b"# Title\n\nBody")
    assert "Title" in text and "Body" in text


def test_extraction_html():
    text, _ = extract_text(Path("a.html"), b"<html><body><p>Hi</p><script>x()</script></body></html>")
    assert "Hi" in text and "x()" not in text


def test_extraction_pdf_docx_xlsx(tmp_path):
    # minimal real PDF
    pdf = (
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]\n"
        b"/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
        b"4 0 obj<</Length 44>>stream\nBT /F1 12 Tf 20 100 Td (Hello PDF) Tj ET\nendstream endobj\n"
        b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n"
        b"trailer<</Root 1 0 R>>\n%%EOF"
    )
    try:
        text, _ = extract_text(Path("a.pdf"), pdf)
        assert isinstance(text, str)
    except Exception as e:  # noqa: BLE001
        pytest.fail(f"pdf extraction raised: {e}")

    from docx import Document
    from openpyxl import Workbook

    doc = Document()
    doc.add_paragraph("DOCX hello content")
    dp = tmp_path / "t.docx"
    doc.save(dp)
    text, _ = extract_text(dp, dp.read_bytes())
    assert "DOCX hello content" in text

    wb = Workbook()
    wb.active.append(["Name", "Amount"])
    wb.active.append(["rent", 1000])
    xp = tmp_path / "t.xlsx"
    wb.save(xp)
    text, _ = extract_text(xp, xp.read_bytes())
    assert "rent" in text and "1000" in text


def test_extraction_never_raises():
    text, warns = extract_text(Path("a.pdf"), b"not a real pdf")
    assert isinstance(text, str) and isinstance(warns, list)


def test_submit_requires_github_repo(client, tmp_root):
    """Submit is onboarding-only and requires a connected GitHub repo.

    The legacy document-upload endpoint has been removed entirely; project
    creation never starts development.
    """
    r = client.post(
        "/api/projects",
        json={"name": "T Intake", "target_directory": str(tmp_root / "intake-target")},
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert (tmp_root / "intake-target" / "t-intake").is_dir()
    ws = tmp_root / "intake-target" / "t-intake"
    assert (ws / "AGENTS.md").exists() and (ws / ".opencode" / "agents").is_dir()
    assert (ws / "shared" / "status.md").exists()
    # No GitHub repo connected yet: submit is a 400 and starts nothing.
    r = client.post(f"/api/projects/{pid}/submit")
    assert r.status_code == 400, r.text
    assert "GitHub" in r.text
    # Old upload endpoint must be gone (404), not merely deprecated.
    r = client.post(
        f"/api/projects/{pid}/documents",
        files={"files": ("requirements.md", b"# Req", "text/markdown")},
    )
    assert r.status_code == 404, r.text
    # Still no tasks, still awaiting_requirements.
    assert client.get(f"/api/tasks", params={"project_id": pid}).json() == []
    detail = client.get(f"/api/projects/{pid}").json()
    assert detail["status"] == "awaiting_requirements"


def test_submit_onboards_only_with_github(client, tmp_root, monkeypatch):
    """With a (mocked) GitHub repo, submit only discovers/onboards: no phase
    start, no tasks created, status unchanged."""
    import app.intake.router as intake_router

    r = client.post(
        "/api/projects",
        json={"name": "Onboard Only", "target_directory": str(tmp_root / "onboard-target")},
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]

    from app.db import db_session

    with db_session() as db:
        p = db.query(Project).filter_by(id=pid).first()
        p.github_repo_url = "https://github.com/test-org/test-repo"
        p.github_working_branch = "main"
        p.github_default_branch = "main"
        db.commit()

    monkeypatch.setattr(
        intake_router,
        "verify_repository",
        lambda url, branch=None, token=None: {
            "branch_sha": "a" * 40,
            "default_branch": "main",
            "repository_url": url,
        },
    )
    monkeypatch.setattr(intake_router, "ensure_repo_checkout", lambda *a, **k: None)
    monkeypatch.setattr(intake_router, "resolve_git_token", lambda *a, **k: None)

    r = client.post(f"/api/projects/{pid}/submit")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["phase_started"] is False
    assert body["tasks_created"] == 0
    assert body["status"] == "awaiting_requirements"
    assert body["commit_sha"] == "a" * 40
    assert "discovery" in body
    # Still no executable tasks; a phase must be started explicitly.
    assert client.get(f"/api/tasks", params={"project_id": pid}).json() == []
    detail = client.get(f"/api/projects/{pid}").json()
    assert detail["status"] == "awaiting_requirements"


def test_project_slug_collision(client, tmp_root):
    base = {"name": "Same Name", "target_directory": str(tmp_root / "slug-target")}
    r1 = client.post("/api/projects", json=base)
    r2 = client.post("/api/projects", json=base)
    assert r1.status_code == 201
    assert r2.status_code == 409
    r3 = client.post(
        "/api/projects",
        json={"name": "Same  Name!", "target_directory": str(tmp_root / "slug-target2")},
    )
    assert r3.status_code == 201
    assert r1.json()["slug"] != r3.json()["slug"]


def test_document_content_traversal_rejected(client, tmp_root):
    r = client.post("/api/projects", json={"name": "Trav", "target_directory": str(tmp_root / "trav")})
    pid = r.json()["id"]
    r = client.get(f"/api/projects/{pid}/document-content", params={"path": "../../../etc/passwd"})
    assert r.status_code in (403, 404)


def test_fs_dirs(client, tmp_root):
    r = client.get("/api/fs/dirs")
    assert r.status_code == 200 and "roots" in r.json()
    r = client.get("/api/fs/dirs", params={"path": "C:\\definitely-not-here-xyz"})
    assert r.status_code in (403, 404)


def test_approval_decide_is_gone_and_archive_is_read_only(client, tmp_root):
    r = client.post("/api/projects", json={"name": "Appr", "target_directory": str(tmp_root / "appr")})
    pid = r.json()["id"]
    from app.db import db_session
    from app.orchestrator.stages import create_approval
    from app.models import Approval, Project

    with db_session() as db:
        project = db.query(Project).filter_by(id=pid).first()
        a = create_approval(db, project, "analysis", "test gate", "body")
        aid = a.id
    r = client.post(
        f"/api/approvals/{aid}/decide",
        json={"decision": "approved", "note": "looks good", "decided_by": "ceo"},
    )
    assert r.status_code == 410, r.text
    with db_session() as db:
        row = db.query(Approval).filter_by(id=aid).first()
        assert row is not None and row.status == "pending"
        assert not row.decision_comment
    archive = client.get("/api/approvals", params={"project_id": pid}).json()
    assert any(x["id"] == aid and x["historical"] is True for x in archive)


def test_task_patch_retry(client, tmp_root):
    """Task create/update API itself still works; it no longer depends on the
    removed upload/submit flow."""
    from app.db import db_session
    from app.models import Task, new_id

    r = client.post("/api/projects", json={"name": "TaskP", "target_directory": str(tmp_root / "taskp")})
    pid = r.json()["id"]
    with db_session() as db:
        t = Task(
            id=new_id("tsk"), project_id=pid, task_key="ANL-1", title="t",
            status="backlog", type="requirement", phase="analysis",
        )
        db.add(t)
        db.commit()
        tid = t.id
    r = client.patch(f"/api/tasks/{tid}", json={"status": "backlog"})
    assert r.status_code == 200 and r.json()["status"] == "backlog"
    r = client.patch(f"/api/tasks/{tid}", json={"status": "not-a-status"})
    assert r.status_code == 400
    r = client.patch(f"/api/tasks/{tid}", json={"priority": "high"})
    assert r.json()["priority"] == "high"


def test_sample_requirement_download(client):
    r = client.get("/api/sample-requirement")
    assert r.status_code == 200
    assert "attachment" in r.headers.get("content-disposition", "").lower()
    assert "sample-requirement.md" in r.headers.get("content-disposition", "").lower()
    assert "Project Overview" in r.text
    assert "Acceptance Criteria" in r.text


def test_delete_project_removes_records_and_workspace(client, tmp_root):
    r = client.post(
        "/api/projects",
        json={"name": "Delete Me", "target_directory": str(tmp_root / "del-target")},
    )
    assert r.status_code == 201
    pid = r.json()["id"]
    ws = tmp_root / "del-target" / "delete-me"
    assert ws.exists()
    r = client.delete(f"/api/projects/{pid}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["deleted"] is True and body["workspace_removed"] is True
    assert not ws.exists()
    assert client.get(f"/api/projects/{pid}").status_code == 404
    assert client.get("/api/tasks", params={"project_id": pid}).json() == []
    remaining_activity = client.get("/api/activity", params={"project_id": pid}).json()
    assert all(e["type"] == "project.deleted" for e in remaining_activity)


def test_delete_project_rejects_running_execution(client, tmp_root):
    from app.db import db_session
    from app.models import Task, TaskExecution, new_id, now_ms

    r = client.post("/api/projects", json={"name": "Busy", "target_directory": str(tmp_root / "busy-target")})
    pid = r.json()["id"]
    with db_session() as db:
        t = Task(
            id=new_id("tsk"), project_id=pid, task_key="ANL-1", title="t",
            status="in_progress", type="requirement", phase="analysis",
        )
        db.add(t)
        db.flush()
        db.add(TaskExecution(id=new_id("exe"), task_id=t.id, status="running", locked_at=now_ms()))
        db.commit()
    r = client.delete(f"/api/projects/{pid}")
    assert r.status_code == 409
    assert "running" in r.json()["detail"].lower()


def test_submit_creates_requirement_registry(client, tmp_root, monkeypatch):
    """Submit no longer builds a requirement registry from uploads. Requirements
    come from repository discovery/analysis inside a started phase; submit alone
    creates none and starts no phase."""
    import app.intake.router as intake_router

    r = client.post(
        "/api/projects",
        json={"name": "ReqReg", "target_directory": str(tmp_root / "reqreg-target")},
    )
    assert r.status_code == 201
    pid = r.json()["id"]

    from app.db import db_session

    with db_session() as db:
        p = db.query(Project).filter_by(id=pid).first()
        p.github_repo_url = "https://github.com/test-org/test-repo"
        p.github_working_branch = "main"
        p.github_default_branch = "main"
        db.commit()

    monkeypatch.setattr(
        intake_router,
        "verify_repository",
        lambda url, branch=None, token=None: {
            "branch_sha": "b" * 40,
            "default_branch": "main",
            "repository_url": url,
        },
    )
    monkeypatch.setattr(intake_router, "ensure_repo_checkout", lambda *a, **k: None)
    monkeypatch.setattr(intake_router, "resolve_git_token", lambda *a, **k: None)

    r = client.post(f"/api/projects/{pid}/submit")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["phase_started"] is False
    assert body["tasks_created"] == 0
    rr = client.get(f"/api/projects/{pid}/requirements")
    assert rr.status_code == 200
    data = rr.json()
    assert data["count"] == 0


def test_link_requirement_coverage_marks_covered(client, tmp_root, monkeypatch):
    from app.db import db_session
    from app.models import Requirement, RequirementCoverage, Task, TaskDeliverable, new_id
    from app.orchestrator.report import parse_task_report
    from app.orchestrator import service

    r = client.post(
        "/api/projects",
        json={"name": "LinkCov", "target_directory": str(tmp_root / "linkcov-target")},
    )
    assert r.status_code == 201
    pid = r.json()["id"]

    with db_session() as db:
        req = Requirement(
            id=new_id("req"), project_id=pid, req_key="REQ-1", title="t",
            description="d", status="open",
        )
        db.add(req)
        db.commit()
        task = Task(
            id=new_id("task"), project_id=pid, task_key="DEV-X",
            title="do thing", status="in_progress",
        )
        db.add(task)
        db.flush()
        dlv = TaskDeliverable(
            id=new_id("dlv"), task_id=task.id, project_id=pid,
            summary="done", files_changed=["app.py"], test_results="pytest ok",
        )
        db.add(dlv)
        db.commit()
        report = parse_task_report(
            "=== TASK REPORT ===\nTASK: DEV-X\nSTATUS: DONE\nFILES CHANGED:\n - app.py\n"
            "REQUIREMENTS COVERED:\n - REQ-1\n"
            "SUMMARY: done\n"
            "VERIFICATION:\n - command: pytest\n   result: ok\n"
            "KNOWN LIMITATIONS:\n - none\nOPEN QUESTIONS:\n - none\n=== END REPORT ==="
        )
        assert report.requirements_covered == ["REQ-1"]
        service._link_requirement_coverage(db, task, report, dlv)
        db.commit()
        cov = db.query(RequirementCoverage).filter_by(project_id=pid).all()
        covered = [c for c in cov if c.status == "covered"]
        assert len(covered) == 1
        assert covered[0].task_id == task.id
        req = db.query(Requirement).filter_by(project_id=pid, req_key="REQ-1").first()
        assert req.status == "covered"