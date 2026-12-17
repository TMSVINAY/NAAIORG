"""Phase 7.1 hardening tests: repository applicability, evidence authenticity, audit.

Uses temporary local Git repositories and the FastAPI TestClient.  No real
GitHub network call is made.
"""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

from app.audit.service import verify_audit_chain
from app.db import db_session
from app.evidence import validate_review_context
from app.models import (
    Agent,
    AuditLog,
    CompletionEvidence,
    Decision,
    GitHubActivity,
    Project,
    Requirement,
    RequirementCoverage,
    Task,
    TaskDeliverable,
    TaskExecution,
    new_id,
)

REPO_URL = "https://github.com/test-owner/phase71-repo.git"
FULL_NAME = "test-owner/phase71-repo"


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr}"
    return proc.stdout.strip()


def _write(repo: Path, rel: str, content: str) -> Path:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _cleanup(project_id: str) -> None:
    with db_session() as db:
        task_ids = [t.id for t in db.query(Task).filter_by(project_id=project_id).all()]
        if task_ids:
            db.query(TaskExecution).filter(TaskExecution.task_id.in_(task_ids)).delete(
                synchronize_session=False)
        for model in (CompletionEvidence, RequirementCoverage, Requirement, TaskDeliverable,
                      Task, GitHubActivity, Decision):
            if hasattr(model, "project_id"):
                db.query(model).filter_by(project_id=project_id).delete(synchronize_session=False)
        # These tests create temporary agents; remove them so the shared test
        # database keeps the seeded 15-agent catalogue for later tests.
        suffix = project_id[-6:]
        db.query(Agent).filter(Agent.agent_key.in_([
            f"p71-impl-{suffix}", f"p71w-impl-{suffix}", f"p71w-review-{suffix}",
        ])).delete(synchronize_session=False)
        project = db.query(Project).filter_by(id=project_id).first()
        if project is not None:
            db.delete(project)
        db.commit()


def _legacy_project(tmp_root: Path) -> str:
    suffix = uuid.uuid4().hex[:8]
    project_id = new_id("prj")
    workspace = tmp_root / f"p71-legacy-{suffix}"
    workspace.mkdir(parents=True, exist_ok=True)
    with db_session() as db:
        db.add(Project(id=project_id, name=f"P71 Legacy {suffix}", slug=f"p71-legacy-{suffix}",
                       status="analysis", workspace_path=str(workspace)))
        db.add(Agent(id=new_id("agt"), agent_key=f"p71-impl-{project_id[-6:]}",
                     name="Implementer", status="idle"))
        db.commit()
        agent = db.query(Agent).filter_by(agent_key=f"p71-impl-{project_id[-6:]}").one()
        task = Task(id=new_id("tsk"), project_id=project_id, task_key="ANL-1",
                    title="Analyze", status="completed", phase="analysis",
                    type="requirement", assigned_agent_id=agent.id)
        db.add(task)
        db.commit()
        db.add(TaskDeliverable(id=new_id("dlv"), task_id=task.id, project_id=project_id,
                               kind="other", title="ANL-1", files_changed=[],
                               summary="legacy analysis complete"))
        db.add(GitHubActivity(project_id=project_id, event_type="phase.started",
                              event_status="ok", branch_name="main", commit_sha="a" * 40,
                              details={"phase_number": 1, "phase_key": "analysis",
                                       "commit_sha": "a" * 40, "document_paths": []}))
        db.commit()
    return project_id


def _with_repo(project_id: str, *, missing: bool = True) -> None:
    with db_session() as db:
        project = db.query(Project).filter_by(id=project_id).one()
        project.github_repo_url = REPO_URL
        project.github_repo_owner = "test-owner"
        project.github_repo_name = "phase71-repo"
        project.github_working_branch = "main"
        if not missing:
            (Path(project.workspace_path) / "repo" / ".git").mkdir(parents=True, exist_ok=True)
        db.commit()


def _legacy_evidence(**overrides) -> dict:
    data = {
        "schema_version": 1,
        "requirement_coverage": {"status": "pass", "details": "legacy covered"},
        "architecture_consistency": {"status": "pass"},
        "api_schema_consistency": {"status": "pass"},
        "test_report": {"status": "pass", "command": "pytest -q", "output": "3 passed", "exit_code": 0},
        "security_findings": {"status": "pass", "severity": "none", "findings": []},
        "independent_code_review": {"verdict": "approved", "reviewer": "review-agent", "status": "pass"},
        "documentation_completeness": {"status": "pass"},
        "deployment_package_verification": {"status": "pass"},
        "docker_compose_verification": {"status": "pass"},
        "residual_known_limitations": [],
    }
    data.update(overrides)
    return data


def _setup_repo_project(tmp_root: Path) -> tuple[str, Path, str, dict]:
    suffix = uuid.uuid4().hex[:8]
    project_id = new_id("prj")
    workspace = tmp_root / f"p71-{suffix}"
    repo = workspace / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "P71")
    _git(repo, "config", "user.email", "p71@test.local")
    _git(repo, "remote", "add", "origin", REPO_URL)
    _write(repo, "README.md", "# P71\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")
    with db_session() as db:
        db.add(Project(id=project_id, name=f"P71 {suffix}", slug=f"p71-{suffix}",
                       status="analysis", workspace_path=str(workspace),
                       github_repo_url=REPO_URL, github_repo_owner="test-owner",
                       github_repo_name="phase71-repo", github_default_branch="main",
                       github_working_branch="main", github_connection_status="verified"))
        db.add(Agent(id=new_id("agt"), agent_key=f"p71w-impl-{project_id[-6:]}",
                     name="Implementer", status="idle"))
        db.add(Agent(id=new_id("agt"), agent_key=f"p71w-review-{project_id[-6:]}",
                     name="Reviewer", status="idle"))
        db.commit()
        impl = db.query(Agent).filter_by(agent_key=f"p71w-impl-{project_id[-6:]}").one()
        reviewer = db.query(Agent).filter_by(agent_key=f"p71w-review-{project_id[-6:]}").one()
        task = Task(id=new_id("tsk"), project_id=project_id, task_key="ANL-1",
                    title="Analyze", status="completed", phase="analysis",
                    type="requirement", assigned_agent_id=impl.id)
        db.add(task)
        db.commit()
        db.add(TaskDeliverable(id=new_id("dlv"), task_id=task.id, project_id=project_id,
                               kind="other", title="ANL-1",
                               files_changed=["requirements/srs.md"], summary="done"))
        impl_exe = TaskExecution(id=new_id("exe"), task_id=task.id, agent_id=impl.id,
                                 status="succeeded", state="completed")
        review_exe = TaskExecution(id=new_id("exe"), task_id=task.id, agent_id=reviewer.id,
                                   status="succeeded", state="completed")
        db.add(impl_exe)
        db.add(review_exe)
        db.add(GitHubActivity(project_id=project_id, event_type="phase.started",
                              event_status="ok", branch_name="main", commit_sha=base_sha,
                              details={"phase_number": 1, "phase_key": "analysis",
                                       "commit_sha": base_sha, "branch": "main",
                                       "document_paths": []}))
        db.commit()
        meta = {
            "impl_agent_key": impl.agent_key,
            "reviewer": reviewer.agent_key,
            "impl_execution_id": impl_exe.id,
            "review_execution_id": review_exe.id,
        }
    return project_id, repo, base_sha, meta


def _evidence(base_sha: str, meta: dict, **overrides) -> dict:
    data = {
        "schema_version": 1,
        "requirement_coverage": {"status": "pass", "details": "covered"},
        "architecture_consistency": {"status": "pass"},
        "api_schema_consistency": {"status": "pass"},
        "test_report": {
            "status": "pass", "command": "pytest -q", "output": "12 passed", "exit_code": 0,
            "execution_id": meta["impl_execution_id"], "commit_sha": base_sha,
            "passed": 12, "failed": 0, "executed_at": 1700000000000,
        },
        "security_findings": {"status": "pass", "severity": "none", "findings": [],
                              "verification": "reviewed_report"},
        "independent_code_review": {
            "verdict": "approved", "reviewer": meta["reviewer"], "status": "pass",
            "execution_id": meta["review_execution_id"], "commit_sha": base_sha,
        },
        "documentation_completeness": {"status": "pass"},
        "deployment_package_verification": {"status": "pass"},
        "docker_compose_verification": {"status": "pass"},
        "residual_known_limitations": [],
        "repository": {
            "repository": FULL_NAME, "branch": "main",
            "commit_sha": base_sha, "files": ["requirements/srs.md"],
        },
    }
    data.update(overrides)
    return data


def test_github_configured_missing_checkout_blocks_completion_and_audits(client, tmp_root):
    project_id = _legacy_project(tmp_root)
    try:
        _with_repo(project_id, missing=True)
        ev = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _legacy_evidence()})
        assert ev.status_code == 201 and ev.json()["valid"] is True

        gates = client.get(f"/api/projects/{project_id}/phases/1/quality-gates").json()
        gate = {g["key"]: g for g in gates["gates"]}["repository_verification"]
        assert gates["ok"] is False
        assert gate["status"] == "fail"
        assert gate["applicable"] is True
        assert gate["repository_status"] == "blocked"
        assert gate["blocked"] is True
        assert "blocked" in gate["details"].lower()

        snapshot = client.get(f"/api/projects/{project_id}/repository/verification").json()
        assert snapshot["status"] == "blocked"
        assert snapshot["completion_eligible"] is False
        # Repeated polling must not create duplicate audit rows.
        client.get(f"/api/projects/{project_id}/repository/verification")

        blocked = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert blocked.status_code == 409
        assert "repository_verification" in blocked.json()["detail"]
        assert "blocked" in blocked.json()["detail"].lower()
        assert client.post(f"/api/projects/{project_id}/phases/1/complete").status_code == 409

        with db_session() as db:
            rows = (db.query(AuditLog)
                    .filter(AuditLog.entity_id == project_id,
                            AuditLog.action == "repository.verification_blocked")
                    .order_by(AuditLog.seq.asc())
                    .all())
            # One record for the read poll (deduped) and one for the blocked
            # completion attempt (repeated attempt deduped, no third row).
            assert len(rows) == 2
            assert any("phase.completion_blocked_by_repository" in (r.after or {}).get("events", [])
                       for r in rows)
            after = rows[0].after
            assert after["verification_status"] == "blocked"
            assert after["phase_number"] == 1
            assert after["project_id"] == project_id
            assert "token" not in str(after).lower()
            blocked_rows = (db.query(AuditLog)
                            .filter(AuditLog.entity_id == project_id,
                                    AuditLog.action == "phase.completion_blocked")
                            .all())
            assert blocked_rows and blocked_rows[-1].after["blocked_by_repository"] is True
            assert verify_audit_chain(db)["ok"] is True
    finally:
        _cleanup(project_id)


def test_github_configured_inaccessible_repository_blocks_completion(client, tmp_root):
    project_id = _legacy_project(tmp_root)
    try:
        _with_repo(project_id, missing=False)  # .git dir exists but is not usable
        assert client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _legacy_evidence()}).json()["valid"] is True
        snapshot = client.get(f"/api/projects/{project_id}/repository/verification").json()
        assert snapshot["repository"]["status"] == "blocked"
        blocked = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert blocked.status_code == 409
        assert "repository_verification" in blocked.json()["detail"]
    finally:
        _cleanup(project_id)


def test_legacy_project_without_repository_keeps_compatibility(client, tmp_root):
    project_id = _legacy_project(tmp_root)
    try:
        assert client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _legacy_evidence()}).json()["valid"] is True
        gates = client.get(f"/api/projects/{project_id}/phases/1/quality-gates").json()
        gate = {g["key"]: g for g in gates["gates"]}["repository_verification"]
        assert gate["status"] == "not_applicable"
        assert gate["applicable"] is False
        assert "verified" not in gate["details"].lower()
        assert gates["ok"] is True
        done = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert done.status_code == 200, done.text
        assert done.json()["next_action"] == "start_next_phase_manually"
        snapshot = client.get(
            f"/api/projects/{project_id}/repository/verification?phase_number=1"
        ).json()
        assert snapshot["completion_eligible"] is True
        assert snapshot["repository"]["status"] == "pending"
    finally:
        _cleanup(project_id)


def test_legacy_project_with_repository_added_later_is_subject_to_verification(client, tmp_root):
    project_id = _legacy_project(tmp_root)
    try:
        with db_session() as db:
            assert db.query(Project).filter_by(id=project_id).one().github_repo_url is None
        _with_repo(project_id, missing=True)
        assert client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _legacy_evidence()}).json()["valid"] is True
        gates = client.get(f"/api/projects/{project_id}/phases/1/quality-gates").json()
        gate = {g["key"]: g for g in gates["gates"]}["repository_verification"]
        assert gate["applicable"] is True
        assert gate["status"] == "fail"
        assert gate["repository_status"] == "blocked"
        blocked = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert blocked.status_code == 409
        assert "repository_verification" in blocked.json()["detail"]
    finally:
        _cleanup(project_id)


def test_repository_success_requires_all_other_mandatory_gates(client, tmp_root):
    project_id, repo, base_sha, meta = _setup_repo_project(tmp_root)
    try:
        _write(repo, "requirements/srs.md", "# SRS\nContent\n")
        risky = _evidence(base_sha, meta)
        risky["security_findings"] = {
            "status": "pass", "severity": "high", "verification": "reviewed_report",
            "findings": [{"title": "Open issue", "severity": "high", "status": "open"}],
        }
        ev = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": risky})
        assert ev.json()["valid"] is True, ev.json()
        gates = client.get(f"/api/projects/{project_id}/phases/1/quality-gates").json()
        by_key = {g["key"]: g for g in gates["gates"]}
        assert by_key["repository_verification"]["status"] == "pass"
        assert by_key["security"]["status"] == "fail"
        blocked = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert blocked.status_code == 409
        detail = blocked.json()["detail"].lower()
        assert "security" in detail and "repository_verification" not in detail

        risky["security_findings"]["findings"][0]["status"] = "resolved"
        assert client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": risky}).json()["valid"] is True
        done = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert done.status_code == 200, done.text
        assert done.json()["repository_verification"]["status"] == "verified"
        assert done.json()["next_action"] == "start_next_phase_manually"
        with db_session() as db:
            permitted = (db.query(AuditLog)
                         .filter(AuditLog.entity_id == project_id,
                                 AuditLog.action == "phase.completion_permitted")
                         .all())
            assert permitted
            assert permitted[-1].after["repository_status"] == "verified"
            assert verify_audit_chain(db)["ok"] is True
        snapshot = client.get(f"/api/projects/{project_id}/repository/verification").json()
        levels = snapshot["verification_levels"]
        assert levels["repository_evidence"] == "verified"
        assert levels["requirement_acceptance"] == "not_proven_by_repository"
    finally:
        _cleanup(project_id)


def test_evidence_authenticity_rejects_spoofed_reviewer_and_stale_review(client, tmp_root):
    project_id, repo, base_sha, meta = _setup_repo_project(tmp_root)
    try:
        _write(repo, "requirements/srs.md", "# SRS\nContent\n")
        spoof = _evidence(base_sha, meta)
        spoof["independent_code_review"]["execution_id"] = meta["impl_execution_id"]
        resp = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": spoof})
        assert resp.json()["valid"] is False
        assert any("does not match the agent execution" in e
                   for e in resp.json()["validation_errors"])

        self_review = _evidence(base_sha, meta)
        self_review["independent_code_review"]["reviewer"] = meta["impl_agent_key"]
        resp = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": self_review})
        assert resp.json()["valid"] is False
        assert any("implementer" in e or "self-approval" in e
                   for e in resp.json()["validation_errors"])

        stale = _evidence(base_sha, meta)
        stale["independent_code_review"]["commit_sha"] = "c" * 40
        resp = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": stale})
        assert resp.json()["valid"] is False
        assert any("stale review evidence" in e for e in resp.json()["validation_errors"])

        with db_session() as db:
            problems = validate_review_context(
                db, project_id, "analysis",
                {"verdict": "approved", "reviewer": "someone-else"},
                implementers=[meta["impl_agent_key"]],
                trusted_identity={"kind": "agent", "agent_key": meta["impl_agent_key"]},
                repository_state={"configured": True, "checkout_exists": True,
                                  "head_sha": base_sha, "pinned_commit_sha": base_sha},
            )
            assert any("authenticated agent context" in p for p in problems)
            assert any("self-approval" in p for p in problems)
    finally:
        _cleanup(project_id)


def test_evidence_authenticity_rejects_fabricated_tests_and_security_assertions(client, tmp_root):
    project_id, repo, base_sha, meta = _setup_repo_project(tmp_root)
    try:
        _write(repo, "requirements/srs.md", "# SRS\nContent\n")
        base = _evidence(base_sha, meta)

        fabricated = _evidence(base_sha, meta)
        fabricated["test_report"] = {
            "status": "pass", "command": "pytest -q", "output": "12 passed", "exit_code": 0,
            "execution_id": "exe_does_not_exist", "commit_sha": base_sha,
            "passed": 12, "failed": 0,
        }
        resp = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": fabricated})
        assert resp.json()["valid"] is False
        assert any("execution reference not found" in e for e in resp.json()["validation_errors"])

        contradict = _evidence(base_sha, meta)
        contradict["test_report"] = {
            "status": "pass", "command": "pytest -q", "output": "10 passed, 2 failed",
            "exit_code": 0, "execution_id": meta["impl_execution_id"],
            "commit_sha": base_sha, "passed": 10, "failed": 2,
        }
        resp = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": contradict})
        assert resp.json()["valid"] is False
        assert any("failed tests" in e for e in resp.json()["validation_errors"])

        with db_session() as db:
            task = db.query(Task).filter_by(project_id=project_id).one()
            failed_exe = TaskExecution(id=new_id("exe"), task_id=task.id, status="failed")
            db.add(failed_exe)
            db.commit()
            failed_exe_id = failed_exe.id
        failed_exec = _evidence(base_sha, meta)
        failed_exec["test_report"] = {
            "status": "pass", "command": "pytest -q", "output": "12 passed", "exit_code": 0,
            "execution_id": failed_exe_id, "commit_sha": base_sha, "passed": 12, "failed": 0,
        }
        resp = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": failed_exec})
        assert resp.json()["valid"] is False
        assert any("not a successful execution" in e for e in resp.json()["validation_errors"])

        wrong_commit = _evidence(base_sha, meta)
        wrong_commit["test_report"]["commit_sha"] = "d" * 40
        resp = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": wrong_commit})
        assert resp.json()["valid"] is False
        assert any("test_report.commit_sha does not match" in e
                   for e in resp.json()["validation_errors"])

        asserted = _evidence(base_sha, meta)
        asserted["security_findings"] = {
            "status": "pass", "severity": "none", "findings": [], "verification": "assertion",
        }
        resp = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": asserted})
        assert resp.json()["valid"] is False
        assert any("unverified agent assertion" in e for e in resp.json()["validation_errors"])

        mismatched = _evidence(base_sha, meta, project_id="prj_other", phase_number=3,
                               phase_key="development")
        resp = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": mismatched})
        errors = resp.json()["validation_errors"]
        assert any("project_id does not match" in e for e in errors)
        assert any("phase_number does not match" in e for e in errors)
        assert any("phase_key does not match" in e for e in errors)

        # Unmodified valid evidence still validates (control).
        resp = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": base})
        assert resp.json()["valid"] is True, resp.json()
    finally:
        _cleanup(project_id)
