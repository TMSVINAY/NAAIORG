"""Delivery quality engine: machine-checkable gates that block completion.

Every gate is computed from persisted data (tasks, deliverables, requirement
coverage, completion evidence).  A gate never invents a count or a verdict:
when data is missing the gate says so and fails.

A phase completion is refused when any mandatory gate fails.  The final
project completion gate in ``orchestrator.service._completion_blockers``
consumes the same requirement coverage and evidence records.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import repository as repo_verify
from .evidence import (
    has_valid_evidence,
    validate_evidence,
    validate_evidence_context,
    validate_review_context,
    validate_security_context,
    validate_tests_context,
)
from .models import (
    Agent,
    CompletionEvidence,
    Decision,
    Project,
    Requirement,
    RequirementCoverage,
    Task,
    TaskDeliverable,
)
from .orchestrator.stages import STAGES, stage_tasks


def implementer_keys(db: Session, project_id: str, phase_key: str) -> list[str]:
    """Agent keys and names assigned to tasks in this phase (any task status)."""
    tasks = (db.query(Task)
             .filter_by(project_id=project_id, phase=phase_key)
             .all())
    ids = {t.assigned_agent_id for t in tasks if t.assigned_agent_id}
    out: set[str] = set()
    if ids:
        for agent in db.query(Agent).filter(Agent.id.in_(ids)).all():
            if agent.agent_key:
                out.add(agent.agent_key)
            if agent.name:
                out.add(agent.name)
    return sorted(out)


def _latest_valid_evidence(db: Session, project_id: str, phase_number: int):
    return (
        db.query(CompletionEvidence)
        .filter_by(project_id=project_id, phase_number=phase_number, valid=True)
        .order_by(CompletionEvidence.created_at.desc())
        .first()
    )


def _security_accepted(db: Session, project_id: str) -> bool:
    return (
        db.query(Decision)
        .filter_by(project_id=project_id, kind="security", status="accepted")
        .first()
        is not None
    )


def _requirement_coverage(db: Session, project_id: str) -> dict[str, Any]:
    reqs = db.query(Requirement).filter_by(project_id=project_id).all()
    covs = (db.query(RequirementCoverage)
            .filter_by(project_id=project_id).all())
    covered = {c.requirement_id for c in covs if c.status in ("covered", "verified")}
    return {
        "total": len(reqs),
        "covered": len([r for r in reqs if r.id in covered]),
        "links": len(covs),
        "uncovered": [r.req_key for r in reqs if r.id not in covered],
    }


def evaluate_quality_gates(db: Session, project: Project, phase_number: int,
                           *, payload: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return every mandatory gate for one phase with a real verdict.

    ``payload`` overrides the stored evidence (used when validating evidence
    before it is recorded).
    """
    if phase_number < 1 or phase_number > len(STAGES):
        raise ValueError(f"phase_number must be 1..{len(STAGES)}")
    stage = STAGES[phase_number - 1]
    implementers = implementer_keys(db, project.id, stage.key)
    # Repository applicability comes from current project configuration, so a
    # legacy project that later gets a GitHub repository is covered at once.
    repo_configured = repo_verify.repository_configured(project)
    checkout = repo_verify.git_checkout(project)
    identity = repo_verify.repository_identity(db, project)
    repo_state = {
        "configured": repo_configured,
        "checkout_exists": checkout is not None and bool(identity.get("head_sha")),
        "head_sha": identity.get("head_sha"),
        "pinned_commit_sha": identity.get("pinned_commit_sha"),
    }
    evidence_repo_state = repo_state if repo_configured else None

    if payload is None:
        row = _latest_valid_evidence(db, project.id, phase_number)
        payload = row.payload if row is not None else None
    gates: list[dict[str, Any]] = []

    # 1. Machine-checkable completion evidence exists and validates.
    if payload is None:
        gates.append({"key": "completion_evidence", "status": "fail",
                      "details": "no valid completion evidence for this phase"})
    else:
        errors = validate_evidence(payload, implementers=implementers)
        errors.extend(validate_evidence_context(
            db, project.id, phase_number, stage.key, payload,
            implementers=implementers, repository_state=evidence_repo_state,
        ))
        gates.append({
            "key": "completion_evidence",
            "status": "pass" if not errors else "fail",
            "details": "valid" if not errors else "; ".join(errors),
        })

    # 2. Independent code review with no self-approval.
    review = payload.get("independent_code_review") if isinstance(payload, dict) else None
    if not isinstance(review, dict):
        gates.append({"key": "independent_review", "status": "fail",
                      "details": "independent_code_review section is missing"})
    else:
        reviewer = str(review.get("reviewer") or "").strip().lower()
        impl = {k.lower() for k in implementers}
        for field in ("implementer", "implemented_by", "author", "author_agent"):
            value = review.get(field)
            if value is not None and str(value).strip():
                impl.add(str(value).strip().lower())
        verdict = str(review.get("verdict") or "").strip().lower()
        problems = []
        if verdict not in ("pass", "passed", "approve", "approved"):
            problems.append("verdict is not approved")
        if not reviewer:
            problems.append("reviewer is required")
        elif reviewer in impl:
            problems.append("reviewer implemented this phase (self-approval is not allowed)")
        problems.extend(validate_review_context(
            db, project.id, stage.key, review, implementers=implementers,
            repository_state=evidence_repo_state,
        ))
        gates.append({
            "key": "independent_review",
            "status": "pass" if not problems else "fail",
            "details": "independent approval" if not problems else "; ".join(problems),
        })

    # 3. Tests: real command, real output, exit code 0.
    test_report = payload.get("test_report") if isinstance(payload, dict) else None
    if not isinstance(test_report, dict):
        gates.append({"key": "tests", "status": "fail",
                      "details": "test_report section is missing"})
    else:
        problems = []
        if str(test_report.get("status") or "").lower() not in ("pass", "passed", "verified", "ok"):
            problems.append("test status is not passing")
        if not str(test_report.get("command") or "").strip():
            problems.append("test command is missing")
        if not str(test_report.get("output") or "").strip():
            problems.append("test output is missing")
        if test_report.get("exit_code", 0) != 0:
            problems.append("test exit_code is not 0")
        problems.extend(validate_tests_context(
            db, project.id, stage.key, test_report,
            repository_state=evidence_repo_state,
        ))
        gates.append({
            "key": "tests",
            "status": "pass" if not problems else "fail",
            "details": "tests passed" if not problems else "; ".join(problems),
        })

    # 4. Security: no unresolved critical findings (accepted risk decision
    #    excepted), and findings are machine-checkable.
    security = payload.get("security_findings") if isinstance(payload, dict) else None
    if not isinstance(security, dict):
        gates.append({"key": "security", "status": "fail",
                      "details": "security_findings section is missing"})
    else:
        problems = []
        if str(security.get("status") or "").lower() not in ("pass", "passed", "verified", "ok"):
            problems.append("security status is not passing")
        findings = security.get("findings")
        if not isinstance(findings, list):
            problems.append("findings must be a list")
        else:
            for item in findings:
                if not isinstance(item, dict):
                    continue
                severity = str(item.get("severity") or security.get("severity") or "").lower()
                status = str(item.get("status") or "").lower()
                if severity in ("critical", "high") and status not in (
                    "resolved", "fixed", "closed", "accepted", "dispositioned",
                ):
                    problems.append(
                        f"unresolved {severity} finding: "
                        f"{str(item.get('title') or item.get('id') or 'finding')[:80]}"
                    )
            if str(security.get("severity") or "").lower() == "critical" and not _security_accepted(
                db, project.id
            ):
                problems.append("critical security severity requires an accepted security decision")
        problems.extend(validate_security_context(
            security, repository_state=evidence_repo_state,
        ))
        method = security.get("verification") or security.get("method") or security.get("evidence_type")
        gates.append({
            "key": "security",
            "verification_kind": str(method) if method else ("reviewed_report" if repo_configured else "assertion"),
            "status": "pass" if not problems else "fail",
            "details": "no blocking findings" if not problems else "; ".join(problems),
        })

    # 5. Requirement traceability: counts come from the requirement registry
    #    and coverage links only.
    coverage = _requirement_coverage(db, project.id)
    if coverage["total"] == 0:
        gates.append({
            "key": "requirements_traceability", "status": "pass",
            "details": "no tracked requirements for this project",
            "coverage": coverage,
        })
    else:
        threshold = _coverage_threshold()
        need = int(coverage["total"] * threshold + 0.9999) if threshold > 0 else 0
        covered_ok = bool(payload and isinstance(payload, dict)
                          and isinstance(payload.get("requirement_coverage"), dict)
                          and str(payload["requirement_coverage"].get("status") or "").lower()
                          in ("pass", "passed", "verified", "ok"))
        ok = coverage["covered"] >= need and covered_ok
        details = (f"{coverage['covered']}/{coverage['total']} requirements covered "
                   f"(need {need})")
        if not covered_ok:
            details += "; evidence requirement_coverage is not passing"
        gates.append({
            "key": "requirements_traceability",
            "status": "pass" if ok else "fail",
            "details": details,
            "coverage": coverage,
        })

    # 6. Deliverables exist for every completed task in the phase.
    tasks = stage_tasks(db, project.id, stage.key)
    problems = []
    for task in tasks:
        if task.status != "completed":
            problems.append(f"{task.task_key} is {task.status}")
            continue
        deliverable = db.query(TaskDeliverable).filter_by(task_id=task.id).first()
        if deliverable is None:
            problems.append(f"{task.task_key} has no deliverable")
        elif any("MISSING:" in (f or "") for f in (deliverable.files_changed or [])):
            problems.append(f"{task.task_key} has missing deliverables")
    checkout_available = repo_verify.git_checkout(project) is not None
    if checkout_available:
        repo_deliverables = repo_verify.verify_phase_deliverables(db, project, phase_number)
        for item in repo_deliverables.get("deliverables", []):
            if not item.get("verified"):
                problems.append(
                    f"{item.get('task_key')} deliverable verification failed: {item.get('reason')}"
                )
    gates.append({
        "key": "deliverables",
        "status": "pass" if not problems else "fail",
        "details": f"{len(tasks)} task(s) verified" if not problems else "; ".join(problems),
        "repository_backed": checkout_available,
    })

    # 7. Repository verification: identity, pinned commit, evidence metadata and
    #    actual Git changes.  Applicability is explicit:
    #      * a configured repository is always mandatory — missing/inaccessible
    #        checkout is blocked and never bypasses verification;
    #      * only a legacy project with no repository integration (and no
    #        repository claim in evidence) is not applicable, and it is never
    #        reported as verified.
    repo_claim = payload.get("repository") if isinstance(payload, dict) else None
    if not repo_configured and repo_claim is None:
        gates.append({
            "key": "repository_verification",
            "status": "not_applicable",
            "applicable": False,
            "repository_status": "not_applicable",
            "details": "project has no connected repository; repository verification does not apply",
        })
    elif checkout is None:
        gates.append({
            "key": "repository_verification",
            "status": "fail",
            "applicable": True,
            "repository_status": "blocked",
            "verification_status": "blocked",
            "blocked": True,
            "details": (
                "repository verification blocked: "
                + ("; ".join(identity.get("reasons", [])[:3])
                   or "repository checkout is not available in the workspace")
            ),
        })
    elif identity["status"] == "blocked":
        gates.append({
            "key": "repository_verification",
            "status": "fail",
            "applicable": True,
            "repository_status": "blocked",
            "verification_status": "blocked",
            "blocked": True,
            "details": "repository verification blocked: " + "; ".join(identity.get("reasons", [])[:3]),
        })
    else:
        repo_problems: list[str] = []
        if identity["status"] != "verified":
            repo_problems.append(
                f"repository status is {identity['status']}: " + "; ".join(identity["reasons"][:3])
            )
        if not isinstance(repo_claim, dict):
            repo_problems.append(
                "completion evidence does not include repository state (repository.commit_sha, branch)"
            )
        else:
            repo_problems.extend(repo_verify.validate_evidence_repository(db, project, payload))
        reported: list[str] = []
        for task in stage_tasks(db, project.id, stage.key):
            dlv = db.query(TaskDeliverable).filter_by(task_id=task.id).first()
            if dlv:
                reported.extend(f for f in (dlv.files_changed or []) if f and "MISSING:" not in f)
        change_check = repo_verify.verify_reported_changes(
            project, reported, base_sha=identity.get("pinned_commit_sha")
        )
        if change_check["status"] != "verified":
            repo_problems.append(change_check["reason"] or "reported changes do not match Git")
        gates.append({
            "key": "repository_verification",
            "status": "pass" if not repo_problems else "fail",
            "applicable": True,
            "repository_status": identity["status"],
            "verification_status": identity["status"],
            "blocked": False,
            "details": (
                "repository identity, pinned commit, evidence metadata and Git changes verified"
                if not repo_problems else "; ".join(repo_problems)
            ),
            "head_sha": identity["head_sha"],
            "pinned_commit_sha": identity["pinned_commit_sha"],
            "stale": identity["stale"],
            "unreported_changes": change_check["unreported_changes"],
        })

    return gates


def _coverage_threshold() -> float:
    import os as _os
    try:
        value = float(_os.environ.get("REQUIREMENT_COVERAGE_THRESHOLD", "0.8"))
    except (TypeError, ValueError):
        value = 0.8
    return max(0.0, min(1.0, value))


def gate_passed(gate: dict[str, Any]) -> bool:
    """A gate counts as satisfied when it passes or genuinely does not apply."""
    return gate["status"] == "pass" or gate.get("applicable") is False


def quality_blockers(db: Session, project: Project, phase_number: int,
                     *, payload: dict[str, Any] | None = None) -> list[str]:
    """Human-readable reasons a phase may not complete yet."""
    out = []
    for gate in evaluate_quality_gates(db, project, phase_number, payload=payload):
        if not gate_passed(gate):
            out.append(f"{gate['key']}: {gate['details']}")
    return out
