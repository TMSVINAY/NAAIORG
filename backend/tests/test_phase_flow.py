"""Manual phase start/completion and repository-first flow tests."""

from __future__ import annotations

import uuid
from pathlib import Path

from app.db import db_session
from app.models import GitHubActivity, Project, Task, TaskDeliverable, new_id
from app.projects import router as projects_router


def _evidence() -> dict:
    return {
        "schema_version": 1,
        "requirement_coverage": {"status": "pass", "details": "REQ-1 covered"},
        "architecture_consistency": {"status": "pass"},
        "api_schema_consistency": {"status": "pass"},
        "test_report": {"status": "pass", "command": "pytest -q", "output": "passed", "exit_code": 0},
        "security_findings": {"status": "pass", "severity": "none", "findings": []},
        "independent_code_review": {"verdict": "approved", "reviewer": "reviewer"},
        "documentation_completeness": {"status": "pass"},
        "deployment_package_verification": {"status": "pass"},
        "docker_compose_verification": {"status": "pass"},
        "residual_known_limitations": [],
    }


def test_manual_phase_order_pins_commit_and_separates_task_and_phase_completion(client, tmp_root, monkeypatch):
    suffix = uuid.uuid4().hex[:8]
    state = {"sha": "a" * 40}

    def fake_verify(url, branch=None, token=None):
        return {
            "branch_sha": state["sha"],
            "default_branch": "main",
            "repository_url": url,
            "repository_owner": "test-org",
            "repository_name": "test-repo",
        }

    monkeypatch.setattr(projects_router, "verify_repository", fake_verify)
    monkeypatch.setattr(projects_router, "ensure_repo_checkout", lambda *a, **k: None)
    monkeypatch.setattr(projects_router, "resolve_git_token", lambda *a, **k: None)

    created = client.post("/api/projects", json={
        "name": f"Phase Flow {suffix}",
        "target_directory": str(tmp_root / f"phase-flow-{suffix}"),
        "github_repo_url": "https://github.com/test-org/test-repo",
        "github_branch": "main",
    })
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]
    assert created.json()["status"] == "awaiting_requirements"

    try:
        # A later phase cannot start before phase 1 is completed.
        too_early = client.post(f"/api/projects/{project_id}/phases/2/start")
        assert too_early.status_code == 409

        started = client.post(f"/api/projects/{project_id}/phases/1/start")
        assert started.status_code == 200, started.text
        body = started.json()
        assert body["phase_key"] == "analysis"
        assert body["commit_sha"] == "a" * 40
        assert body["tasks_created"] > 0

        # A repository branch move after start does not change the pinned SHA.
        state["sha"] = "b" * 40
        tasks = client.get(f"/api/projects/{project_id}/tasks", params={"phase": "analysis"}).json()
        assert tasks
        with db_session() as db:
            project = db.query(Project).filter_by(id=project_id).one()
            assert project.status == "analysis"
            started_activity = (db.query(GitHubActivity)
                                .filter_by(project_id=project_id, event_type="phase.started")
                                .order_by(GitHubActivity.created_at.desc()).first())
            assert started_activity.commit_sha == "a" * 40

            # Complete all tasks without calling the phase complete endpoint.
            for task in db.query(Task).filter_by(project_id=project_id, phase="analysis").all():
                task.status = "completed"
                db.add(TaskDeliverable(
                    id=new_id("dlv"), task_id=task.id, project_id=project_id,
                    kind="other", title=task.task_key, files_changed=["reports/out.md"],
                    summary="done",
                ))
            db.commit()

        # Task completion and the explicit phase completion remain separate.
        still_active = client.get(f"/api/projects/{project_id}").json()
        assert still_active["status"] == "analysis"
        assert client.post(f"/api/projects/{project_id}/phases/2/start").status_code == 409

        # No valid evidence blocks completion.
        blocked = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert blocked.status_code == 409
        assert "evidence" in blocked.json()["detail"].lower()

        assert client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _evidence(),
        }).json()["valid"] is True
        completed = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert completed.status_code == 200, completed.text
        assert completed.json()["status"] == "analysis"
        assert completed.json()["next_action"] == "start_next_phase_manually"

        # The next phase starts only after the explicit call and pins the new SHA.
        next_started = client.post(f"/api/projects/{project_id}/phases/2/start")
        assert next_started.status_code == 200, next_started.text
        assert next_started.json()["phase_key"] == "architecture"
        assert next_started.json()["commit_sha"] == "b" * 40
    finally:
        client.delete(f"/api/projects/{project_id}")


def test_repository_only_project_creation_has_no_upload_requirement(client, tmp_root):
    suffix = uuid.uuid4().hex[:8]
    r = client.post("/api/projects", json={
        "name": f"Repo Only {suffix}",
        "target_directory": str(tmp_root / f"repo-only-{suffix}"),
    })
    assert r.status_code == 201
    project_id = r.json()["id"]
    try:
        workspace = Path(r.json()["workspace_path"])
        assert workspace.is_dir()
        # No uploaded documents are required to create or list the project.
        assert client.get(f"/api/projects/{project_id}/deliverables").status_code == 200
        missing = client.post(
            f"/api/projects/{project_id}/documents",
            files={"files": ("requirements.md", b"# Req", "text/markdown")},
        )
        assert missing.status_code == 404
    finally:
        client.delete(f"/api/projects/{project_id}")
