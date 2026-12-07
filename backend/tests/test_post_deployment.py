"""Post-deployment review and feedback ticketing acceptance tests.

These tests exercise the permanent, end-to-end flow: a completed project is
reviewed, a ticket is raised, the incremental workflow is created, tests and
verification are recorded, the change is resolved/deployed/closed, and a
reopened ticket starts a fresh iteration. The original project status must stay
``completed`` throughout.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from app.models import Project, Task, Ticket


def _make_completed_project(client, db, tmp_root: Path, name: str) -> dict:
    resp = client.post("/api/projects", json={"name": name, "description": "post-deployment test project"})
    assert resp.status_code == 201, resp.text
    project = resp.json()
    workspace = Path(project["workspace_path"])
    workspace.mkdir(parents=True, exist_ok=True)
    if shutil.which("git"):
        subprocess.run(["git", "init"], cwd=workspace, check=True, capture_output=True)
        subprocess.run(["git", "checkout", "-b", "main"], cwd=workspace, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=workspace, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=workspace, check=True, capture_output=True)
        (workspace / "README.md").write_text("# delivered project\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=workspace, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "initial delivery"], cwd=workspace, check=True, capture_output=True)
    row = db.query(Project).filter_by(id=project["id"]).first()
    row.status = "completed"
    row.progress_pct = 100
    db.commit()
    return project


def _raise_ticket(client, project_id: str, **overrides) -> dict:
    body = {
        "title": "Checkout total ignores discount code",
        "description": "Applying a valid discount code does not change the order total.",
        "category": "bug",
        "priority": "high",
        "environment": "production",
        "steps_to_reproduce": "1. Add two items\n2. Apply SAVE10\n3. Review the total",
        "expected_behaviour": "The total is reduced by 10%.",
        "actual_behaviour": "The total is unchanged.",
        "reported_by": "reviewer@test.local",
    }
    body.update(overrides)
    resp = client.post(f"/api/projects/{project_id}/tickets", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_review_ticket_lifecycle_and_project_status_preserved(client, db, tmp_root):
    project = _make_completed_project(client, db, tmp_root, "Post Deploy Lifecycle")
    project_id = project["id"]

    summary = client.get(f"/api/projects/{project_id}/post-deployment")
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["project"]["status"] == "completed"
    assert body["review"]["status"] == "pending"

    review = client.post(f"/api/projects/{project_id}/review", json={
        "status": "in_progress", "notes": "Checking the delivered build",
    })
    assert review.status_code == 200, review.text
    assert review.json()["status"] == "in_progress"

    ticket = _raise_ticket(client, project_id)
    key = ticket["ticket_key"]
    assert key.startswith("POST-")
    assert ticket["project_id"] == project_id
    assert ticket["status"] in {"open", "analysing", "assigned"}
    assert ticket["assigned_agent_id"]
    assert ticket["branch_name"] is None or ticket["branch_name"].startswith("bugfix/")
    keys = {t["task_key"] for t in ticket["workflow_tasks"]}
    assert f"{key}-analysis" in keys
    assert f"{key}-dev" in keys
    assert f"{key}-test" in keys
    assert f"{key}-review" in keys
    assert f"{key}-verify" in keys

    # A ticket must never restart the whole delivery workflow.
    assert db.query(Project).filter_by(id=project_id).first().status == "completed"

    # Resolving before verification is rejected with an actionable error.
    early = client.post(f"/api/tickets/{key}/resolve", json={"resolution": "done"})
    assert early.status_code == 400

    for target in ("in_progress", "under_testing"):
        moved = client.post(f"/api/tickets/{key}/status", json={"status": target})
        assert moved.status_code == 200, moved.text

    verification = client.post(f"/api/tickets/{key}/verify", json={
        "passed": True,
        "notes": "Pytest and browser regression passed.",
        "tests": [{"name": "tests/test_checkout.py", "status": "passed"}],
    })
    assert verification.status_code == 200, verification.text
    assert verification.json()["verified"] is True
    assert verification.json()["status"] == "ready_for_review"

    resolved = client.post(f"/api/tickets/{key}/resolve", json={
        "resolution": "Discount is now applied before the total is calculated.",
    })
    assert resolved.status_code == 200, resolved.text
    resolved_body = resolved.json()
    assert resolved_body["status"] == "resolved"
    assert resolved_body["resolution"]

    closed = client.post(f"/api/tickets/{key}/close")
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"

    reopened = client.post(f"/api/tickets/{key}/reopen", json={"reason": "Discount still fails for stacked codes."})
    assert reopened.status_code == 200, reopened.text
    reopened_body = reopened.json()
    assert reopened_body["status"] in {"reopened", "analysing", "assigned"}
    assert reopened_body["reopened_count"] == 1
    # Reopening creates a new iteration of the incremental workflow.
    iteration_keys = {t["task_key"] for t in reopened_body["workflow_tasks"]}
    assert f"{key}-analysis-r1" in iteration_keys
    assert f"{key}-dev-r1" in iteration_keys

    rejected = client.post(f"/api/tickets/{key}/reject", json={"reason": "Duplicate of an earlier internal report."})
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["rejection_reason"]

    final_project = client.get(f"/api/projects/{project_id}").json()
    assert final_project["status"] == "completed"
    assert final_project["post_deployment"]["available"] is True
    assert final_project["post_deployment"]["ticket_counts"]["total"] >= 1


def test_deployment_history_rollback_and_filters(client, db, tmp_root):
    project = _make_completed_project(client, db, tmp_root, "Post Deploy Deployment")
    project_id = project["id"]
    ticket = _raise_ticket(client, project_id, title="Deployment health endpoint returns 500", category="deployment")
    key = ticket["ticket_key"]

    recorded = client.post(f"/api/tickets/{key}/deployments", json={
        "version": "1.4.0-hotfix.1",
        "status": "deployed",
        "url": "https://post-deploy.example.test",
        "notes": "Hotfix deployed through the existing Compose package.",
    })
    assert recorded.status_code == 200, recorded.text
    assert recorded.json()["version"] == "1.4.0-hotfix.1"

    rolled_back = client.post(f"/api/tickets/{key}/rollback", json={})
    assert rolled_back.status_code == 200, rolled_back.text
    assert rolled_back.json()["status"] == "rolled_back"

    detail = client.get(f"/api/tickets/{key}").json()
    assert detail["deployment_count"] == 2
    assert {d["status"] for d in detail["deployments"]} == {"deployed", "rolled_back"}

    overview = client.get(f"/api/post-deployment/overview?organisation_id={detail['organisation_id']}")
    assert overview.status_code == 200, overview.text
    row = next(p for p in overview.json()["projects"] if p["id"] == project_id)
    assert row["deployment_history"]
    assert row["ticket_counts"]["total"] >= 1
    assert row["maintenance_status"] in {"clear", "issues_open", "changes_in_progress"}

    filtered = client.get(f"/api/tickets?project_id={project_id}&category=deployment")
    assert filtered.status_code == 200, filtered.text
    assert all(t["category"] == "deployment" for t in filtered.json())

    none = client.get(f"/api/tickets?project_id={project_id}&status=closed")
    assert none.status_code == 200
    assert all(t["status"] == "closed" for t in none.json())


def test_learning_loop_and_attachments(client, db, tmp_root):
    project = _make_completed_project(client, db, tmp_root, "Post Deploy Learning")
    project_id = project["id"]
    ticket = _raise_ticket(client, project_id, title="Export button missing on expenses page", category="ui_ux")
    key = ticket["ticket_key"]

    root_cause = client.post(f"/api/tickets/{key}/root-cause", json={
        "category": "implementation_defect",
        "root_cause": "The component was not rendered after the permission check.",
    })
    assert root_cause.status_code == 200, root_cause.text
    body = root_cause.json()
    assert body["root_cause_category"] == "implementation_defect"
    assert body["learning_applied"] is True

    regression_key = f"{key}-regression-test"
    assert db.query(Task).filter_by(project_id=project_id, task_key=regression_key).first() is not None

    learning = client.get("/api/tickets/learning/summary")
    assert learning.status_code == 200, learning.text
    assert learning.json()["analysed_tickets"] >= 1
    assert "implementation_defect" in learning.json()["by_category"]

    upload = client.post(
        f"/api/tickets/{key}/attachments",
        files={"files": ("screenshot.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
    )
    assert upload.status_code == 201, upload.text
    stored = upload.json()["attachments"][0]["stored_name"]
    download = client.get(f"/api/tickets/{key}/attachments/{stored}")
    assert download.status_code == 200
    assert download.content.startswith(b"\x89PNG")

    meta = client.get("/api/tickets/meta").json()
    assert any(c["value"] == "bug" for c in meta["categories"])
    assert "critical" in meta["priorities"]


def test_end_to_end_acceptance_incremental_change(client, db, tmp_root):
    """Full acceptance path using the same actions the review console uses."""
    project = _make_completed_project(client, db, tmp_root, "Post Deploy Acceptance")
    project_id = project["id"]

    client.post(f"/api/projects/{project_id}/review", json={"status": "in_progress"})
    ticket = _raise_ticket(
        client, project_id,
        title="Add CSV export to the expense report",
        description="Users need a CSV download that respects the active filters.",
        category="new_feature",
        priority="critical",
        is_major=True,
    )
    key = ticket["ticket_key"]

    # A major change gets an explicit architecture/impact review.
    keys = {t["task_key"] for t in ticket["workflow_tasks"]}
    assert f"{key}-architecture" in keys
    assert ticket["is_major"] is True

    for target in ("in_progress", "under_testing"):
        assert client.post(f"/api/tickets/{key}/status", json={"status": target}).status_code == 200

    assert client.post(f"/api/tickets/{key}/verify", json={
        "passed": True,
        "notes": "Functional and regression suites passed for the affected module.",
        "tests": [
            {"name": "tests/test_export.py", "status": "passed"},
            {"name": "tests/test_regression_expenses.py", "status": "passed"},
        ],
    }).status_code == 200

    assert client.post(f"/api/tickets/{key}/resolve", json={
        "resolution": "CSV export added on the ticket branch; filters preserved.",
    }).status_code == 200

    deployed = client.post(f"/api/tickets/{key}/deployments", json={
        "version": "2.0.0",
        "status": "deployed",
        "url": "https://acceptance.example.test",
        "notes": "Deployed from the ticket branch; previous version preserved.",
    })
    assert deployed.status_code == 200, deployed.text

    assert client.post(f"/api/tickets/{key}/close").status_code == 200

    final = client.get(f"/api/projects/{project_id}/post-deployment").json()
    assert final["project"]["status"] == "completed"
    assert final["review"]["deployment_url"] == "https://acceptance.example.test"
    assert final["deployment"]["production_version"] == "2.0.0"
    assert final["deployment_history"]
    assert final["ticket_counts"]["resolved"] >= 1
    assert final["maintenance_status"] == "clear"
    assert final["tickets"]
    assert db.query(Project).filter_by(id=project_id).first().status == "completed"
