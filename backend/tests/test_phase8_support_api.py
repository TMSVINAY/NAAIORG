"""Phase 8 frontend-support API tests.

Covers the read-only endpoints added for the console: lifecycle phase
catalogue, execution ledger, portfolio posture and activity filters.
"""

from __future__ import annotations

import uuid

import pytest

from app.activity import emit
from app.db import db_session
from app.models import (
    Agent,
    Project,
    Task,
    TaskCheckpoint,
    TaskExecution,
    TaskStateTransition,
    new_id,
)
from app.orchestrator.stages import STAGES


def _cleanup(project_id: str, agent_id: str | None = None) -> None:
    with db_session() as db:
        task_ids = [t.id for t in db.query(Task).filter_by(project_id=project_id).all()]
        if task_ids:
            db.query(TaskCheckpoint).filter(TaskCheckpoint.task_id.in_(task_ids)).delete(
                synchronize_session=False
            )
            db.query(TaskStateTransition).filter(TaskStateTransition.task_id.in_(task_ids)).delete(
                synchronize_session=False
            )
            db.query(TaskExecution).filter(TaskExecution.task_id.in_(task_ids)).delete(
                synchronize_session=False
            )
            db.query(Task).filter(Task.id.in_(task_ids)).delete(synchronize_session=False)
        db.query(Project).filter_by(id=project_id).delete(synchronize_session=False)
        if agent_id:
            db.query(Agent).filter_by(id=agent_id).delete(synchronize_session=False)
        db.commit()


def test_lifecycle_phases_matches_backend_stages(client):
    resp = client.get("/api/lifecycle/phases")
    assert resp.status_code == 200, resp.text
    rows = resp.json()
    assert len(rows) == len(STAGES) == 8
    assert [row["key"] for row in rows] == [stage.key for stage in STAGES]
    assert [row["phase_number"] for row in rows] == list(range(1, 9))
    assert [row["label"] for row in rows] == [stage.label for stage in STAGES]
    assert rows[0]["description"]
    assert rows[0]["task_templates"]
    assert rows[7]["is_final"] is True
    assert rows[0]["next_key"] == STAGES[1].key


def test_lifecycle_phases_requires_authentication(anon):
    assert anon.get("/api/lifecycle/phases").status_code == 401


def test_executions_list_and_detail_return_task_agent_and_timeline(client):
    suffix = uuid.uuid4().hex[:8]
    project_id = new_id("prj")
    agent_id = new_id("agt")
    task_id = new_id("tsk")
    execution_id = new_id("exe")
    try:
        with db_session() as db:
            db.add(Project(id=project_id, name=f"Exec {suffix}", slug=f"exec-{suffix}",
                           status="analysis"))
            db.add(Agent(id=agent_id, agent_key=f"dev-{suffix}", name="Dev Agent",
                         designation="Developer", status="working"))
            db.flush()
            db.add(Task(id=task_id, project_id=project_id, task_key="DEV-1",
                        title="Build endpoint", status="in_progress", phase="development",
                        assigned_agent_id=agent_id, attempt_count=1))
            db.flush()
            db.add(TaskExecution(
                id=execution_id, task_id=task_id, agent_id=agent_id,
                session_id="ses-test-123", status="running", state="running", attempt=1,
                locked_at=1700000000000, model_used="test-model",
                modified_files=[{"path": "src/app.py", "status": "allowed"}],
                checkpoint_state="complete",
            ))
            db.flush()
            db.add(TaskStateTransition(
                id=new_id("trn"), task_id=task_id, execution_id=execution_id,
                project_id=project_id, from_state=None, to_state="running",
                reason_code="dispatched", actor="orchestrator", detail={},
            ))
            db.add(TaskCheckpoint(
                id=new_id("ckp"), task_id=task_id, execution_id=execution_id,
                project_id=project_id, seq=1, kind="pre_session",
                manifest_sha256="a" * 64, manifest_path="checkpoints/x.json",
                file_count=2, total_bytes=120, workspace_path="ws",
            ))
            db.commit()

        resp = client.get("/api/executions", params={"project_id": project_id})
        assert resp.status_code == 200, resp.text
        rows = resp.json()
        assert len(rows) == 1
        row = rows[0]
        assert row["id"] == execution_id
        assert row["project_id"] == project_id
        assert row["project_name"] == f"Exec {suffix}"
        assert row["task_key"] == "DEV-1"
        assert row["agent_name"] == "Dev Agent"
        assert row["agent_role"] == "Developer"
        assert row["session_id"] == "ses-test-123"
        assert row["modified_files"][0]["path"] == "src/app.py"
        assert row["transitions"][0]["to_state"] == "running"
        assert row["checkpoints"][0]["seq"] == 1
        assert row["checkpoints"][0]["is_valid"] is True
        assert row["duration_ms"] is None

        detail = client.get(f"/api/executions/{execution_id}")
        assert detail.status_code == 200
        assert detail.json()["task_title"] == "Build endpoint"

        filtered = client.get("/api/executions", params={"status": "running", "agent_id": agent_id})
        assert [r["id"] for r in filtered.json()] == [execution_id]
        assert client.get("/api/executions/missing").status_code == 404
    finally:
        _cleanup(project_id, agent_id)


def test_executions_requires_authentication(anon):
    assert anon.get("/api/executions").status_code == 401
    assert anon.get("/api/executions/missing").status_code == 401


def test_portfolio_overview_reports_legacy_not_applicable_and_missing_checkout_blocked(client):
    suffix = uuid.uuid4().hex[:8]
    legacy_id = new_id("prj")
    repo_id = new_id("prj")
    try:
        with db_session() as db:
            db.add(Project(
                id=legacy_id, name=f"Legacy {suffix}", slug=f"legacy-{suffix}",
                status="analysis",
            ))
            db.add(Project(
                id=repo_id, name=f"Repo {suffix}", slug=f"repo-{suffix}",
                status="development",
                github_repo_url="https://github.com/test-owner/missing-checkout.git",
                github_repo_owner="test-owner", github_repo_name="missing-checkout",
                github_default_branch="main", github_working_branch="main",
            ))
            db.commit()

        resp = client.get("/api/portfolio/overview")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        legacy = data["projects"][legacy_id]
        assert legacy["repository_status"] == "not_applicable"
        assert legacy["repository_configured"] is False
        assert legacy["quality_ok"] is False
        assert any(g["key"] == "repository_verification" for g in legacy["failed_gates"]) is False

        repo = data["projects"][repo_id]
        assert repo["repository_status"] == "blocked"
        assert repo["repository_configured"] is True
        assert data["counts"]["repository_problems"] >= 1
        assert repo["repository_reasons"]
    finally:
        _cleanup(legacy_id)
        _cleanup(repo_id)


def test_portfolio_overview_requires_authentication(anon):
    assert anon.get("/api/portfolio/overview").status_code == 401


def test_portfolio_overview_does_not_leak_exception_details(client, monkeypatch):
    """A failing project summary must not return internal exception text."""
    import app.portfolio_router as portfolio_router

    suffix = uuid.uuid4().hex[:8]
    project_id = new_id("prj")
    secret_text = f"secret-internal-path-{suffix} /tmp/private/token"
    try:
        with db_session() as db:
            db.add(Project(
                id=project_id, name=f"Leak {suffix}", slug=f"leak-{suffix}", status="analysis",
                github_repo_url="https://github.com/test-owner/leak-repo.git",
                github_repo_owner="test-owner", github_repo_name="leak-repo",
                github_default_branch="main", github_working_branch="main",
            ))
            db.commit()

        def _raise(*_args, **_kwargs):
            raise RuntimeError(secret_text)

        monkeypatch.setattr(portfolio_router, "repository_verification", _raise)
        with db_session() as db:
            project = db.query(Project).filter_by(id=project_id).one()
            result = portfolio_router.portfolio_overview(db)
        item = result["projects"][project_id]
        assert item["error"] == "overview unavailable"
        assert secret_text not in str(item)
    finally:
        _cleanup(project_id)


def test_executions_filters_by_project_state_limit_and_orders_newest_first(client):
    suffix = uuid.uuid4().hex[:8]
    project_a = new_id("prj")
    project_b = new_id("prj")
    agent_id = new_id("agt")
    try:
        with db_session() as db:
            db.add(Project(id=project_a, name=f"A {suffix}", slug=f"a-{suffix}", status="analysis"))
            db.add(Project(id=project_b, name=f"B {suffix}", slug=f"b-{suffix}", status="analysis"))
            db.add(Agent(id=agent_id, agent_key=f"limit-{suffix}", name="Limit Agent"))
            db.flush()
            for index, (pid, state) in enumerate(((project_a, "running"), (project_a, "completed"), (project_b, "running"))):
                task_id = new_id("tsk")
                execution_id = new_id("exe")
                ts = 1700000000000 + index * 1000
                db.add(Task(id=task_id, project_id=pid, task_key=f"DEV-{index}",
                            title=f"Task {index}", status="in_progress" if state == "running" else "completed",
                            phase="development", assigned_agent_id=agent_id))
                db.flush()
                db.add(TaskExecution(id=execution_id, task_id=task_id, agent_id=agent_id,
                                     status=state, state=state, attempt=1,
                                     locked_at=ts, created_at=ts, updated_at=ts))
            db.commit()

        rows_a = client.get("/api/executions", params={"project_id": project_a}).json()
        assert len(rows_a) == 2
        assert {row["project_id"] for row in rows_a} == {project_a}
        assert rows_a[0]["locked_at"] > rows_a[1]["locked_at"]

        completed = client.get("/api/executions", params={"project_id": project_a, "status": "completed"}).json()
        assert len(completed) == 1
        assert completed[0]["state"] == "completed"

        rows_b = client.get("/api/executions", params={"project_id": project_b}).json()
        assert {row["project_id"] for row in rows_b} == {project_b}

        bounded = client.get("/api/executions", params={"project_id": project_a, "limit": 1}).json()
        assert len(bounded) == 1
    finally:
        _cleanup(project_a)
        _cleanup(project_b, agent_id)


def test_activity_filters_by_type_and_time_window(client):
    suffix = uuid.uuid4().hex[:8]
    project_id = new_id("prj")
    try:
        with db_session() as db:
            db.add(Project(id=project_id, name=f"Activity {suffix}",
                           slug=f"activity-{suffix}", status="analysis"))
            db.commit()
            emit(db, "task.blocked", "Blocked for test", project_id=project_id, commit=True)
            emit(db, "phase.started", "Started for test", project_id=project_id, commit=True)
            db.commit()

        blocked = client.get("/api/activity", params={
            "project_id": project_id, "event_type": "task.blocked",
        }).json()
        assert len(blocked) == 1
        assert blocked[0]["type"] == "task.blocked"

        started = client.get("/api/activity", params={
            "project_id": project_id, "event_type": "phase.",
        }).json()
        assert [e["type"] for e in started] == ["phase.started"]

        future = client.get("/api/activity", params={
            "project_id": project_id, "since": 4102444800000,
        }).json()
        assert future == []
    finally:
        _cleanup(project_id)
