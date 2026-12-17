"""Delivery quality engine tests (Phase 6).

Covers: independent code review cannot be self-approved; failed mandatory
quality gates block phase completion; gates report real values only.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from app.db import db_session
from app.evidence import validate_evidence
from app.models import (
    Agent,
    GitHubActivity,
    Project,
    Requirement,
    RequirementCoverage,
    Task,
    TaskDeliverable,
    new_id,
)


def _evidence(**overrides) -> dict:
    data = {
        "schema_version": 1,
        "requirement_coverage": {"status": "pass", "details": "covered"},
        "architecture_consistency": {"status": "pass"},
        "api_schema_consistency": {"status": "pass"},
        "test_report": {"status": "pass", "command": "pytest -q", "output": "passed", "exit_code": 0},
        "security_findings": {"status": "pass", "severity": "none", "findings": []},
        "independent_code_review": {"verdict": "approved", "reviewer": "review-agent", "status": "pass"},
        "documentation_completeness": {"status": "pass"},
        "deployment_package_verification": {"status": "pass"},
        "docker_compose_verification": {"status": "pass"},
        "residual_known_limitations": [],
    }
    data.update(overrides)
    return data


def _cleanup(project_id: str) -> None:
    with db_session() as db:
        for model in (RequirementCoverage, Requirement, TaskDeliverable, Task, GitHubActivity):
            if hasattr(model, "project_id"):
                db.query(model).filter_by(project_id=project_id).delete(synchronize_session=False)
        agent_ids = [a.id for a in db.query(Agent).filter(
            Agent.agent_key.like(f"impl-{project_id[-6:]}%")).all()]
        for aid in agent_ids:
            db.query(Agent).filter_by(id=aid).delete(synchronize_session=False)
        project = db.query(Project).filter_by(id=project_id).first()
        if project is not None:
            db.delete(project)
        db.commit()


def _setup_phase(tmp_root: Path) -> str:
    """Create a project in the analysis phase with one completed task."""
    suffix = uuid.uuid4().hex[:8]
    project_id = new_id("prj")
    workspace = tmp_root / f"quality-{suffix}"
    workspace.mkdir(parents=True, exist_ok=True)
    with db_session() as db:
        db.add(Project(id=project_id, name=f"Quality {suffix}", slug=f"quality-{suffix}",
                       status="analysis", workspace_path=str(workspace)))
        db.add(Agent(id=new_id("agt"), agent_key=f"impl-{project_id[-6:]}",
                     name="Implementer", status="idle"))
        db.commit()
        agent = db.query(Agent).filter_by(agent_key=f"impl-{project_id[-6:]}").one()
        task = Task(id=new_id("tsk"), project_id=project_id, task_key="ANL-1",
                    title="Analyze", status="completed", phase="analysis", type="requirement",
                    assigned_agent_id=agent.id)
        db.add(task)
        db.commit()
        db.add(TaskDeliverable(id=new_id("dlv"), task_id=task.id, project_id=project_id,
                               kind="other", title="ANL-1", files_changed=["requirements/srs.md"],
                               summary="done"))
        db.add(GitHubActivity(project_id=project_id, event_type="phase.started",
                              event_status="ok", branch_name="main", commit_sha="a" * 40,
                              details={"phase_number": 1, "phase_key": "analysis",
                                       "commit_sha": "a" * 40, "document_paths": []}))
        db.commit()
    return project_id


def test_evidence_validation_rejects_self_approval():
    payload = _evidence(independent_code_review={
        "verdict": "approved", "reviewer": "impl-agent", "status": "pass"})
    assert validate_evidence(payload) == []
    errors = validate_evidence(payload, implementers=["impl-agent"])
    assert any("self-approval" in error or "implementer" in error for error in errors)
    # An independent reviewer still passes.
    assert validate_evidence(payload, implementers=["someone-else"]) == []


def test_failed_quality_gate_blocks_phase_completion(client, tmp_root):
    project_id = _setup_phase(tmp_root)
    try:
        with db_session() as db:
            agent_key = db.query(Agent).filter(
                Agent.agent_key.like(f"impl-{project_id[-6:]}%")).one().agent_key

        # Self-approved evidence is recorded as invalid.
        self_review = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1,
            "payload": _evidence(independent_code_review={
                "verdict": "approved", "reviewer": agent_key, "status": "pass"}),
        })
        assert self_review.status_code == 201
        assert self_review.json()["valid"] is False
        assert any("self-approval" in e or "implementer" in e
                   for e in self_review.json()["validation_errors"])

        # A valid evidence payload with an unresolved high finding still fails
        # the security gate, so the phase cannot complete.
        risky = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1,
            "payload": _evidence(security_findings={
                "status": "pass", "severity": "high",
                "findings": [{"title": "SQL injection", "severity": "high",
                              "status": "open"}]}),
        })
        assert risky.status_code == 201
        assert risky.json()["valid"] is True  # structurally valid evidence

        blocked = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert blocked.status_code == 409, blocked.text
        assert "security" in blocked.json()["detail"].lower()

        gates = client.get(f"/api/projects/{project_id}/phases/1/quality-gates")
        assert gates.status_code == 200
        body = gates.json()
        assert body["ok"] is False
        by_key = {g["key"]: g for g in body["gates"]}
        assert by_key["security"]["status"] == "fail"
        assert "SQL injection" in by_key["security"]["details"]

        # Fixing the finding lets the gates pass and the phase complete.
        fixed = client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1,
            "payload": _evidence(security_findings={
                "status": "pass", "severity": "high",
                "findings": [{"title": "SQL injection", "severity": "high",
                              "status": "resolved"}]}),
        })
        assert fixed.json()["valid"] is True
        done = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert done.status_code == 200, done.text
        gates = client.get(f"/api/projects/{project_id}/phases/1/quality-gates").json()
        assert gates["ok"] is True
    finally:
        _cleanup(project_id)


def test_requirement_traceability_gate_uses_real_coverage(client, tmp_root):
    project_id = _setup_phase(tmp_root)
    try:
        with db_session() as db:
            req = Requirement(id=new_id("req"), project_id=project_id, req_key="REQ-1",
                              title="Login", description="Users can log in", status="open")
            db.add(req)
            db.commit()
            req_id = req.id
        assert client.post(f"/api/projects/{project_id}/evidence", json={
            "phase_number": 1, "payload": _evidence()}).json()["valid"] is True
        gates = client.get(f"/api/projects/{project_id}/phases/1/quality-gates").json()
        trace = {g["key"]: g for g in gates["gates"]}["requirements_traceability"]
        assert trace["status"] == "fail"
        assert trace["coverage"]["total"] == 1
        assert trace["coverage"]["covered"] == 0
        blocked = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert blocked.status_code == 409
        assert "requirements_traceability" in blocked.json()["detail"]

        with db_session() as db:
            db.add(RequirementCoverage(id=new_id("rcv"), project_id=project_id,
                                       requirement_id=req_id, status="covered"))
            db.commit()
        gates = client.get(f"/api/projects/{project_id}/phases/1/quality-gates").json()
        trace = {g["key"]: g for g in gates["gates"]}["requirements_traceability"]
        assert trace["status"] == "pass"
        assert trace["coverage"]["covered"] == 1
        done = client.post(f"/api/projects/{project_id}/phases/1/complete")
        assert done.status_code == 200, done.text
    finally:
        _cleanup(project_id)
