"""Machine-readable authority matrix.

The matrix is the single decision point for "can this be automated?". The
organisation is self-governing: the CTO is the highest decision authority and
the AI Approval Manager (Deputy CTO) is the fallback. Unknown *approval*
subjects fail closed to the CTO, never to the human Product Owner, so routine
work can never stall waiting for a human. Only a small set of non-routine
operational safety controls (emergency stop, live backup restore) remain
human-reserved.
"""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy.orm import Session

from ..audit.service import audit
from ..models import AuthorityRule, now_ms

AUTO = "auto"
AI_EXECUTIVE = "ai_executive"
HUMAN_CEO = "human_ceo"
LEVELS = {AUTO, AI_EXECUTIVE, HUMAN_CEO}

# High-impact approval subjects stay protected (they cannot be silently
# disabled or downgraded to "auto"), but they are decided by the AI executive
# hierarchy — CTO first, Deputy CTO as fallback. No human approval gate exists
# in the routine workflow.
AUTONOMOUS_APPROVAL_SUBJECTS = {
    "security_exception",
    "production_deploy",
    "scope_change",
    "approved_requirement_change",
    "financial_commitment",
    "destructive_operation",
}

DEFAULT_RULES: list[dict[str, Any]] = [
    {"scope": "approval", "subject": "security_exception", "decision_level": AI_EXECUTIVE,
     "protected": True, "description": "Security exceptions are decided by the CTO within policy; remediation is mandatory for critical findings."},
    {"scope": "approval", "subject": "production_deploy", "decision_level": AI_EXECUTIVE,
     "protected": True, "description": "Production deployment is authorised by the CTO after automated security, QA and release gates pass."},
    {"scope": "approval", "subject": "scope_change", "decision_level": AI_EXECUTIVE,
     "protected": True, "description": "Scope changes are decided by the CTO against the approved SRS."},
    {"scope": "approval", "subject": "approved_requirement_change", "decision_level": AI_EXECUTIVE,
     "protected": True, "description": "Approved requirement changes are decided by the CTO against the approved SRS."},
    {"scope": "approval", "subject": "financial_commitment", "decision_level": AI_EXECUTIVE,
     "protected": True, "description": "Financial commitments are decided by the CTO within the configured autonomous policy."},
    {"scope": "approval", "subject": "destructive_operation", "decision_level": AI_EXECUTIVE,
     "protected": True, "description": "Destructive operations require CTO authorisation and explicit safeguards."},
    {"scope": "approval", "subject": "milestone", "decision_level": AUTO,
     "description": "Routine milestone approvals are handled automatically."},
    {"scope": "approval", "subject": "question", "decision_level": AUTO,
     "description": "Routine clarification questions are resolved by the central decision workflow."},
    {"scope": "approval", "subject": "analysis", "decision_level": AUTO,
     "description": "Routine analysis approvals are handled automatically."},
    {"scope": "approval", "subject": "architecture", "decision_level": AUTO,
     "description": "Routine architecture approvals are handled automatically."},
    {"scope": "approval", "subject": "documentation", "decision_level": AUTO,
     "description": "Routine documentation approvals are handled automatically."},
    # Non-routine operational safety controls remain human-reserved. They are
    # not part of the development approval workflow.
    {"scope": "operation", "subject": "emergency_stop", "decision_level": HUMAN_CEO,
     "protected": True, "description": "Only a human operator may change the emergency stop."},
    {"scope": "operation", "subject": "backup_restore", "decision_level": HUMAN_CEO,
     "protected": True, "description": "Only a human operator may restore a live backup."},
]


def seed_authority_rules(db: Session) -> dict:
    """Insert missing defaults and migrate legacy human approval gates.

    Existing rows are preserved except for approval subjects that were
    historically reserved for the human CEO. Those are upgraded in place to
    CTO authority so an existing installation stops stalling immediately
    after upgrade. Audit history is untouched.
    """
    created = 0
    migrated = 0
    for spec in DEFAULT_RULES:
        existing = (
            db.query(AuthorityRule)
            .filter_by(scope=spec["scope"], subject=spec["subject"])
            .first()
        )
        if existing is not None:
            continue
        db.add(
            AuthorityRule(
                scope=spec["scope"],
                subject=spec["subject"],
                decision_level=spec["decision_level"],
                allowed_roles=["operator"] if spec["decision_level"] == HUMAN_CEO else [],
                requires_reason=bool(spec.get("protected")),
                max_amount=None,
                enabled=True,
                protected=bool(spec.get("protected")),
                description=spec.get("description", ""),
            )
        )
        created += 1

    # Upgrade any legacy approval rule that still points at a human decision.
    for row in db.query(AuthorityRule).filter_by(scope="approval").all():
        if row.subject in AUTONOMOUS_APPROVAL_SUBJECTS and row.decision_level == HUMAN_CEO:
            row.decision_level = AI_EXECUTIVE
            row.allowed_roles = []
            row.updated_at = now_ms()
            migrated += 1
    if created or migrated:
        db.commit()
    return {"created": created, "migrated": migrated, "total": len(DEFAULT_RULES)}


def list_rules(db: Session) -> list[AuthorityRule]:
    return (
        db.query(AuthorityRule)
        .order_by(AuthorityRule.scope, AuthorityRule.subject)
        .all()
    )


def rule_public(row: AuthorityRule) -> dict:
    return {
        "id": row.id,
        "scope": row.scope,
        "subject": row.subject,
        "decision_level": row.decision_level,
        "allowed_roles": row.allowed_roles or [],
        "requires_reason": bool(row.requires_reason),
        "max_amount": row.max_amount,
        "enabled": bool(row.enabled),
        "protected": bool(row.protected),
        "description": row.description,
        "updated_at": row.updated_at,
    }


def decision_for(
    db: Session,
    scope: str,
    subject: str,
    *,
    context: Optional[dict[str, Any]] = None,
) -> dict:
    """Resolve a decision level. Unknown or disabled rules fail closed to the CTO."""
    row = (
        db.query(AuthorityRule)
        .filter_by(scope=scope, subject=subject, enabled=True)
        .first()
    )
    if row is None:
        return {
            "decision_level": AI_EXECUTIVE,
            "rule_id": None,
            "reason": "no enabled authority rule; defaulting to CTO (AI executive)",
            "allowed_roles": [],
            "requires_reason": True,
        }

    level = row.decision_level
    reason = None
    if row.max_amount is not None and context and context.get("amount") is not None:
        try:
            if float(context["amount"]) > float(row.max_amount):
                level = HUMAN_CEO
                reason = "amount exceeds automatic authority limit"
        except (TypeError, ValueError):
            level = HUMAN_CEO
            reason = "invalid amount; defaulting to human CEO"

    return {
        "decision_level": level,
        "rule_id": row.id,
        "reason": reason,
        "allowed_roles": row.allowed_roles or [],
        "requires_reason": bool(row.requires_reason) or level == HUMAN_CEO,
    }


def can_auto_approve(db: Session, kind: str) -> bool:
    """True when the AI executive hierarchy may resolve this approval kind.

    ``auto`` and ``ai_executive`` both mean "no human approval gate". Only
    explicitly human-reserved operational controls return False.
    """
    return decision_for(db, "approval", kind)["decision_level"] != HUMAN_CEO


def can_ai_decide(db: Session, kind: str) -> bool:
    """Alias with clearer intent for the autonomous workflow."""
    return can_auto_approve(db, kind)


def update_rule(
    db: Session,
    rule_id: str,
    *,
    actor: str,
    enabled: Optional[bool] = None,
    decision_level: Optional[str] = None,
    description: Optional[str] = None,
) -> AuthorityRule:
    row = db.get(AuthorityRule, rule_id)
    if row is None:
        raise LookupError(f"authority rule not found: {rule_id}")
    if decision_level is not None and decision_level not in LEVELS:
        raise ValueError(f"decision_level must be one of {sorted(LEVELS)}")
    if row.protected:
        if decision_level == AUTO:
            raise ValueError("protected rules cannot be set to automatic")
        if enabled is False:
            raise ValueError("protected rules cannot be disabled")
    before = rule_public(row)
    if enabled is not None:
        row.enabled = bool(enabled)
    if decision_level is not None:
        row.decision_level = decision_level
        row.allowed_roles = ["operator"] if decision_level == HUMAN_CEO else []
        row.requires_reason = bool(row.protected) or decision_level == HUMAN_CEO
    if description is not None:
        row.description = description
    row.updated_at = now_ms()
    db.commit()
    db.refresh(row)
    audit(
        db,
        "governance.authority_rule_updated",
        actor_type="human",
        actor_id=actor,
        entity_type="authority_rule",
        entity_id=row.id,
        before=before,
        after=rule_public(row),
        commit=True,
    )
    return row
