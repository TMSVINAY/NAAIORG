"""Authority matrix tests (Phase 1)."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.db import db_session
from app.governance.authority import can_auto_approve, decision_for
from app.orchestrator import service as orchestrator_service

PROTECTED = {
    "security_exception",
    "production_deploy",
    "scope_change",
    "approved_requirement_change",
    "financial_commitment",
    "destructive_operation",
}


def test_authority_rules_seeded_and_readable(client):
    rules = client.get("/api/governance/authority").json()
    approvals = {r["subject"]: r for r in rules if r["scope"] == "approval"}
    assert PROTECTED <= approvals.keys()
    for subject in PROTECTED:
        assert approvals[subject]["decision_level"] == "ai_executive"
        assert approvals[subject]["protected"] is True
    assert approvals["milestone"]["decision_level"] == "auto"


def test_unknown_action_fails_closed_to_cto(client):
    decision = client.post(
        "/api/governance/authority/resolve",
        json={"scope": "approval", "subject": f"unknown-{uuid.uuid4().hex[:8]}"},
    )
    assert decision.status_code == 200
    assert decision.json()["decision_level"] == "ai_executive"
    assert decision.json()["requires_reason"] is True


def test_protected_rules_cannot_be_downgraded_or_disabled(client):
    rules = client.get("/api/governance/authority").json()
    rule = next(r for r in rules if r["subject"] == "security_exception")

    downgrade = client.patch(
        f"/api/governance/authority/{rule['id']}", json={"decision_level": "auto"}
    )
    assert downgrade.status_code == 400
    assert "protected" in downgrade.json()["detail"]

    disable = client.patch(
        f"/api/governance/authority/{rule['id']}", json={"enabled": False}
    )
    assert disable.status_code == 400

    with db_session() as db:
        assert can_auto_approve(db, "security_exception") is True
        assert decision_for(db, "approval", "security_exception")["decision_level"] == "ai_executive"


def test_auditors_cannot_change_authority(client, anon):
    email = f"authority-auditor-{uuid.uuid4().hex[:8]}@test.local"
    created = client.post(
        "/api/auth/users",
        json={"email": email, "password": "auditor-password-123", "role": "auditor"},
    )
    assert created.status_code == 200
    assert anon.post(
        "/api/auth/login", json={"email": email, "password": "auditor-password-123"}
    ).status_code == 200

    rules = anon.get("/api/governance/authority")
    assert rules.status_code == 200

    rule = rules.json()[0]
    patched = anon.patch(
        f"/api/governance/authority/{rule['id']}", json={"description": "tampered"}
    )
    assert patched.status_code == 403


def test_critical_subjects_are_ai_executive_while_safety_controls_stay_human(client):
    """There is no human approval gate in the development workflow.

    High-impact development subjects are decided by the CTO. Only the
    non-routine operational safety controls remain human-reserved, and the
    legacy human approval endpoint is gone.
    """
    with db_session() as db:
        assert decision_for(db, "approval", "security_exception")["decision_level"] == "ai_executive"
        assert decision_for(db, "approval", "production_deploy")["decision_level"] == "ai_executive"
        assert decision_for(db, "operation", "emergency_stop")["decision_level"] == "human_ceo"
        assert decision_for(db, "operation", "backup_restore")["decision_level"] == "human_ceo"

    assert not hasattr(orchestrator_service, "_auto_handle_pending_approvals")


def test_routine_rule_can_be_disabled_and_fails_closed_to_cto(client):
    rules = client.get("/api/governance/authority").json()
    rule = next(r for r in rules if r["subject"] == "milestone")

    disabled = client.patch(
        f"/api/governance/authority/{rule['id']}", json={"enabled": False}
    )
    assert disabled.status_code == 200, disabled.text
    try:
        with db_session() as db:
            # A disabled/unknown rule fails closed to the CTO, never to a human.
            assert can_auto_approve(db, "milestone") is True
            assert decision_for(db, "approval", "milestone")["decision_level"] == "ai_executive"
    finally:
        restored = client.patch(
            f"/api/governance/authority/{rule['id']}", json={"enabled": True}
        )
        assert restored.status_code == 200


def test_phase1_executives_endpoint(client):
    body = client.get("/api/org/executives").json()
    keys = {e["agent_key"] for e in body}
    assert {
        "chief-ai-officer", "chief-of-staff", "coo", "cto", "cfo",
        "chro", "cmo", "cso", "ciso", "cpo",
    } <= keys
    for exec_ in body:
        assert exec_["executive_role"]
        for kpi in exec_.get("kpis", []):
            assert kpi["source"] == "not configured"


def test_phase1_new_departments_have_heads(client):
    depts = {d["key"]: d for d in client.get("/api/org/departments").json()}
    expected = {
        "rd": "head-of-rd",
        "finance": "cfo",
        "hr": "chro",
        "marketing": "cmo",
        "sales": "cso",
        "customer_support": "head-of-customer-support",
        "data_analytics": "head-of-data-analytics",
        "legal": "general-counsel",
        "strategy": "chief-of-staff",
        "innovation": "head-of-innovation",
    }
    for key, head in expected.items():
        assert depts[key]["head_agent_key"] == head
        assert depts[key]["manager_name"]
        assert depts[key]["agent_count"] >= 1


def test_phase1_original_35_agents_preserved(client):
    from app.org.catalog import AGENTS

    original = [a for a in AGENTS if not a.phase1]
    assert len(original) == 35
    body = {a["agent_key"]: a for a in client.get("/api/org/agents").json()}
    for spec in original:
        row = body[spec.key]
        assert row["level"] == spec.level
        assert row["model_tier"] == spec.tier
        assert row["model_id"] == spec.model_id
        assert row["write_scope"] == spec.write_scope
        assert row["responsibilities"] == spec.responsibilities
