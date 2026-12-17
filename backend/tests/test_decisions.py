"""Decision-log, CTO authority and query-resolution tests (master §2/§6/§7/§9)."""

from __future__ import annotations

import uuid

import pytest

from app.db import db_session
from app.decisions.service import (
    create_proposal,
    escalate_stale_questions,
    resolve_decision,
)
from app.models import (
    Agent,
    AgentQuestion,
    Communication,
    Decision,
    Project,
    Setting,
    Task,
    now_ms,
)


def _project() -> str:
    with db_session() as db:
        p = Project(
            name="Decision test",
            slug=f"decision-test-{uuid.uuid4().hex[:10]}",
            status="development",
            workspace_path=".",
        )
        db.add(p)
        db.commit()
        db.refresh(p)
        return p.id


def _agent_key() -> str:
    with db_session() as db:
        a = db.query(Agent).filter_by(agent_key="cto").first()
        return a.id if a else ""


def test_propose_and_publish_decision_api(client):
    pid = _project()
    created = client.post("/api/decisions", json={
        "title": "Use FastAPI for the service layer",
        "body": "Proposal from backend developer",
        "kind": "technical",
        "project_id": pid,
    })
    assert created.status_code == 200, created.text
    d = created.json()
    assert d["status"] == "proposed"
    assert d["decision_level"] == "ai_executive"
    assert d["seq"] == 1

    published = client.post(f"/api/decisions/{d['id']}/resolve", json={
        "selected_decision": "FastAPI + SQLAlchemy",
        "rationale": "Best fit with the existing stack",
        "alternatives": ["Flask", "Django"],
        "risk_assessment": {"level": "low"},
        "instructions": "Proceed with the approved stack.",
    })
    assert published.status_code == 200, published.text
    final = published.json()
    assert final["status"] == "accepted"
    assert final["selected_decision"] == "FastAPI + SQLAlchemy"
    assert final["alternatives"] == ["Flask", "Django"]
    assert final["decided_at"]

    rows = client.get("/api/decisions", params={"project_id": pid}).json()
    assert len(rows) == 1 and rows[0]["status"] == "accepted"


def test_cto_can_decide_in_scope_without_human():
    pid = _project()
    with db_session() as db:
        proposal = create_proposal(
            db, title="Select component library", kind="technical",
            project_id=pid, actor_type="agent", actor_id="cto",
        )
        final = resolve_decision(
            db, proposal.id, decided_by="cto", actor_type="agent",
            selected_decision="Reuse the existing design system",
            rationale="No new dependency needed",
        )
        assert final.status == "accepted"
        assert final.authority_level == "ai_executive"
        assert final.decided_by == "cto"


def test_cto_can_resolve_high_risk_security_decision():
    """High-impact security decisions are owned by the CTO — no human gate."""
    pid = _project()
    with db_session() as db:
        proposal = create_proposal(
            db, title="Grant a security exception", kind="security",
            project_id=pid, actor_type="agent", actor_id="cto",
        )
        final = resolve_decision(
            db, proposal.id, decided_by="cto", actor_type="agent",
            selected_decision="Accept the finding with compensating controls",
            rationale="CTO owns security risk in the autonomous hierarchy.",
        )
        assert final.status == "accepted"
        assert final.authority_level == "ai_executive"
        assert final.decision_level == "ai_executive"


def test_change_proposal_supersedes_final_decision():
    pid = _project()
    with db_session() as db:
        first = create_proposal(db, title="Use REST", kind="architecture",
                                project_id=pid, actor_type="agent", actor_id="cto")
        resolve_decision(db, first.id, decided_by="cto", actor_type="agent",
                         selected_decision="REST")
        change = create_proposal(db, title="Switch to GraphQL", kind="architecture",
                                 project_id=pid, supersedes_id=first.id,
                                 actor_type="agent", actor_id="backend-developer")
        assert change.status == "proposed"
        db.refresh(first)
        assert first.status == "accepted"  # unchanged until CTO publishes
        resolve_decision(db, change.id, decided_by="cto", actor_type="agent",
                         selected_decision="GraphQL", rationale="client requirements changed")
        db.refresh(first)
        assert first.status == "superseded"
        finals = [d for d in db.query(Decision).filter_by(project_id=pid).all()
                  if d.status == "accepted"]
        assert len(finals) == 1 and finals[0].id == change.id


def test_cto_decision_answers_question_and_unblocks_task():
    pid = _project()
    with db_session() as db:
        task = Task(project_id=pid, task_key="DEV-Q", title="Implement", status="blocked",
                    blocked_reason="awaiting technical decision")
        db.add(task)
        db.flush()
        q = AgentQuestion(project_id=pid, agent_id=_agent_key(), task_id=task.id,
                          question="Which database should we use?", status="open",
                          created_at=now_ms())
        db.add(q)
        db.commit()
        db.refresh(q)
        proposal = create_proposal(
            db, title="Choose database", kind="technical", project_id=pid,
            source_question_id=q.id, source_task_id=task.id,
            actor_type="agent", actor_id="backend-developer",
        )
        resolve_decision(db, proposal.id, decided_by="cto", actor_type="agent",
                         selected_decision="SQLite for local, Postgres for production",
                         instructions="Use SQLAlchemy with dialect-specific config.")
        db.refresh(q)
        db.refresh(task)
        assert q.status == "answered" and "SQLite" in q.answer
        assert q.answered_by == "cto"
        assert task.status == "backlog" and task.blocked_reason is None


def test_stale_question_escalation_is_idempotent():
    pid = _project()
    with db_session() as db:
        # A security question is owned by the CTO, so it stays proposed (rather
        # than being auto-resolved by the Deputy CTO) and can be escalated once.
        q = AgentQuestion(project_id=pid, question="Is this security finding acceptable?",
                          status="open", created_at=now_ms() - 10_000)
        db.add(q)
        db.commit()
        first = escalate_stale_questions(db, timeout_s=1)
        assert any(r.source_question_id == q.id for r in first)
        escalated = next(r for r in first if r.source_question_id == q.id)
        assert escalated.kind == "security" and escalated.status == "proposed"
        second = escalate_stale_questions(db, timeout_s=1)
        assert second == []


def test_deputy_cto_fallback_when_cto_unavailable():
    pid = _project()
    with db_session() as db:
        setting = db.get(Setting, "governance")
        before = dict(setting.value or {}) if setting else {}
        try:
            if setting is None:
                setting = Setting(key="governance", value={})
                db.add(setting)
            setting.value = {**before, "cto_available": False}
            db.commit()
            q = AgentQuestion(project_id=pid, question="Deputy fallback?", status="open",
                              created_at=now_ms() - 10_000)
            db.add(q)
            db.commit()
            created = escalate_stale_questions(db, timeout_s=1)
            escalated = next(r for r in created if r.source_question_id == q.id)
            db.refresh(escalated)
            assert escalated.status == "accepted"
            assert escalated.authority_level == "deputy_fallback"
            assert escalated.decided_by.startswith("deputy:")
            chain = client_get_audit_ok()
            assert chain is True
        finally:
            setting.value = before
            db.commit()


def client_get_audit_ok() -> bool:
    """Verify the audit chain directly against the shared test DB."""
    from app.audit.service import verify_audit_chain

    with db_session() as db:
        return bool(verify_audit_chain(db)["ok"])


def test_discussion_room_aggregates_shared_context(client):
    pid = _project()
    with db_session() as db:
        db.add(Communication(project_id=pid, from_agent_id=_agent_key(),
                             message="Proposed a module boundary"))
        db.commit()
        proposal = create_proposal(db, title="Module boundary", project_id=pid,
                                   actor_type="agent", actor_id="cto")
        resolve_decision(db, proposal.id, decided_by="cto", actor_type="agent",
                         selected_decision="Keep the boundary")
    body = client.get(f"/api/projects/{pid}/discussion")
    assert body.status_code == 200, body.text
    d = body.json()
    assert d["discussion_id"] == f"disc_{pid}"
    assert d["status"] == "finalized"
    assert len(d["messages"]) >= 1
    assert any(x["status"] == "accepted" for x in d["decisions"])


def test_task_packet_carries_final_decisions():
    from app.orchestrator.prompts import build_task_packet

    pid = _project()
    with db_session() as db:
        project = db.get(Project, pid)
        agent = db.query(Agent).filter_by(agent_key="backend-developer").first()
        task = Task(project_id=pid, task_key="DEV-PACKET", title="Implement", status="backlog")
        db.add(task)
        db.commit()
        db.refresh(task)
        proposal = create_proposal(db, title="Use SQLite", kind="architecture",
                                   project_id=pid, actor_type="agent", actor_id="cto")
        resolve_decision(db, proposal.id, decided_by="cto", actor_type="agent",
                         selected_decision="SQLite with WAL", instructions="Enable WAL on startup")
        packet = build_task_packet(db, task, project, agent)
        assert "FINAL DECISIONS" in packet
        assert "SQLite with WAL" in packet
        assert "Enable WAL on startup" in packet


def test_human_can_configure_query_timeout(client, anon):
    original = client.get("/api/governance/settings").json()["query_resolution"]["timeout_s"]
    try:
        changed = client.patch("/api/governance/settings/query_resolution",
                               json={"value": {"timeout_s": 42}})
        assert changed.status_code == 200, changed.text
        assert changed.json()["value"]["timeout_s"] == 42
        invalid = client.patch("/api/governance/settings/query_resolution",
                               json={"value": {"timeout_s": -1}})
        assert invalid.status_code == 400
        unknown = client.patch("/api/governance/settings/not_a_setting", json={"value": {}})
        assert unknown.status_code == 404
    finally:
        client.patch("/api/governance/settings/query_resolution",
                     json={"value": {"timeout_s": original}})
    assert anon.get("/api/governance/settings").status_code == 401


def test_security_override_by_non_cto_is_refused():
    """A non-CTO agent may not resolve a protected security decision."""
    pid = _project()
    with db_session() as db:
        proposal = create_proposal(
            db, title="Grant a security exception", kind="security",
            project_id=pid, actor_type="agent", actor_id="backend-developer",
        )
        try:
            resolve_decision(
                db, proposal.id, decided_by="backend-developer", actor_type="agent",
                selected_decision="Accept the finding",
                rationale="Trying to override security.",
            )
            assert False, "Expected ValueError for non-CTO security resolution"
        except ValueError as exc:
            assert "protected" in str(exc).lower() or "cto" in str(exc).lower()


def test_decision_record_contains_required_fields(client):
    """Decision records must contain every field required by Phase 4."""
    pid = _project()
    with db_session() as db:
        task = Task(project_id=pid, task_key="DEV-F", title="Implement", status="backlog")
        db.add(task)
        db.commit()
        db.refresh(task)
        proposal = create_proposal(
            db, title="Choose database", kind="technical", project_id=pid,
            phase="development", source_task_id=task.id,
            requested_by_agent_id=_agent_key(),
            actor_type="agent", actor_id="cto", confidence="high", impact="medium",
        )
        resolve_decision(
            db, proposal.id, decided_by="cto", actor_type="agent",
            selected_decision="SQLite for local",
            rationale="Best fit",
            alternatives=["Postgres"],
            risk_assessment={"level": "low"},
            result="resolved",
        )
        db.refresh(proposal)
        # Verify all required fields are present
        assert proposal.id is not None
        assert proposal.project_id == pid
        assert proposal.phase == "development"
        assert proposal.source_task_id == task.id
        assert proposal.requested_by_agent_id is not None
        assert proposal.title is not None
        assert proposal.alternatives == ["Postgres"]
        assert proposal.selected_decision == "SQLite for local"
        assert proposal.rationale == "Best fit"
        assert proposal.confidence == "high"
        assert proposal.risk_assessment == {"level": "low"}
        assert proposal.impact == "medium"
        assert proposal.created_at is not None
        assert proposal.decided_at is not None
        assert proposal.result == "resolved"


def test_decision_log_does_not_break_audit_chain(client):
    assert client.get("/api/governance/audit/verify").json()["ok"] is True
