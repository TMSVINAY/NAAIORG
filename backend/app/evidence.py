"""Machine-readable completion evidence model and validation."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from .models import CompletionEvidence, now_ms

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


def validate_evidence(payload: Any) -> list[str]:
    """Return a list of evidence errors. An empty list means complete evidence."""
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
    limitations = payload.get("residual_known_limitations")
    if not isinstance(limitations, list):
        errors.append("residual_known_limitations must be a list")
    elif any(not isinstance(item, str) for item in limitations):
        errors.append("residual_known_limitations must contain strings")
    return errors


def record_evidence(
    db: Session,
    *,
    project_id: str,
    phase_number: int | None,
    phase_key: str | None,
    payload: dict[str, Any],
    created_by: str,
) -> CompletionEvidence:
    errors = validate_evidence(payload)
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
