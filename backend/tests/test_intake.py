"""Requirement intake tests (architecture-v2 §8)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.intake.extract import extract_text
from app.intake.workspace import slugify, validate_target_directory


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
    pdf = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
           b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
           b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]"
           b"/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
           b"4 0 obj<</Length 44>>stream\nBT /F1 12 Tf 20 100 Td (Hello PDF) Tj ET\nendstream endobj\n"
           b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n"
           b"trailer<</Root 1 0 R>>\n%%EOF")
    try:
        text, _ = extract_text(Path("a.pdf"), pdf)
        assert isinstance(text, str)  # may extract "Hello PDF" or be empty; must not raise
    except Exception as e:  # noqa: BLE001
        pytest.fail(f"pdf extraction raised: {e}")

    # real DOCX + XLSX via the installed libs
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


def test_submit_requires_document(client, tmp_root):
    r = client.post("/api/projects", json={
        "name": "T Intake", "target_directory": str(tmp_root / "intake-target")})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert (tmp_root / "intake-target" / "t-intake").is_dir()
    # workspace skeleton
    ws = tmp_root / "intake-target" / "t-intake"
    assert (ws / "AGENTS.md").exists() and (ws / ".opencode" / "agents").is_dir()
    assert (ws / "shared" / "status.md").exists()
    # submit without any document
    r = client.post(f"/api/projects/{pid}/submit")
    assert r.status_code == 400
    # upload a document
    files = {"files": ("requirements.md", b"# Req\nFR1: do a thing", "text/markdown")}
    r = client.post(f"/api/projects/{pid}/documents", files=files)
    assert r.status_code == 200, r.text
    res = r.json()["results"][0]
    assert res["ok"] and res["extracted_chars"] > 0 and "FR1" in res["preview"]
    # documents listed
    docs = client.get(f"/api/projects/{pid}/documents").json()
    assert len(docs) == 1 and docs[0]["title"] == "requirements.md"
    assert (ws / "requirements" / "requirements.md").exists()
    # submit now works and creates Stage-1 tasks
    r = client.post(f"/api/projects/{pid}/submit")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "analysis" and body["tasks_created"] == 3
    tasks = client.get(f"/api/tasks", params={"project_id": pid}).json()
    keys = {t["task_key"] for t in tasks}
    assert {"ANL-1", "ANL-2", "ANL-3"} <= keys
    # pause / resume
    assert client.post(f"/api/projects/{pid}/pause").json()["paused"] is True
    assert client.post(f"/api/projects/{pid}/resume").json()["paused"] is False


def test_project_slug_collision(client, tmp_root):
    base = {"name": "Same Name", "target_directory": str(tmp_root / "slug-target")}
    r1 = client.post("/api/projects", json=base)
    r2 = client.post("/api/projects", json=base)
    assert r1.status_code == 201
    # duplicate project names are rejected to avoid ambiguous project records
    assert r2.status_code == 409
    # different name that would slug-collide still gets unique slug
    r3 = client.post("/api/projects", json={"name": "Same  Name!", "target_directory": str(tmp_root / "slug-target2")})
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
    r = client.get("/api/fs/dirs", params={"path": "C:\\\\definitely-not-here-xyz"})
    assert r.status_code in (403, 404)


def test_approval_decide_is_gone_and_archive_is_read_only(client, tmp_root):
    # Approval rows are now historical only; the human decision endpoint is gone.
    r = client.post("/api/projects", json={"name": "Appr", "target_directory": str(tmp_root / "appr")})
    pid = r.json()["id"]
    from app.db import db_session
    from app.orchestrator.stages import create_approval
    from app.models import Approval, Project
    with db_session() as db:
        project = db.query(Project).filter_by(id=pid).first()
        a = create_approval(db, project, "analysis", "test gate", "body")
        aid = a.id
    r = client.post(f"/api/approvals/{aid}/decide",
                    json={"decision": "approved", "note": "looks good", "decided_by": "ceo"})
    assert r.status_code == 410, r.text
    # The rejected call must not mutate the preserved history row.
    with db_session() as db:
        row = db.query(Approval).filter_by(id=aid).first()
        assert row is not None and row.status == "pending"
        assert not row.decision_comment
    archive = client.get("/api/approvals", params={"project_id": pid}).json()
    assert any(x["id"] == aid and x["historical"] is True for x in archive)


def test_task_patch_retry(client, tmp_root):
    r = client.post("/api/projects", json={"name": "TaskP", "target_directory": str(tmp_root / "taskp")})
    pid = r.json()["id"]
    files = {"files": ("r.txt", b"FR1", "text/plain")}
    client.post(f"/api/projects/{pid}/documents", files=files)
    client.post(f"/api/projects/{pid}/submit")
    tasks = client.get("/api/tasks", params={"project_id": pid}).json()
    t = tasks[0]
    r = client.patch(f"/api/tasks/{t['id']}", json={"status": "backlog"})
    assert r.status_code == 200 and r.json()["status"] == "backlog"
    r = client.patch(f"/api/tasks/{t['id']}", json={"status": "not-a-status"})
    assert r.status_code == 400
    r = client.patch(f"/api/tasks/{t['id']}", json={"priority": "high"})
    assert r.json()["priority"] == "high"


def test_sample_requirement_download(client):
    r = client.get("/api/sample-requirement")
    assert r.status_code == 200
    assert "attachment" in r.headers.get("content-disposition", "").lower()
    assert "sample-requirement.md" in r.headers.get("content-disposition", "")
    assert "Project Overview" in r.text
    assert "Acceptance Criteria" in r.text


def test_delete_project_removes_records_and_workspace(client, tmp_root):
    r = client.post("/api/projects", json={
        "name": "Delete Me", "target_directory": str(tmp_root / "del-target")})
    assert r.status_code == 201
    pid = r.json()["id"]
    ws = tmp_root / "del-target" / "delete-me"
    assert ws.exists()
    # upload doc so there are related rows
    files = {"files": ("req.md", b"# Req\nhello", "text/markdown")}
    assert client.post(f"/api/projects/{pid}/documents", files=files).status_code == 200
    client.post(f"/api/projects/{pid}/submit")

    r = client.delete(f"/api/projects/{pid}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["deleted"] is True and body["workspace_removed"] is True
    assert not ws.exists()
    assert client.get(f"/api/projects/{pid}").status_code == 404
    # related records gone (deletion event may remain as audit trail)
    assert client.get("/api/tasks", params={"project_id": pid}).json() == []
    remaining_activity = client.get("/api/activity", params={"project_id": pid}).json()
    assert all(e["type"] == "project.deleted" for e in remaining_activity)


def test_delete_project_rejects_running_execution(client, tmp_root):
    r = client.post("/api/projects", json={
        "name": "Busy", "target_directory": str(tmp_root / "busy-target")})
    pid = r.json()["id"]
    files = {"files": ("r.txt", b"FR1", "text/plain")}
    client.post(f"/api/projects/{pid}/documents", files=files)
    client.post(f"/api/projects/{pid}/submit")
    task = client.get("/api/tasks", params={"project_id": pid}).json()[0]
    from app.db import db_session
    from app.models import TaskExecution, new_id, now_ms
    with db_session() as db:
        db.add(TaskExecution(id=new_id("exe"), task_id=task["id"], status="running", locked_at=now_ms()))
        db.commit()
    r = client.delete(f"/api/projects/{pid}")
    assert r.status_code == 409
    assert "running" in r.json()["detail"].lower()


def test_submit_creates_requirement_registry(client, tmp_root):
    r = client.post("/api/projects", json={
        "name": "ReqReg", "target_directory": str(tmp_root / "reqreg-target")})
    assert r.status_code == 201
    pid = r.json()["id"]
    ws = tmp_root / "reqreg-target" / "reqreg"
    doc = ("# Requirements\n\n## Authentication\n- Users can sign up and log in.\n- Admins manage users.\n\n## Tasks\n- Create task with title and priority.\n- Filter tasks by status.\n\n## Non-functional\n- Passwords hashed; RBAC enforced.\n- Pages load within 2 seconds.\n")
    files = {"files": ("requirements.md", doc.encode(), "text/markdown")}
    assert client.post(f"/api/projects/{pid}/documents", files=files).status_code == 200
    r = client.post(f"/api/projects/{pid}/submit")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "requirements_created" in body
    assert body["requirements_created"] >= 4
    # list requirements
    rr = client.get(f"/api/projects/{pid}/requirements")
    assert rr.status_code == 200
    data = rr.json()
    assert data["count"] == body["requirements_created"]
    keys = [x["req_key"] for x in data["requirements"]]
    assert keys == sorted(keys) and keys[0] == "REQ-1"
    # coverage matrix
    cc = client.get(f"/api/projects/{pid}/requirements/coverage")
    assert cc.status_code == 200
    cov = cc.json()
    assert cov["total_requirements"] == body["requirements_created"]
    assert cov["coverage_pct"] == 0.0
    assert cov["total_coverage_links"] == body["requirements_created"]


def test_link_requirement_coverage_marks_covered(client, tmp_root, monkeypatch):
    from app.db import db_session
    from app.models import Requirement, RequirementCoverage, Task, TaskDeliverable, new_id
    from app.orchestrator.report import parse_task_report
    from app.orchestrator import service

    r = client.post("/api/projects", json={
        "name": "LinkCov", "target_directory": str(tmp_root / "linkcov-target")})
    assert r.status_code == 201
    pid = r.json()["id"]
    files = {"files": ("requirements.md", b"# Req\n- Users can sign up and log in.\n- Admins manage users.", "text/markdown")}
    client.post(f"/api/projects/{pid}/documents", files=files)
    client.post(f"/api/projects/{pid}/submit")

    with db_session() as db:
        task = Task(id=new_id("task"), project_id=pid, task_key="DEV-X",
                    title="do thing", status="in_progress")
        db.add(task)
        db.flush()
        dlv = TaskDeliverable(id=new_id("dlv"), task_id=task.id, project_id=pid,
                              summary="done", files_changed=["app.py"], test_results="pytest ok")
        db.add(dlv)
        db.commit()
        report = parse_task_report(
            "=== TASK REPORT ===\nTASK: DEV-X\nSTATUS: DONE\nFILES CHANGED:\n - app.py\n"
            "REQUIREMENTS COVERED:\n - REQ-1\nSUMMARY: done\nVERIFICATION:\n - command: pytest\n   result: ok\n"
            "KNOWN LIMITATIONS:\n - none\nOPEN QUESTIONS:\n - none\n=== END REPORT ===")
        assert report.requirements_covered == ["REQ-1"]
        service._link_requirement_coverage(db, task, report, dlv)
        db.commit()
        cov = db.query(RequirementCoverage).filter_by(project_id=pid).all()
        covered = [c for c in cov if c.status == "covered"]
        assert len(covered) == 1
        assert covered[0].task_id == task.id
        req = db.query(Requirement).filter_by(project_id=pid, req_key="REQ-1").first()
        assert req.status == "covered"
