"""Repository-first completion tests (Phase 7).

Uses real temporary local Git repositories for deterministic Git evidence and
the FastAPI TestClient for API/authorization behaviour.  No real GitHub
network call or OpenCode execution is involved.
"""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

from app.db import db_session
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
from app.repository import (
    git_change_summary,
    repository_identity,
    repository_verification,
    verify_reported_changes,
)

REPO_URL = "https://github.com/test-owner/phase7-repo.git"
FULL_NAME = "test-owner/phase7-repo"


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, text=True, timeout=30
    )
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr}"
    return proc.stdout.strip()


def _evidence(base_sha: str, *, repository: dict | None = None,
              execution_id: str | None = None,
              review_execution_id: str | None = None,
              review: dict | None = None,
              test_report: dict | None = None) -> dict:
    data = {
        "schema_version": 1,
        "requirement_coverage": {"status": "pass", "details": "covered"},
        "architecture_consistency": {"status": "pass"},
        "api_schema_consistency": {"status": "pass"},
        "test_report": test_report if test_report is not None else {
            "status": "pass", "command": "pytest -q", "output": "12 passed", "exit_code": 0,
            "execution_id": execution_id, "commit_sha": base_sha,
            "passed": 12, "failed": 0, "executed_at": 1700000000000,
        },
        "security_findings": {"status": "pass", "severity": "none", "findings": [],
                              "verification": "reviewed_report"},
        "independent_code_review": review if review is not None else {
            "verdict": "approved", "reviewer": "review-agent", "status": "pass",
            "execution_id": review_execution_id, "commit_sha": base_sha,
        },
        "documentation_completeness": {"status": "pass"},
        "deployment_package_verification": {"status": "pass"},
        "docker_compose_verification": {"status": "pass"},
        "residual_known_limitations": [],
        "repository": repository if repository is not None else {
            "repository": FULL_NAME,
            "branch": "main",
            "commit_sha": base_sha,
            "files": ["requirements/srs.md"],
        },
    }
    return data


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
        # Temporary test agents must not leak into later org API count tests
        # that share this session-scoped test database.
        suffix = project_id[-6:]
        db.query(Agent).filter(Agent.agent_key.in_([f"impl-{suffix}", "review-agent"])).delete(
            synchronize_session=False)
        project = db.query(Project).filter_by(id=project_id).first()
        if project is not None:
            db.delete(project)
        db.commit()


def _setup_repo_project(tmp_root: Path, *, files: dict[str, str] | None = None,
                        task_files: list[str] | None = None,
                        task_summary: str = "done",
                        phase: int = 1, phase_key: str = "analysis") -> tuple[str, Path, str, dict]:
    """Create a project with a real local Git checkout pinned at its base commit."""
    suffix = uuid.uuid4().hex[:8]
    project_id = new_id("prj")
    workspace = tmp_root / f"phase7-{suffix}"
    repo = workspace / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Phase Seven")
    _git(repo, "config", "user.email", "phase7@test.local")
    _git(repo, "remote", "add", "origin", REPO_URL)
    base_files = files if files is not None else {"README.md": "# Phase 7\n", "docs/spec.md": "Spec\n"}
    for rel, content in base_files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base commit")
    base_sha = _git(repo, "rev-parse", "HEAD")

    with db_session() as db:
        db.add(Project(
            id=project_id, name=f"Phase7 {suffix}", slug=f"phase7-{suffix}",
            status=phase_key, workspace_path=str(workspace),
            github_repo_url=REPO_URL, github_repo_owner="test-owner",
            github_repo_name="phase7-repo", github_default_branch="main",
            github_working_branch="main", github_connection_status="verified",
        ))
        db.add(Agent(id=new_id("agt"), agent_key=f"impl-{project_id[-6:]}",
                     name="Implementer", status="idle"))
        reviewer = db.query(Agent).filter_by(agent_key="review-agent").first()
        if reviewer is None:
            reviewer = Agent(id=new_id("agt"), agent_key="review-agent",
                             name="Reviewer", status="idle")
            db.add(reviewer)
        db.commit()
        agent = db.query(Agent).filter_by(agent_key=f"impl-{project_id[-6:]}").one()
        reviewer = db.query(Agent).filter_by(agent_key="review-agent").one()
        task = Task(id=new_id("tsk"), project_id=project_id, task_key="ANL-1",
                    title="Analyze", status="completed", phase=phase_key,
                    type="requirement", assigned_agent_id=agent.id)
        db.add(task)
        db.commit()
        db.add(TaskDeliverable(
            id=new_id("dlv"), task_id=task.id, project_id=project_id,
            kind="other", title="ANL-1",
            files_changed=task_files if task_files is not None else ["requirements/srs.md"],
            summary=task_summary,
        ))
        impl_exe = TaskExecution(id=new_id("exe"), task_id=task.id, agent_id=agent.id,
                                 status="succeeded", state="completed")
        review_exe = TaskExecution(id=new_id("exe"), task_id=task.id, agent_id=reviewer.id,
                                   status="succeeded", state="completed")
        db.add(impl_exe)
        db.add(review_exe)
        db.add(GitHubActivity(
            project_id=project_id, event_type="phase.started", event_status="ok",
            branch_name="main", commit_sha=base_sha,
            details={"phase_number": phase, "phase_key": phase_key,
                     "commit_sha": base_sha, "branch": "main", "document_paths": []},
        ))
        db.commit()
    return project_id, repo, base_sha, {
        "agent_key": agent.agent_key,
        "impl_execution_id": impl_exe.id,
        "review_execution_id": review_exe.id,
    }


def _write(repo: Path, rel: str, content: str) -> Path:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_repository_identity_verified_blocked_wrong_branch_and_stale(client, tmp_root, anon):
    project_id, repo, base_sha, _meta = _setup_repo_project(tmp_root)
    try:
        with db_session() as db:
            project = db.query(Project).filter_by(id=project_id).one()
            ident = repository_identity(db, project)
            assert ident["status"] == "verified"
            assert ident["head_sha"] == base_sha
            assert ident["current_branch"] == "main"
            assert ident["stale"] is False
            assert ident["full_name"] == FULL_NAME

        # Read-only verification endpoint returns real state and needs auth.
        assert anon.get(f"/api/projects/{project_id}/repository/verification").status_code == 401
        resp = client.get(f"/api/projects/{project_id}/repository/verification")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "verified"
        assert body["repository"]["head_sha"] == base_sha
        assert body["repository"]["pinned_commit_sha"] == base_sha
        assert body["phase_number"] == 1

        # Moving the branch HEAD after the phase pin makes context stale.
        _write(repo, "new_commit.txt", "moved\n")
        _git(repo, "add", "new_commit.txt")
        _git(repo, "commit", "-m", "advance branch")
        with db_session() as db:
            project = db.query(Project).filter_by(id=project_id).one()
            stale = repository_identity(db, project)
            assert stale["stale"] is True
            assert stale["status"] == "stale"
            assert any("pinned base commit" in r for r in stale["reasons"])

        # Wrong repository identity is rejected (failed, not verified).
        with db_session() as db:
            project = db.query(Project).filter_by(id=project_id).one()
            project.github_repo_owner = "other-owner"
            project.github_repo_name = "other-repo"
            db.commit()
            wrong = repository_identity(db, project)
            assert wrong["status"] in ("failed", "stale")
            assert any("does not match configured repository" in r for r in wrong["reasons"])

        # Missing checkout is blocked, not verified.
        with db_session() as db:
            project = db.query(Project).filter_by(id=project_id).one()
            project.github_repo_owner = "test-owner"
            project.github_repo_name = "phase7-repo"
            project.workspace_path = str(tmp_root / "missing-workspace")
            db.commit()
            blocked = repository_identity(db, project)
            assert blocked["status"] == "blocked"
            assert blocked["checkout_exists"] is False
    finally:
        _cleanup(project_id)


def test_wrong_branch_is_detected(tmp_root):
    project_id, repo, _, _meta = _setup_repo_project(tmp_root)
    try:
        _git(repo, "checkout", "-b", "feature/other")
        with db_session() as db:
            project = db.query(Project).filter_by(id=project_id).one()
            ident = repository_identity(db, project)
            assert ident["stale"] is True
            assert any("differs from configured branch" in r for r in ident["reasons"])
    finally:
        _cleanup(project_id)


def test_git_changes_added_modified_deleted_and_scope(tmp_root):
    project_id, repo, base_sha, _meta = _setup_repo_project(
        tmp_root,
        files={"a.txt": "a\n", "b.txt": "b\n", "backend/app.py": "print('ok')\n"},
        task_files=["a.txt", "backend/app.py"],
    )
    try:
        _write(repo, "new.txt", "added\n")
        _write(repo, "a.txt", "modified\n")
        (repo / "b.txt").unlink()
        _write(repo, "backend/app.py", "print('changed')\n")

        summary = git_change_summary(repo, base_sha=base_sha)
        assert summary["available"] is True
        assert "new.txt" in summary["added"] or "new.txt" in summary["untracked"]
        assert "a.txt" in summary["modified"]
        assert "b.txt" in summary["deleted"]
        assert "backend/app.py" in summary["modified"]

        with db_session() as db:
            project = db.query(Project).filter_by(id=project_id).one()
            ok = verify_reported_changes(project, ["a.txt", "backend/app.py"], base_sha=base_sha)
            assert ok["status"] == "verified"
            # Unrelated changed files are identified, not silently ignored.
            assert "new.txt" in ok["unreported_changes"]

            # Agent-supplied false file list is rejected against real Git state.
            ghost = verify_reported_changes(project, ["a.txt", "ghost.md"], base_sha=base_sha)
            assert ghost["status"] == "failed"
            assert "ghost.md" in ghost["reported_not_changed"]

            # Unauthorized path outside the agent's write scope is rejected.
            scope = verify_reported_changes(
                project, ["backend/app.py"], agent_key="product-manager", base_sha=base_sha
            )
            assert scope["status"] == "failed"
            assert scope["out_of_scope"]
            assert any(x["path"] == "backend/app.py" for x in scope["out_of_scope"])
    finally:
        _cleanup(project_id)


def test_evidence_integrity_rejects_false_and_unverifiable_metadata(client, tmp_root):
    project_id, _repo, base_sha, meta = _setup_repo_project(tmp_root)
    try:
        false_meta = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1,
            "payload": _evidence(base_sha, repository={
                "repository": FULL_NAME, "branch": "main",
                "commit_sha": "b" * 40, "files": ["requirements/srs.md"],
            }),
        })
        assert false_meta.status_code == 201
        body = false_meta.json()
        assert body["valid"] is False
        assert any("does not match the actual repository state" in e for e in body["validation_errors"])

        bad_file = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1,
            "payload": _evidence(base_sha, repository={
                "repository": FULL_NAME, "branch": "main",
                "commit_sha": base_sha, "files": ["requirements/ghost.md"],
            }),
        })
        assert bad_file.json()["valid"] is False
        assert any("repository file not found" in e for e in bad_file.json()["validation_errors"])

        # Unverifiable repository evidence (checkout unavailable) is rejected.
        with db_session() as db:
            project = db.query(Project).filter_by(id=project_id).one()
            original = project.workspace_path
            project.workspace_path = str(tmp_root / "gone")
            db.commit()
        unverifiable = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1,
            "payload": _evidence(base_sha, execution_id=meta["impl_execution_id"],
                                 review_execution_id=meta["review_execution_id"]),
        })
        assert unverifiable.status_code == 201
        assert unverifiable.json()["valid"] is False
        assert any("cannot be verified" in e for e in unverifiable.json()["validation_errors"])
        with db_session() as db:
            project = db.query(Project).filter_by(id=project_id).one()
            project.workspace_path = original
            db.commit()

        # A truthful repository section validates, and independent review stays enforced.
        truthful = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1,
            "payload": _evidence(base_sha, execution_id=meta["impl_execution_id"],
                                 review_execution_id=meta["review_execution_id"]),
        })
        # requirements/srs.md does not exist yet in this fixture.
        assert truthful.json()["valid"] is False
        assert any("repository file not found" in e for e in truthful.json()["validation_errors"])
    finally:
        _cleanup(project_id)


def test_failed_deliverable_blocks_completion_and_success_allows_without_auto_advance(
    client, tmp_root
):
    project_id, repo, base_sha, meta = _setup_repo_project(tmp_root)
    try:
        evidence = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _evidence(base_sha, execution_id=meta["impl_execution_id"],
                                                     review_execution_id=meta["review_execution_id"])})
        assert evidence.status_code == 201
        assert evidence.json()["valid"] is False  # deliverable file not written yet

        # Missing deliverable blocks completion with repository-backed evidence.
        blocked = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert blocked.status_code == 409

        # Empty deliverable is not accepted even though the file exists.
        _write(repo, "requirements/srs.md", "   \n")
        empty_ev = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _evidence(base_sha, execution_id=meta["impl_execution_id"],
                                                     review_execution_id=meta["review_execution_id"])})
        assert empty_ev.json()["valid"] is True  # repository validation is file-presence only
        gates = client.get(f"/api/projects/{project_id}/phases/1/quality-gates").json()
        by_key = {g["key"]: g for g in gates["gates"]}
        assert gates["ok"] is False
        assert by_key["deliverables"]["status"] == "fail"
        assert by_key["deliverables"]["repository_backed"] is True
        assert "empty" in by_key["deliverables"]["details"].lower()
        blocked = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert blocked.status_code == 409
        assert "deliverables" in blocked.json()["detail"]

        # Non-empty deliverable + matching repository evidence permits completion.
        _write(repo, "requirements/srs.md", "# Software Requirements\nUsers can sign in.\n")
        good = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _evidence(base_sha, execution_id=meta["impl_execution_id"],
                                                     review_execution_id=meta["review_execution_id"])})
        assert good.json()["valid"] is True
        gates = client.get(f"/api/projects/{project_id}/phases/1/quality-gates").json()
        by_key = {g["key"]: g for g in gates["gates"]}
        assert gates["ok"] is True, by_key
        assert by_key["repository_verification"]["status"] == "pass"
        assert by_key["repository_verification"]["stale"] is False
        done = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert done.status_code == 200, done.text
        body = done.json()
        assert body["next_action"] == "start_next_phase_manually"
        assert body["repository_verification"]["status"] == "verified"

        # Completion never automatically starts the next phase.
        history = client.get(f"/api/projects/{project_id}/phase-history").json()
        started = [h for h in history if h["event_type"] == "phase.started"]
        completed = [h for h in history if h["event_type"] == "phase.completed"]
        assert len(started) == 1
        assert len(completed) == 1
        assert completed[0]["phase_number"] == 1

        report = client.get(f"/api/projects/{project_id}/phases/1/completion-report").json()
        assert report["repository"]["status"] == "verified"
        assert report["repository"]["head_sha"] == base_sha
        assert report["repository_deliverables"]["status"] == "verified"
    finally:
        _cleanup(project_id)


def test_stale_repository_blocks_completion(client, tmp_root):
    project_id, repo, base_sha, meta = _setup_repo_project(tmp_root)
    try:
        _write(repo, "requirements/srs.md", "# SRS\nContent\n")
        good = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _evidence(base_sha, execution_id=meta["impl_execution_id"],
                                                     review_execution_id=meta["review_execution_id"])})
        assert good.json()["valid"] is True

        # Branch moves after phase start and evidence recording.
        _write(repo, "later.txt", "moved\n")
        _git(repo, "add", "later.txt")
        _git(repo, "commit", "-m", "later commit")
        blocked = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert blocked.status_code == 409
        assert "repository_verification" in blocked.json()["detail"]
        assert "stale" in blocked.json()["detail"].lower()

        # Completion report exposes the repository state and required deliverables.
        report = client.get(f"/api/projects/{project_id}/phases/1/completion-report").json()
        assert report["repository"]["stale"] is True
        assert report["repository_deliverables"]["status"] == "verified"
    finally:
        _cleanup(project_id)


def test_repository_traceability_and_optional_deliverables(client, tmp_root):
    project_id, repo, base_sha, meta = _setup_repo_project(
        tmp_root, task_files=["requirements/srs.md"], task_summary="analysis complete"
    )
    try:
        _write(repo, "requirements/srs.md", "# SRS\nRequirement content\n")
        with db_session() as db:
            req = Requirement(id=new_id("req"), project_id=project_id, req_key="REQ-1",
                              title="Sign in", description="Users can sign in", status="open")
            db.add(req)
            db.commit()
            task = db.query(Task).filter_by(project_id=project_id).one()
            dlv = db.query(TaskDeliverable).filter_by(task_id=task.id).one()
            db.add(RequirementCoverage(
                id=new_id("rcv"), project_id=project_id, requirement_id=req.id,
                task_id=task.id, deliverable_id=dlv.id, status="covered",
                evidence="done | files: requirements/srs.md"))
            db.commit()
            project = db.query(Project).filter_by(id=project_id).one()
            snapshot = repository_verification(db, project, 1)
            trace = snapshot["requirement_traceability"]
            assert trace["covered"] == 1
            link = trace["requirements"][0]["links"][0]
            assert link["files"][0]["exists"] is True
            assert link["files"][0]["non_empty"] is True
            assert link["task_key"] == "ANL-1"

        # Evidence with no files but a real summary is accepted for analysis-only tasks.
        evidence = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _evidence(base_sha, execution_id=meta["impl_execution_id"],
                                                     review_execution_id=meta["review_execution_id"])})
        assert evidence.json()["valid"] is True

        resp = client.get(f"/api/projects/{project_id}/repository/verification")
        assert resp.status_code == 200
        data = resp.json()
        assert data["requirement_traceability"]["covered"] == 1
        assert data["deliverables"]["status"] == "verified"
        # Secrets/tokens are not exposed in verification responses.
        text = resp.text.lower()
        assert "agt_" not in text and "password" not in text

        # Invalid phase query is rejected.
        bad = client.get(f"/api/projects/{project_id}/repository/verification?phase_number=99")
        assert bad.status_code == 400
    finally:
        _cleanup(project_id)


def test_optional_deliverable_without_files_does_not_block(client, tmp_root):
    project_id, repo, base_sha, meta = _setup_repo_project(
        tmp_root, task_files=[], task_summary="documentation analysis complete"
    )
    try:
        evidence = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _evidence(base_sha, execution_id=meta["impl_execution_id"],
                review_execution_id=meta["review_execution_id"],
                repository={
                "repository": FULL_NAME, "branch": "main",
                "commit_sha": base_sha, "files": [],
            })})
        assert evidence.json()["valid"] is True, evidence.json()
        gates = client.get(f"/api/projects/{project_id}/phases/1/quality-gates").json()
        by_key = {g["key"]: g for g in gates["gates"]}
        assert by_key["deliverables"]["status"] == "pass"
        assert by_key["repository_verification"]["status"] == "pass"
        done = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert done.status_code == 200, done.text
    finally:
        _cleanup(project_id)
