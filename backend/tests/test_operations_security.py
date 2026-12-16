"""Operations, security, evidence and observability tests."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.audit.service import audit, export_audit_anchor, verify_audit_anchor
from app.db import db_session
from app.evidence import REQUIRED_SECTIONS, validate_evidence
from app.governance import secrets as secret_service
from app.governance.budgets import get_budgets, set_budgets
from app.models import (
    Agent,
    AuditLog,
    GitHubActivity,
    Project,
    Secret,
    Setting,
    Task,
    TaskDeliverable,
    TaskExecution,
    new_id,
    now_ms,
)


def _valid_evidence() -> dict:
    return {
        "schema_version": 1,
        "requirement_coverage": {"status": "pass", "details": "REQ-1 covered", "refs": ["REQ-1"]},
        "architecture_consistency": {"status": "pass", "details": "matches architecture"},
        "api_schema_consistency": {"status": "pass", "details": "OpenAPI matches handlers"},
        "test_report": {"status": "pass", "command": "pytest -q", "output": "280 passed", "exit_code": 0},
        "security_findings": {"status": "pass", "severity": "none", "findings": []},
        "independent_code_review": {"verdict": "approved", "reviewer": "review-agent", "status": "pass"},
        "documentation_completeness": {"status": "pass", "details": "README and operations docs updated"},
        "deployment_package_verification": {"status": "pass", "details": "compose package verified"},
        "docker_compose_verification": {"status": "pass", "details": "docker compose up healthy"},
        "residual_known_limitations": ["No real OpenCode execution in unit tests"],
    }


def _delete_project_tree(db, project_id: str) -> None:
    for model in (TaskDeliverable, TaskExecution, Task, GitHubActivity):
        if hasattr(model, "project_id"):
            db.query(model).filter_by(project_id=project_id).delete(synchronize_session=False)
    project = db.query(Project).filter_by(id=project_id).first()
    if project is not None:
        db.delete(project)
    db.commit()


def test_audit_anchor_detects_database_tampering_and_allows_later_valid_appends(client):
    with db_session() as db:
        row = audit(db, "test.anchor_row", actor_type="system", actor_id="pytest",
                    entity_type="test", entity_id="anchor", after={"value": "original"})
        row_id = row.id
        assert verify_audit_anchor(db)["present"] is False  # no anchor exported yet

    exported = client.post("/api/governance/audit/anchor")
    assert exported.status_code == 200, exported.text
    anchor = exported.json()
    assert anchor["ok"] is True and anchor["seq"] >= 1
    assert Path(anchor["anchor_path"]).is_file()

    checked = client.get("/api/governance/audit/verify")
    assert checked.status_code == 200
    body = checked.json()
    assert body["ok"] is True and body["anchor"]["ok"] is True

    with db_session() as db:
        row = db.query(AuditLog).filter_by(id=row_id).one()
        original = row.after
        row.after = {"value": "tampered"}
        db.commit()
    tampered = client.get("/api/governance/audit/verify").json()
    assert tampered["ok"] is False and tampered["anchor"]["ok"] is False

    with db_session() as db:
        row = db.query(AuditLog).filter_by(id=row_id).one()
        row.after = original
        db.commit()
        audit(db, "test.anchor_later", actor_type="system", actor_id="pytest")
    after_append = client.get("/api/governance/audit/verify").json()
    assert after_append["ok"] is True and after_append["anchor"]["ok"] is True


def test_secret_rotation_re_encrypts_secrets_and_git_credentials(client):
    suffix = uuid.uuid4().hex[:8]
    secret_name = f"pytest-rotate-{suffix}"
    plain_a, plain_b = "rotate-value-a", "rotate-value-b"
    assert client.post("/api/governance/secrets", json={"name": secret_name, "value": plain_a}).status_code == 200
    second_name = f"pytest-rotate-second-{suffix}"
    assert client.post("/api/governance/secrets", json={"name": second_name, "value": plain_b}).status_code == 200

    cred = client.post("/api/git/credentials", json={
        "name": f"rotate-cred-{suffix}", "token": "git-token-secret",
        "repository_url": "https://github.com/example/repo",
    })
    assert cred.status_code == 201, cred.text
    cred_id = cred.json()["id"]
    with db_session() as db:
        before = db.query(Secret).filter_by(name=secret_name).one().ciphertext
        before_version = db.query(Secret).filter_by(name=secret_name).one().key_version

    rotated = client.post("/api/governance/secrets/rotate-key")
    assert rotated.status_code == 200, rotated.text
    result = rotated.json()
    assert result["rotated_secrets"] >= 2
    assert result["rotated_git_credentials"] >= 1
    assert Path(result["key_backup_path"]).is_file()

    with db_session() as db:
        row = db.query(Secret).filter_by(name=secret_name).one()
        assert row.ciphertext != before
        assert row.key_version == before_version + 1

    assert client.post(f"/api/governance/secrets/{secret_name}/reveal").json()["value"] == plain_a
    assert client.post(f"/api/governance/secrets/{second_name}/reveal").json()["value"] == plain_b
    # A new secret written after rotation decrypts with the active key.
    third_name = f"pytest-rotate-third-{suffix}"
    assert client.post("/api/governance/secrets", json={"name": third_name, "value": "after-rotation"}).status_code == 200
    assert client.post(f"/api/governance/secrets/{third_name}/reveal").json()["value"] == "after-rotation"

    for name in (secret_name, second_name, third_name):
        assert client.delete(f"/api/governance/secrets/{name}").status_code == 200
    assert client.delete(f"/api/git/credentials/{cred_id}").status_code == 200


def test_backup_restore_drill_and_scheduled_due_logic(client):
    created = client.post("/api/governance/backups", json={"label": "drill test"})
    assert created.status_code == 200, created.text
    backup_id = created.json()["id"]
    drilled = client.post(f"/api/governance/backups/{backup_id}/drill")
    assert drilled.status_code == 200, drilled.text
    body = drilled.json()
    assert body["ok"] is True and body["live_database_touched"] is False
    assert "users" in body["row_counts"]

    from app.governance.backup import run_scheduled_backup_if_due
    actor = f"scheduler-test-{uuid.uuid4().hex[:8]}"
    with db_session() as db:
        first = run_scheduled_backup_if_due(db, interval_s=3600, actor=actor)
        second = run_scheduled_backup_if_due(db, interval_s=3600, actor=actor)
        assert first is not None and second is None
        path = Path(first.path)
        manifest = Path(first.manifest_path) if first.manifest_path else None
        db.delete(first)
        db.commit()
    for item in (path, manifest):
        if item is not None and item.exists():
            item.unlink()


def test_request_and_trace_headers_and_health_indicators(client, anon):
    response = client.get("/api/health/details", headers={"x-request-id": "req_test_123"})
    assert response.status_code == 200
    assert response.headers.get("x-request-id") == "req_test_123"
    assert response.headers.get("x-trace-id")
    body = response.json()
    assert body["database"]["status"] == "ok"
    assert body["github"]["status"] == "stored"
    assert body["backups"]["count"] >= 1
    # Health details are public and contain no credentials.
    public = anon.get("/api/health/details")
    assert public.status_code == 200
    assert "password" not in public.text.lower() and "token" not in public.text.lower()


def test_ceo_global_session_revocation(client, anon):
    email = f"revoke-{uuid.uuid4().hex[:8]}@test.local"
    password = "revoke-password-123"
    assert client.post("/api/auth/users", json={
        "email": email, "password": password, "role": "auditor",
    }).status_code == 200
    auditor = TestClient(client.app)
    assert auditor.post("/api/auth/login", json={"email": email, "password": password}).status_code == 200
    assert auditor.get("/api/auth/me").status_code == 200
    assert anon.post("/api/auth/sessions/revoke-all", json={}).status_code == 401
    assert auditor.post("/api/auth/sessions/revoke-all", json={}).status_code == 403
    revoked = client.post("/api/auth/sessions/revoke-all", json={})
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["sessions_revoked"] >= 1
    assert auditor.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me").status_code == 200


def test_evidence_validation_and_phase_gate(client, tmp_root):
    valid = _valid_evidence()
    assert validate_evidence(valid) == []
    invalid = {k: v for k, v in valid.items() if k != "test_report"}
    assert any("test_report" in error for error in validate_evidence(invalid))
    assert all(section in valid for section in REQUIRED_SECTIONS)

    r = client.post("/api/projects", json={
        "name": f"Evidence {uuid.uuid4().hex[:8]}",
        "target_directory": str(tmp_root / f"evidence-{uuid.uuid4().hex[:8]}"),
    })
    assert r.status_code == 201, r.text
    project_id = r.json()["id"]
    try:
        bad = client.post(f"/api/projects/{project_id}/evidence", json={"phase_number": 1, "payload": invalid})
        assert bad.status_code == 201
        assert bad.json()["valid"] is False and bad.json()["validation_errors"]
        good = client.post(f"/api/projects/{project_id}/evidence", json={"phase_number": 1, "payload": valid})
        assert good.status_code == 201 and good.json()["valid"] is True
        listed = client.get(f"/api/projects/{project_id}/evidence")
        assert listed.status_code == 200
        assert any(item["valid"] for item in listed.json())
    finally:
        with db_session() as db:
            _delete_project_tree(db, project_id)

    # A manually started phase cannot complete without valid evidence.
    phase_project_id = new_id("prj")
    with db_session() as db:
        db.add(Project(id=phase_project_id, name="Gate", slug=new_id("gate"),
                       status="analysis", workspace_path=str(tmp_root / "gate")))
        db.commit()
        db.add(GitHubActivity(project_id=phase_project_id, event_type="phase.started",
                              event_status="ok", branch_name="main", commit_sha="a" * 40,
                              details={"phase_number": 1, "phase_key": "analysis",
                                       "commit_sha": "a" * 40, "document_paths": []}))
        db.commit()
    try:
        blocked = client.post(f"/api/projects/{phase_project_id}/phases/1/complete")
        assert blocked.status_code == 409
        assert "evidence" in blocked.json()["detail"].lower()
        assert client.post(f"/api/projects/{phase_project_id}/evidence",
                           json={"phase_number": 1, "payload": valid}).json()["valid"] is True
        passed_gate = client.post(f"/api/projects/{phase_project_id}/phases/1/complete")
        assert passed_gate.status_code == 400
        assert "no tasks" in passed_gate.json()["detail"].lower()
    finally:
        with db_session() as db:
            _delete_project_tree(db, phase_project_id)


def test_budget_configuration_warning_and_stop(client):
    previous = None
    with db_session() as db:
        row = db.get(Setting, "budgets")
        previous = dict(row.value) if row is not None else None
    suffix = uuid.uuid4().hex[:8]
    project_id, task_id, agent_id = new_id("prj"), new_id("tsk"), new_id("agt")
    with db_session() as db:
        db.add(Project(id=project_id, name="Budget", slug=f"budget-{suffix}"))
        db.add(Agent(id=agent_id, agent_key=f"budget-agent-{suffix}", name="Budget Agent"))
        db.add(Task(id=task_id, project_id=project_id, task_key="BUD-1", title="budget",
                    phase="development", type="development", status="completed"))
        db.add(TaskExecution(id=new_id("exe"), task_id=task_id, agent_id=agent_id,
                             status="succeeded", state="completed", cost_usd=9.0,
                             tokens_in=60, tokens_out=30))
        db.commit()
    try:
        configured = {
            "warn_ratio": 0.8,
            "project": {project_id: {"max_cost_usd": 10.0, "max_tokens": 200}},
            "phase": {"development": {"max_executions": 5}},
            "agent": {f"budget-agent-{suffix}": {"max_cost_usd": 100.0}},
            "task": {task_id: {"max_executions": 2}},
        }
        assert client.put("/api/governance/budgets", json={"value": configured}).status_code == 200
        assert client.get("/api/governance/budgets").json()["project"][project_id]["max_cost_usd"] == 10.0
        status = client.get(f"/api/projects/{project_id}/budget-status").json()
        assert status["status"] == "warning"
        assert any(w["limit"] == "max_cost_usd" for w in status["warnings"])

        with db_session() as db:
            set_budgets(db, {
                **configured,
                "project": {project_id: {"max_cost_usd": 8.0}},
            }, updated_by="pytest")
        stopped = client.get(f"/api/projects/{project_id}/budget-status").json()
        assert stopped["status"] == "stop"
        assert any(b["limit"] == "max_cost_usd" for b in stopped["breaches"])
        assert client.put("/api/governance/budgets", json={"value": {"warn_ratio": 2}}).status_code == 400
    finally:
        with db_session() as db:
            if previous is None:
                row = db.get(Setting, "budgets")
                if row is not None:
                    db.delete(row)
            else:
                set_budgets(db, previous, updated_by="pytest")
            db.query(TaskExecution).filter_by(task_id=task_id).delete(synchronize_session=False)
            db.query(Task).filter_by(id=task_id).delete(synchronize_session=False)
            db.query(Project).filter_by(id=project_id).delete(synchronize_session=False)
            db.query(Agent).filter_by(id=agent_id).delete(synchronize_session=False)
            db.commit()
