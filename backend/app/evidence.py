"""Machine-readable completion evidence model and validation."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from .models import Agent, CompletionEvidence, Task, TaskExecution, now_ms

PASS_STATUSES = {"pass", "passed", "verified", "ok"}
SEVERITIES = {"none", "low", "medium", "high", "critical"}

REQUIRED_SECTIONS = (
    "requirement_coverage",
    "architecture_consistency",
    "api_schema_consistency",
    "test_report",
    "security_findings",
    "independent_code_review",
    "documentation_completeness",
    "deployment_package_verification",
    "docker_compose_verification",
    "residual_known_limitations",
)


def _is_pass(section: Any) -> bool:
    return isinstance(section, dict) and str(section.get("status", "")).lower() in PASS_STATUSES


def validate_evidence(payload: Any, implementers: Any = None) -> list[str]:
    """Return a list of evidence errors. An empty list means complete evidence.

    ``implementers`` is an optional list of agent keys/names that implemented
    the phase. When provided, an independent code review by one of those agents
    is rejected: an agent may not approve its own work.
    """
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["evidence payload must be a JSON object"]
    if payload.get("schema_version", 1) != 1:
        errors.append("schema_version must be 1")
    for key in REQUIRED_SECTIONS:
        if key == "residual_known_limitations":
            if key not in payload or payload[key] is None:
                errors.append(f"missing section: {key}")
            continue
        if key not in payload or payload[key] in (None, "", [], {}):
            errors.append(f"missing section: {key}")
    for key in REQUIRED_SECTIONS[:-1]:
        if key not in payload or key == "residual_known_limitations":
            continue
        if key == "independent_code_review":
            review = payload.get(key)
            verdict = str(review.get("verdict", "")).lower() if isinstance(review, dict) else ""
            if not (_is_pass(review) or verdict in {"pass", "passed", "approve", "approved"}):
                errors.append("independent_code_review must report a passing verdict")
            continue
        if not _is_pass(payload.get(key)):
            errors.append(f"{key} must report a passing status")
    test_report = payload.get("test_report")
    if isinstance(test_report, dict):
        if not str(test_report.get("command") or "").strip():
            errors.append("test_report.command is required")
        if not str(test_report.get("output") or "").strip():
            errors.append("test_report.output is required")
        if test_report.get("exit_code", 0) != 0:
            errors.append("test_report.exit_code must be 0")
    security = payload.get("security_findings")
    if isinstance(security, dict):
        severity = str(security.get("severity", "")).lower()
        if severity not in SEVERITIES:
            errors.append("security_findings.severity must be none, low, medium, high or critical")
        if not isinstance(security.get("findings"), list):
            errors.append("security_findings.findings must be a list")
    review = payload.get("independent_code_review")
    if isinstance(review, dict):
        verdict = str(review.get("verdict", "")).lower()
        if verdict not in {"pass", "passed", "approve", "approved"}:
            errors.append("independent_code_review.verdict must be pass or approved")
        if not str(review.get("reviewer") or "").strip():
            errors.append("independent_code_review.reviewer is required")
        reviewer = str(review.get("reviewer") or "").strip().lower()
        impl = {str(x).strip().lower() for x in (implementers or []) if str(x).strip()}
        for field in ("implementer", "implemented_by", "author", "author_agent"):
            value = review.get(field)
            if value is not None and str(value).strip():
                impl.add(str(value).strip().lower())
        if reviewer and reviewer in impl:
            errors.append(
                "independent_code_review.reviewer must not be the implementer "
                "(no self-approval)"
            )
    limitations = payload.get("residual_known_limitations")
    if not isinstance(limitations, list):
        errors.append("residual_known_limitations must be a list")
    elif any(not isinstance(item, str) for item in limitations):
        errors.append("residual_known_limitations must contain strings")
    return errors


# ---------------------------------------------------------------------------
# Phase 7.1: trusted-context evidence authenticity validation
# ---------------------------------------------------------------------------

_SUCCESS_EXECUTION_STATUSES = {"succeeded", "completed", "success", "passed"}
_SECURITY_VERIFICATION_KINDS = {"executed_check", "reviewed_report", "assertion", "unverified"}
_TRUSTED_SECURITY_KINDS = {"executed_check", "reviewed_report"}


def _sha_matches(claimed: Any, actual: Any) -> bool:
    if not claimed or not actual:
        return False
    c = str(claimed).strip().lower()
    a = str(actual).strip().lower()
    if len(c) < 7:
        return c == a
    return a.startswith(c) or c.startswith(a)


def _matching_commit(claimed: Any, repository_state: dict[str, Any] | None) -> bool:
    if not repository_state:
        return True
    return _sha_matches(claimed, repository_state.get("head_sha")) or _sha_matches(
        claimed, repository_state.get("pinned_commit_sha")
    )


def _execution_lookup(db: Session, project_id: str, execution_id: Any):
    exe = db.query(TaskExecution).filter_by(id=str(execution_id)).first()
    if exe is None:
        return None, None, "execution reference not found"
    task = db.query(Task).filter_by(id=exe.task_id).first()
    if task is None or task.project_id != project_id:
        return None, None, "execution reference does not belong to this project"
    if exe.status not in _SUCCESS_EXECUTION_STATUSES:
        return None, None, f"execution status is '{exe.status}', not a successful execution"
    if exe.state is not None and exe.state != "completed":
        return None, None, f"execution state is '{exe.state}', not completed"
    return exe, task, None


def _task_belongs(db: Session, project_id: str, phase_key: str | None, task_id: Any) -> bool:
    task = db.query(Task).filter_by(id=str(task_id)).first()
    if task is None or task.project_id != project_id:
        return False
    if phase_key and task.phase != phase_key:
        return False
    return True


def validate_review_context(db: Session, project_id: str, phase_key: str | None,
                            review: Any, implementers: Any = None,
                            trusted_identity: dict[str, Any] | None = None,
                            repository_state: dict[str, Any] | None = None) -> list[str]:
    """Validate reviewer identity and review freshness against trusted context."""
    problems: list[str] = []
    if not isinstance(review, dict):
        return problems
    if review.get("task_id") and not _task_belongs(db, project_id, phase_key, review["task_id"]):
        problems.append("independent_code_review.task_id does not belong to this project/phase")
    reviewer = str(review.get("reviewer") or "").strip().lower()
    impl = {str(x).strip().lower() for x in (implementers or []) if str(x).strip()}
    trusted = trusted_identity or {}
    trusted_keys = {
        str(trusted.get(k) or "").strip().lower()
        for k in ("agent_key", "agent_id", "id", "email")
    } - {""}
    if trusted.get("kind") == "agent":
        if not reviewer:
            problems.append("independent_code_review.reviewer is required")
        elif reviewer not in trusted_keys:
            problems.append("reviewer identity does not match the authenticated agent context")
        if trusted_keys & impl:
            problems.append("the authenticated agent implemented this phase (self-approval is not allowed)")
    execution_id = review.get("execution_id") or review.get("review_execution_id")
    if execution_id:
        exe, _task, err = _execution_lookup(db, project_id, execution_id)
        if err:
            problems.append(f"independent_code_review.execution_id invalid: {err}")
        else:
            agent = db.query(Agent).filter_by(id=exe.agent_id).first() if exe.agent_id else None
            execution_agent = {
                str(v).strip().lower() for v in (
                    agent.agent_key if agent else None,
                    agent.name if agent else None,
                    exe.agent_id,
                ) if v
            }
            if reviewer and execution_agent and reviewer not in execution_agent:
                problems.append(
                    "reviewer identity does not match the agent execution that produced the review"
                )
    claimed_commit = review.get("commit_sha") or review.get("reviewed_commit_sha")
    if repository_state:
        configured = bool(repository_state.get("configured"))
        checkout_exists = bool(repository_state.get("checkout_exists"))
        if checkout_exists:
            if not claimed_commit:
                problems.append(
                    "independent_code_review.commit_sha is required for repository-backed completion"
                )
            elif not _matching_commit(claimed_commit, repository_state):
                problems.append(
                    "independent_code_review.commit_sha does not match the current repository state "
                    "(stale review evidence)"
                )
        elif configured and claimed_commit:
            problems.append(
                "independent_code_review.commit_sha cannot be verified: repository checkout is unavailable"
            )
    return problems


def validate_tests_context(db: Session, project_id: str, phase_key: str | None,
                           test_report: Any,
                           repository_state: dict[str, Any] | None = None) -> list[str]:
    """Connect test evidence to real execution, counts and repository state."""
    problems: list[str] = []
    if not isinstance(test_report, dict):
        return problems
    if test_report.get("task_id") and not _task_belongs(db, project_id, phase_key, test_report["task_id"]):
        problems.append("test_report.task_id does not belong to this project/phase")
    status = str(test_report.get("status") or "").strip().lower()
    passing = status in PASS_STATUSES
    counts: dict[str, int] = {}
    for field in ("passed", "passed_tests", "failed", "failed_tests", "skipped", "skipped_tests"):
        value = test_report.get(field)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            problems.append(f"test_report.{field} must be a non-negative integer")
        else:
            counts[field] = value
    failed_count = counts.get("failed", counts.get("failed_tests", 0))
    if passing and failed_count > 0:
        problems.append("test_report reports failed tests while claiming a passing status")
    for field in ("executed_at", "finished_at", "timestamp"):
        value = test_report.get(field)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            problems.append(f"test_report.{field} must be a timestamp")
        elif isinstance(value, int) and value <= 0:
            problems.append(f"test_report.{field} must be a positive timestamp")
        elif isinstance(value, str) and not value.strip():
            problems.append(f"test_report.{field} must not be empty")
    execution_id = test_report.get("execution_id") or test_report.get("test_execution_id")
    repository_backed = bool(repository_state and repository_state.get("checkout_exists"))
    if execution_id:
        _exe, _task, err = _execution_lookup(db, project_id, execution_id)
        if err:
            problems.append(f"test_report.execution_id invalid: {err}")
    elif repository_backed:
        problems.append("test_report.execution_id is required for repository-backed completion")
    claimed_commit = test_report.get("commit_sha")
    if repository_state and repository_state.get("configured"):
        checkout_exists = bool(repository_state.get("checkout_exists"))
        if checkout_exists:
            if not claimed_commit:
                problems.append("test_report.commit_sha is required for repository-backed completion")
            elif not _matching_commit(claimed_commit, repository_state):
                problems.append(
                    "test_report.commit_sha does not match the current repository state "
                    "(stale or fabricated test result)"
                )
        elif claimed_commit and not _matching_commit(claimed_commit, repository_state):
            problems.append("test_report.commit_sha cannot be verified: repository checkout is unavailable")
    return problems


def validate_security_context(security: Any,
                              repository_state: dict[str, Any] | None = None) -> list[str]:
    """Separate executed checks and reviewed reports from agent assertions."""
    problems: list[str] = []
    if not isinstance(security, dict):
        return problems
    method = security.get("verification") or security.get("method") or security.get("evidence_type")
    if method is not None and str(method) not in _SECURITY_VERIFICATION_KINDS:
        problems.append(
            "security_findings.verification must be executed_check, reviewed_report or assertion"
        )
    if repository_state and repository_state.get("checkout_exists"):
        if str(method or "") not in _TRUSTED_SECURITY_KINDS:
            problems.append(
                "security evidence is an unverified agent assertion; an executed security check "
                "or reviewed security report is required for repository-backed completion"
            )
    return problems


def validate_evidence_context(db: Session, project_id: str, phase_number: int | None,
                              phase_key: str | None, payload: Any,
                              implementers: Any = None,
                              trusted_identity: dict[str, Any] | None = None,
                              repository_state: dict[str, Any] | None = None) -> list[str]:
    """Validate evidence identity, review, test and security claims against DB/Git state."""
    if not isinstance(payload, dict):
        return []
    problems: list[str] = []
    if payload.get("project_id") not in (None, "") and str(payload.get("project_id")) != project_id:
        problems.append("evidence project_id does not match this project")
    if phase_number is not None and payload.get("phase_number") not in (None, ""):
        try:
            claimed_phase = int(payload.get("phase_number"))
        except (TypeError, ValueError):
            claimed_phase = None
        if claimed_phase != phase_number:
            problems.append("evidence phase_number does not match the target phase")
    if phase_key and payload.get("phase_key") not in (None, "") and payload.get("phase_key") != phase_key:
        problems.append("evidence phase_key does not match the target phase")
    repository = payload.get("repository")
    if isinstance(repository, dict):
        if repository.get("project_id") not in (None, "") and str(repository.get("project_id")) != project_id:
            problems.append("repository.project_id does not match this project")
        if phase_number is not None and repository.get("phase_number") not in (None, ""):
            try:
                repo_phase = int(repository.get("phase_number"))
            except (TypeError, ValueError):
                repo_phase = None
            if repo_phase != phase_number:
                problems.append("repository.phase_number does not match the target phase")
    problems.extend(validate_review_context(
        db, project_id, phase_key, payload.get("independent_code_review"),
        implementers=implementers, trusted_identity=trusted_identity,
        repository_state=repository_state,
    ))
    problems.extend(validate_tests_context(
        db, project_id, phase_key, payload.get("test_report"),
        repository_state=repository_state,
    ))
    problems.extend(validate_security_context(
        payload.get("security_findings"), repository_state=repository_state,
    ))
    return problems


def record_evidence(
    db: Session,
    *,
    project_id: str,
    phase_number: int | None,
    phase_key: str | None,
    payload: dict[str, Any],
    created_by: str,
    implementers: Any = None,
    extra_errors: list[str] | None = None,
) -> CompletionEvidence:
    errors = validate_evidence(payload, implementers=implementers)
    if extra_errors:
        errors.extend(str(e) for e in extra_errors if str(e).strip())
    row = CompletionEvidence(
        project_id=project_id,
        phase_number=phase_number,
        phase_key=phase_key,
        payload=payload,
        valid=not errors,
        validation_errors=errors,
        created_by=created_by,
        created_at=now_ms(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def has_valid_evidence(db: Session, project_id: str, phase_number: int) -> bool:
    return (
        db.query(CompletionEvidence.id)
        .filter(
            CompletionEvidence.project_id == project_id,
            CompletionEvidence.phase_number == phase_number,
            CompletionEvidence.valid.is_(True),
        )
        .first()
        is not None
    )


def evidence_public(row: CompletionEvidence) -> dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "phase_number": row.phase_number,
        "phase_key": row.phase_key,
        "payload": row.payload,
        "valid": bool(row.valid),
        "validation_errors": row.validation_errors or [],
        "created_by": row.created_by,
        "created_at": row.created_at,
    }
