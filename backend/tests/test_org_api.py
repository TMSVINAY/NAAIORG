"""Milestone 2 tests: organization REST API contract."""

from __future__ import annotations


def test_health(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "workspace" in body and "database" in body


def test_meta_never_exposes_secrets(client):
    resp = client.get("/api/meta")
    assert resp.status_code == 200
    text = resp.text.lower()
    for forbidden in ("password", "token", "secret", "authorization"):
        assert f'"{forbidden}":' not in text
    body = resp.json()
    assert "opencode_service_configured" in body
    assert isinstance(body["opencode_service_configured"], bool)


def test_dashboard_shape(client):
    body = client.get("/api/org/dashboard").json()
    assert body["departments"] == 19
    assert body["agents"] == 49
    for key in (
        "active_agents", "idle_agents", "blocked_agents", "error_agents",
        "tasks_completed", "tasks_pending", "tasks_failed", "active_projects",
        "overall_progress_pct",
    ):
        assert key in body, f"dashboard missing {key}"
    assert body["idle_agents"] == 49  # nothing running yet
    assert body["active_agents"] == 0


def test_departments_list(client):
    body = client.get("/api/org/departments").json()
    assert len(body) == 19
    keys = {d["key"] for d in body}
    assert keys == {
        "executive", "product", "architecture", "engineering", "qa", "security",
        "devops", "documentation", "release",
        "rd", "finance", "hr", "marketing", "sales", "customer_support",
        "data_analytics", "legal", "strategy", "innovation",
    }
    for dept in body:
        assert dept["manager_name"], f"{dept['key']} has no manager shown"
        assert dept["head_agent_key"], f"{dept['key']} has no head key"
        assert dept["mission"]
        assert dept["responsibilities"]
        assert dept["agent_count"] >= 1
        assert set(dept["workload"]) >= {"total", "pending", "completed", "blocked", "failed"}
        for kpi in dept["kpis"]:
            assert kpi["name"]
            assert kpi["source"] == "not configured"


def test_agents_list_contains_every_role(client):
    body = client.get("/api/org/agents").json()
    assert len(body) == 49
    keys = {a["agent_key"] for a in body}
    for expected in (
        "chief-ai-officer", "product-manager", "business-analyst", "solution-architect",
        "ui-ux-architect", "database-architect", "api-architect", "engineering-manager",
        "frontend-developer", "backend-developer", "database-developer",
        "integration-engineer", "qa-manager", "functional-tester", "api-tester",
        "ui-automation-tester", "performance-tester", "regression-tester",
        "security-manager", "app-security-auditor", "dependency-security-auditor",
        "code-security-reviewer", "devops-manager", "infrastructure-engineer",
        "ci-cd-engineer", "docker-engineer", "deployment-engineer", "monitoring-engineer",
        "documentation-manager", "technical-writer", "api-documenter",
        "user-documentation-writer", "release-manager", "approval-manager",
        "agent-monitor",
        "chief-of-staff", "coo", "cto", "cfo", "chro", "cmo", "cso", "ciso", "cpo",
        "head-of-rd", "head-of-customer-support", "head-of-data-analytics",
        "general-counsel", "head-of-innovation",
    ):
        assert expected in keys, f"missing agent {expected}"

    for agent in body:
        assert agent["role_description"]
        assert agent["responsibilities"]
        assert agent["prohibited"]
        assert agent["permission_rules"][0]["effect"] == "deny"
        assert agent["status"] == "idle"
        assert agent["model_id"].endswith("-free")


def test_agents_by_department_filter(client):
    body = client.get("/api/org/agents", params={"department": "Quality Assurance"}).json()
    assert len(body) == 6
    assert all(a["department"] == "Quality Assurance" for a in body)


def test_agent_detail_by_key_and_id(client):
    by_key = client.get("/api/org/agents/backend-developer")
    assert by_key.status_code == 200
    agent = by_key.json()
    assert agent["reporting_manager_name"] == "Engineering Manager"
    assert agent["write_scope"] == ["backend/**"]

    by_id = client.get(f"/api/org/agents/{agent['id']}")
    assert by_id.status_code == 200
    assert by_id.json()["agent_key"] == "backend-developer"

    missing = client.get("/api/org/agents/does-not-exist")
    assert missing.status_code == 404


def test_cto_is_highest_authority(client):
    cto = client.get("/api/org/agents/cto").json()
    # The CTO is the root of the autonomous hierarchy: no reporting manager.
    assert cto["reporting_manager_name"] is None
    assert cto["reporting_manager_agent_id"] is None
    assert cto["level"] == 1
    assert cto["department"] == "Executive & Operations"


def test_chief_ai_officer_reports_to_cto(client):
    chief = client.get("/api/org/agents/chief-ai-officer").json()
    assert chief["reporting_manager_name"] == "Chief Technology Officer"
    assert chief["level"] == 3
    assert chief["department"] == "Executive & Operations"


def test_agent_activity_endpoint_empty_initially(client):
    body = client.get("/api/org/agents/backend-developer/activity").json()
    assert body == []


def test_hierarchy_tree(client):
    body = client.get("/api/org/hierarchy").json()
    root_keys = {n["agent_key"] for n in body["tree"]}
    # The CTO is the single highest decision authority; every other role reports
    # into the autonomous hierarchy beneath it.
    assert root_keys == {"cto"}
    root = next(n for n in body["tree"] if n["agent_key"] == "cto")
    child_keys = {c["agent_key"] for c in root["children"]}
    assert {
        "approval-manager", "chief-ai-officer",
        "cfo", "cso", "ciso", "coo", "chro", "cmo", "cpo",
        "head-of-rd", "head-of-data-analytics",
    } <= child_keys

    def walk(nodes):
        for node in nodes:
            yield node["agent_key"]
            yield from walk(node.get("children", []))

    all_keys = set(walk(body["tree"]))
    # Department leads and specialists sit deeper in the reporting chain.
    assert {"solution-architect", "engineering-manager", "qa-manager", "security-manager"} <= all_keys
    assert {"backend-developer", "frontend-developer", "business-analyst"} <= all_keys
    assert len(body["departments"]) == 19


def test_patch_agent_updates_model_and_regenerates(client):
    before = client.get("/api/org/agents/frontend-developer").json()
    resp = client.patch(
        "/api/org/agents/frontend-developer",
        json={"model_id": "opencode/beam-free", "steps_limit": 25},
    )
    assert resp.status_code == 200
    after = resp.json()
    assert after["model_id"] == "opencode/beam-free"
    assert after["steps_limit"] == 25
    assert after["config_hash"] != before["config_hash"]

    # the OpenCode definition file must reflect the change
    from app.config import AGENTS_DIR

    text = (AGENTS_DIR / "frontend-developer.md").read_text(encoding="utf-8")
    assert "model: opencode/beam-free" in text
    assert "steps: 25" in text

    # restore for other tests
    client.patch(
        "/api/org/agents/frontend-developer",
        json={"model_id": before["model_id"], "steps_limit": before["steps_limit"]},
    )


def test_patch_agent_rejects_bad_status(client):
    resp = client.patch("/api/org/agents/frontend-developer", json={"status": "sleeping"})
    assert resp.status_code == 400


def test_generate_agents_endpoint(client):
    resp = client.post("/api/org/generate-agents")
    assert resp.status_code == 200
    body = resp.json()
    assert body["generated"] == 49
    assert len(body["files"]) == 49


def test_audit_log_written_for_agent_update(client):
    client.patch("/api/org/agents/business-analyst", json={"steps_limit": 33})
    from app.db import db_session
    from app.models import AuditLog, Agent
    from sqlalchemy import select

    with db_session() as db:
        agent = db.execute(
            select(Agent).where(Agent.agent_key == "business-analyst")
        ).scalar_one()
        entries = db.execute(
            select(AuditLog).where(AuditLog.entity_id == agent.id)
        ).scalars().all()
        assert entries, "agent update must be audited"
        assert entries[-1].action == "agent.updated"
        assert entries[-1].actor_type == "human"
        assert entries[-1].after["steps_limit"] == 33
    client.patch("/api/org/agents/business-analyst", json={"steps_limit": 40})
