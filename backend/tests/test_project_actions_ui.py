"""Project lifecycle action policy + persisted notifications (UI modernisation)."""

from __future__ import annotations

import uuid

from app.db import db_session
from app.models import Project, now_ms


def _project(status: str, paused: bool = False) -> str:
    with db_session() as db:
        p = Project(
            name=f"Action test {status}",
            slug=f"action-{status}-{uuid.uuid4().hex[:8]}",
            status=status,
            paused_at=now_ms() if paused else None,
            workspace_path=".",
        )
        db.add(p)
        db.commit()
        db.refresh(p)
        return p.id


def test_completed_project_allows_explicit_delete(client):
    pid = _project("completed")
    body = client.get(f"/api/projects/{pid}").json()
    assert body["status"] == "completed"
    assert body["is_terminal"] is True
    # Completed history is not pausable/resumable, but the Product Owner may
    # delete it explicitly.
    assert body["available_actions"] == ["delete"]
    assert client.post(f"/api/projects/{pid}/pause").status_code == 409
    assert client.post(f"/api/projects/{pid}/resume").status_code == 409
    removed = client.delete(f"/api/projects/{pid}?delete_workspace=false")
    assert removed.status_code == 200, removed.text
    assert client.get(f"/api/projects/{pid}").status_code == 404
    # Audit history is append-only and retains the deletion record.
    audit_rows = client.get("/api/governance/audit", params={
        "action": "project.deleted", "entity_id": pid,
    }).json()
    assert audit_rows


def test_active_project_actions_and_transition(client):
    pid = _project("development")
    body = client.get(f"/api/projects/{pid}").json()
    assert body["available_actions"] == ["pause"]
    assert client.post(f"/api/projects/{pid}/pause").status_code == 200
    body = client.get(f"/api/projects/{pid}").json()
    assert body["effective_status"] == "paused"
    # Paused projects can be resumed or permanently deleted.
    assert body["available_actions"] == ["resume", "delete"]
    assert client.post(f"/api/projects/{pid}/resume").status_code == 200
    assert client.get(f"/api/projects/{pid}").json()["available_actions"] == ["pause"]


def test_draft_project_is_deletable(client):
    pid = _project("draft")
    assert client.get(f"/api/projects/{pid}").json()["available_actions"] == ["delete"]
    assert client.delete(f"/api/projects/{pid}?delete_workspace=false").status_code == 200


def test_paused_project_can_be_deleted(client):
    pid = _project("development", paused=True)
    body = client.get(f"/api/projects/{pid}").json()
    assert body["effective_status"] == "paused"
    assert body["available_actions"] == ["resume", "delete"]
    removed = client.delete(f"/api/projects/{pid}?delete_workspace=false")
    assert removed.status_code == 200, removed.text
    assert client.get(f"/api/projects/{pid}").status_code == 404


def test_v1_models_endpoint_matches_ui_catalogue(client):
    response = client.get("/v1/models")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["object"] == "list"
    assert isinstance(body["data"], list)
    assert body["data"], "model catalogue must not be empty"
    assert body["data"][0]["object"] == "model"
    model_id = body["data"][0]["id"]
    assert client.get(f"/v1/models/{model_id}").status_code == 200
    assert client.get("/v1/models/does-not-exist").status_code == 404
    ui_models = client.get("/api/org/models").json()["models"]
    assert ui_models, "UI catalogue must not be empty"
    assert model_id in {m["id"] for m in ui_models}


def test_notification_dedup_read_and_clear(client):
    key = f"test.event.{uuid.uuid4().hex}"
    first = client.post("/api/notifications", json={
        "event_key": key, "category": "project", "title": "Project completed",
        "body": "All gates passed", "project_id": "prj_x", "href": "/projects/prj_x",
    })
    assert first.status_code == 201, first.text
    created = first.json()
    assert created["duplicate"] is False and created["read"] is False
    second = client.post("/api/notifications", json={
        "event_key": key, "category": "project", "title": "Project completed",
    })
    assert second.status_code == 201 and second.json()["duplicate"] is True
    assert client.get("/api/notifications/unread-count").json()["count"] >= 1
    assert client.post(f"/api/notifications/{created['id']}/read").status_code == 200
    # The shared test DB may hold other unread major-event notifications, so
    # scope the assertion to the notification we just read.
    unread = client.get("/api/notifications", params={"unread_only": True}).json()
    assert all(n["id"] != created["id"] for n in unread)
    assert client.post("/api/notifications/read-all").status_code == 200
    assert client.delete("/api/notifications").status_code == 200
    assert client.get("/api/notifications").json() == []


def test_notification_preferences(client, anon):
    current = client.get("/api/notifications/preferences").json()
    assert current["enabled"] is True
    bad = client.patch("/api/notifications/preferences", json={"value": {"enabled": "yes"}})
    assert bad.status_code == 400
    try:
        changed = client.patch("/api/notifications/preferences", json={
            "value": {"categories": {"qa": False}}
        })
        assert changed.status_code == 200
        assert client.get("/api/notifications/preferences").json()["categories"]["qa"] is False
        disabled = client.post("/api/notifications", json={
            "event_key": f"qa.{uuid.uuid4().hex}", "category": "qa", "title": "QA failed"
        })
        assert disabled.json().get("skipped") is True
    finally:
        client.patch("/api/notifications/preferences",
                     json={"value": {"categories": {"qa": True}}})
    assert anon.get("/api/notifications").status_code == 401
