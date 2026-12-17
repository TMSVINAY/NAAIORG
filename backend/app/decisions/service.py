"""Permanent project decision log and autonomous question resolution.

The decision log is the shared, append-only memory for technical and
architectural choices. A final decision is never edited: a different outcome is
recorded as a new decision that explicitly supersedes the previous one. Every
transition is written to the tamper-evident audit chain.

Autonomy model
--------------
The CTO is the highest technical decision authority. The Decision Manager
(Deputy CTO) resolves routine technical questions within delegated policy and
escalates only genuinely high-risk matters to the CTO. Protected subjects
(security, permission, destructive operations, scope changes and phase
boundaries) are never resolved by the Decision Manager. Unknown subjects fail
closed to the CTO, never to the human Product Owner, so no routine work stalls.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..activity import emit
from ..audit.service import audit
from ..governance.authority import AI_EXECUTIVE, HUMAN_CEO, decision_for
from ..models import (
    Agent,
    AgentQuestion,
    Decision,
    Department,
    Project,
    Setting,
    Task,
    new_id,
    now_ms,
)
from ..notifications.service import notify_major

DECISION_STATUSES = ("proposed", "accepted", "rejected", "superseded")

# Decision kinds that map onto an authority subject. High-impact subjects are
# protected but decided by the CTO (never a human gate).
KIND_TO_AUTHORITY_SUBJECT: dict[str, str] = {
    "security": "security_exception",
    "deployment": "production_deploy",
    "scope": "scope_change",
    "requirement": "approved_requirement_change",
    "financial": "financial_commitment",
    "destructive": "destructive_operation",
}

HIGH_RISK_KINDS = {"security", "deployment", "scope", "requirement", "financial",
                   "destructive", "architecture"}

MAJOR_DECISION_KINDS = {"architecture", "security", "deployment", "destructive"}

DECISION_MANAGER = "decision-manager"
LEGACY_DECISION_MANAGER = "approval-manager"

# Subjects the Decision Manager may never decide. They need the CTO, and a
# phase boundary needs the user. No agent may advance a phase.
PROTECTED_KINDS = {
    "security",
    "permission",
    "deployment",
    "scope",
    "requirement",
    "financial",
    "destructive",
    "phase_boundary",
}


def public(row: Decision) -> dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "seq": row.seq,
        "kind": row.kind,
        "status": row.status,
        "title": row.title,
        "body": row.body,
        "requested_by_agent_id": row.requested_by_agent_id,
        "source_question_id": row.source_question_id,
        "source_task_id": row.source_task_id,
        "authority_level": row.authority_level,
        "decision_level": row.decision_level,
        "phase": row.phase,
        "confidence": row.confidence,
        "impact": row.impact,
        "result": row.result,
        "selected_decision": row.selected_decision,
        "rationale": row.rationale,
        "alternatives": row.alternatives or [],
        "risk_assessment": row.risk_assessment or {},
        "instructions": row.instructions,
        "supersedes_id": row.supersedes_id,
        "decided_by": row.decided_by,
        "decided_at": row.decided_at,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def list_decisions(
    db: Session,
    *,
    project_id: Optional[str] = None,
    status: Optional[str] = None,
    kind: Optional[str] = None,
    limit: int = 500,
) -> list[Decision]:
    q = db.query(Decision)
    if project_id:
        q = q.filter(Decision.project_id == project_id)
    if status:
        q = q.filter(Decision.status == status)
    if kind:
        q = q.filter(Decision.kind == kind)
    return q.order_by(Decision.created_at.desc(), Decision.seq.desc()).limit(max(1, min(limit, 2000))).all()


def authority_for(db: Session, kind: str) -> dict[str, Any]:
    """Resolve who may make a decision of this kind. Fail closed to the CTO."""
    subject = KIND_TO_AUTHORITY_SUBJECT.get(kind)
    if subject is not None:
        return decision_for(db, "approval", subject)
    # In-scope technical, architecture, process and question decisions are
    # made by the highest-authority AI decision maker (the CTO) automatically.
    return {
        "decision_level": AI_EXECUTIVE,
        "rule_id": None,
        "reason": "in-scope technical decision; CTO authority",
        "allowed_roles": [],
        "requires_reason": True,
    }


def _governance(db: Session) -> dict[str, Any]:
    row = db.get(Setting, "governance")
    return dict(row.value or {}) if row else {}


def cto_available(db: Session) -> bool:
    return _governance(db).get("cto_available", True) is not False


def decision_owner(db: Session, kind: str) -> str:
    """Return the executive key that should own this decision.

    Routine technical questions go to the AI Approval Manager. High-risk or
    architectural questions go to the CTO. If the CTO is unavailable the
    Deputy CTO acts as fallback.
    """
    if not cto_available(db):
        return DECISION_MANAGER
    return "cto" if kind in HIGH_RISK_KINDS else DECISION_MANAGER


def _classify_question(text: str) -> str:
    t = (text or "").lower()
    if any(w in t for w in ("next phase", "next stage", "advance phase", "advance stage",
                            "start phase", "start stage", "phase boundary")):
        return "phase_boundary"
    if any(w in t for w in ("permission", "write scope", "shell access", "file claim")):
        return "permission"
    if any(w in t for w in ("security", "vulnerab", "secret", "owasp", "exploit", "auth bypass")):
        return "security"
    if any(w in t for w in ("deploy", "production", "release", "rollback", "staging")):
        return "deployment"
    if any(w in t for w in ("scope", "requirement", "acceptance criteria", "feature change")):
        return "scope"
    if any(w in t for w in ("architecture", "technology", "framework", "stack", "database",
                            "schema", "api design", "ui/ux", "design system")):
        return "architecture"
    if any(w in t for w in ("financial", "budget", "cost", "purchase", "license fee")):
        return "financial"
    if any(w in t for w in ("delete", "drop", "destructive", "wipe", "irreversible")):
        return "destructive"
    return "technical"


def _workspace_context(db: Session, project_id: Optional[str]) -> str:
    """Best-effort search of the approved SRS/architecture for rationale."""
    if not project_id:
        return ""
    project = db.get(Project, project_id)
    if project is None or not project.workspace_path:
        return ""
    ws = Path(project.workspace_path)
    candidates = [
        ws / "requirements" / "srs.md",
        ws / "product-management" / "scope.md",
        ws / "architecture" / "system-design.md",
        ws / "architecture" / "api-spec.md",
        ws / "database" / "schema.md",
    ]
    chunks: list[str] = []
    for path in candidates:
        try:
            if path.exists() and path.is_file():
                text = path.read_text(encoding="utf-8", errors="ignore").strip()
                if text:
                    chunks.append(f"{path.name}: {text[:1200]}")
        except OSError:
            continue
    return "\n".join(chunks)


def _prior_decision(db: Session, project_id: Optional[str], kind: str) -> Optional[Decision]:
    q = db.query(Decision).filter(Decision.status == "accepted")
    if project_id:
        q = q.filter(Decision.project_id == project_id)
    row = q.filter(Decision.kind == kind).order_by(Decision.seq.desc()).first()
    if row is None and project_id:
        row = (db.query(Decision).filter(Decision.project_id == project_id,
                                         Decision.status == "accepted")
               .order_by(Decision.seq.desc()).first())
    return row


def create_proposal(
    db: Session,
    *,
    title: str,
    body: str = "",
    kind: str = "technical",
    project_id: Optional[str] = None,
    phase: Optional[str] = None,
    requested_by_agent_id: Optional[str] = None,
    source_question_id: Optional[str] = None,
    source_task_id: Optional[str] = None,
    supersedes_id: Optional[str] = None,
    confidence: Optional[str] = None,
    impact: Optional[str] = None,
    actor_type: str = "agent",
    actor_id: str = "system",
) -> Decision:
    """Record a proposal or a change request. Never modifies a final decision."""
    title = (title or "").strip()
    if not title:
        raise ValueError("title is required")
    if project_id is not None and db.get(Project, project_id) is None:
        raise LookupError(f"project not found: {project_id}")
    if supersedes_id is not None:
        previous = db.get(Decision, supersedes_id)
        if previous is None:
            raise LookupError(f"decision not found: {supersedes_id}")
        if previous.status != "accepted":
            raise ValueError("only a final decision can be superseded")
        if project_id is not None and previous.project_id != project_id:
            raise ValueError("superseded decision belongs to another project")

    seq = int(
        db.query(func.max(Decision.seq))
        .filter(Decision.project_id == project_id)
        .scalar()
        or 0
    ) + 1
    authority = authority_for(db, kind)
    # Derive phase from the source task when not explicitly provided.
    if phase is None and source_task_id:
        task = db.get(Task, source_task_id)
        if task is not None:
            phase = task.phase
    row = Decision(
        id=new_id("dec"),
        project_id=project_id,
        seq=seq,
        kind=kind,
        status="proposed",
        title=title,
        body=body,
        requested_by_agent_id=requested_by_agent_id,
        source_question_id=source_question_id,
        source_task_id=source_task_id,
        authority_level=actor_type if actor_type in ("agent", "human") else "agent",
        decision_level=authority["decision_level"],
        supersedes_id=supersedes_id,
        phase=phase,
        confidence=confidence,
        impact=impact,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    emit(
        db,
        "decision.proposed",
        f"Decision proposal #{row.seq}: {row.title}",
        project_id=project_id,
        agent_id=requested_by_agent_id,
        task_id=source_task_id,
        payload={"decision_id": row.id, "kind": kind, "status": row.status},
    )
    audit(
        db,
        "decision.proposed",
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="decision",
        entity_id=row.id,
        after=public(row),
        commit=True,
    )
    return row


def resolve_decision(
    db: Session,
    decision_id: str,
    *,
    decided_by: str,
    actor_type: str,
    selected_decision: str,
    rationale: str = "",
    alternatives: Optional[list[str]] = None,
    risk_assessment: Optional[dict[str, Any]] = None,
    instructions: str = "",
    status: str = "accepted",
    authority_level: Optional[str] = None,
    confidence: Optional[str] = None,
    impact: Optional[str] = None,
    result: Optional[str] = None,
) -> Decision:
    """Publish a final decision and, where applicable, answer the asking agent."""
    if status not in ("accepted", "rejected"):
        raise ValueError("status must be accepted or rejected")
    selected_decision = (selected_decision or "").strip()
    if not selected_decision:
        raise ValueError("selected_decision is required")
    row = db.get(Decision, decision_id)
    if row is None:
        raise LookupError(f"decision not found: {decision_id}")
    if row.status != "proposed":
        raise ValueError(f"decision already {row.status}")

    if row.kind in PROTECTED_KINDS:
        if row.kind == "phase_boundary" and actor_type != "human":
            raise ValueError("a phase boundary is decided by the user, not by an agent")
        if actor_type != "human" and decided_by not in ("cto",):
            raise ValueError(
                f"decision kind '{row.kind}' is protected; only the CTO may decide it")

    # Only genuinely human-reserved operational subjects fail closed. All
    # development approval subjects are now CTO authority.
    authority = authority_for(db, row.kind)
    if authority["decision_level"] == HUMAN_CEO and actor_type != "human":
        raise ValueError(
            f"decision kind '{row.kind}' is reserved for a human operator"
        )

    before = public(row)
    row.selected_decision = selected_decision
    row.rationale = rationale
    row.alternatives = list(alternatives or [])
    row.risk_assessment = dict(risk_assessment or {})
    row.instructions = instructions
    if confidence is not None:
        row.confidence = confidence
    if impact is not None:
        row.impact = impact
    if result is not None:
        row.result = result
    row.status = status
    row.decision_level = authority["decision_level"]
    if authority_level:
        row.authority_level = authority_level
    elif decided_by.startswith("deputy:"):
        row.authority_level = "deputy_fallback"
    elif actor_type == "agent":
        row.authority_level = "ai_executive"
    else:
        row.authority_level = "human_operator"
    row.decided_by = decided_by
    row.decided_at = now_ms()

    if row.supersedes_id and status == "accepted":
        previous = db.get(Decision, row.supersedes_id)
        if previous is not None and previous.status == "accepted":
            previous.status = "superseded"

    # Query resolution: a decision answers the question that raised it and
    # unblocks the task, so no agent waits indefinitely for a reply.
    if row.source_question_id:
        q = db.get(AgentQuestion, row.source_question_id)
        if q is not None and q.status == "open":
            q.status = "answered"
            q.answer = selected_decision + (f"\nInstructions: {instructions}" if instructions else "")
            q.answered_by = decided_by
            q.answered_at = now_ms()
            if q.task_id:
                task = db.get(Task, q.task_id)
                if task is not None and task.status == "blocked":
                    task.status = "backlog"
                    task.blocked_reason = None

    db.commit()
    db.refresh(row)
    emit(
        db,
        "decision.published",
        f"Decision #{row.seq} {row.status}: {row.title}",
        project_id=row.project_id,
        task_id=row.source_task_id,
        payload={
            "decision_id": row.id,
            "status": row.status,
            "decided_by": row.decided_by,
            "authority_level": row.authority_level,
        },
    )
    audit(
        db,
        "decision.published",
        actor_type=actor_type,
        actor_id=decided_by,
        entity_type="decision",
        entity_id=row.id,
        before=before,
        after=public(row),
        commit=True,
    )

    # Only major decisions surface a notification. Routine technical
    # decisions remain in the audit trail and Decision Centre.
    if row.status == "accepted" and row.kind in MAJOR_DECISION_KINDS:
        category = "security" if row.kind == "security" else (
            "deployment" if row.kind == "deployment" else "decision")
        notify_major(
            db,
            event_key=f"decision.major:{row.id}",
            category=category,
            title=f"Major {row.kind} decision: {row.title}"[:200],
            body=(row.selected_decision or "")[:1000],
            project_id=row.project_id,
            task_id=row.source_task_id,
            href=f"/decisions?decision={row.id}",
            commit=True,
        )
    return row


def auto_resolve_question(
    db: Session,
    question_id: str,
    *,
    actor_id: str = "decision-engine",
) -> Optional[Decision]:
    """Resolve one open agent question through the autonomous hierarchy.

    Search order: existing project decisions → approved SRS/architecture →
    delegated policy. The chosen decision is recorded with rationale and the
    asking task is automatically unblocked. Idempotent.
    """
    q = db.get(AgentQuestion, question_id)
    if q is None or q.status != "open":
        return None
    existing = db.query(Decision).filter(Decision.source_question_id == q.id).first()
    if existing is not None:
        if existing.status == "proposed":
            if existing.kind in PROTECTED_KINDS:
                # Protected subjects wait for the CTO. The Decision Manager
                # never resolves them.
                return existing
            # A stale/escalated question already has a proposal. Resolve it now
            # through the autonomous hierarchy instead of leaving it open.
            owner = decision_owner(db, existing.kind)
            decided_by = owner if cto_available(db) or owner != "cto" else DECISION_MANAGER
            resolve_decision(
                db,
                existing.id,
                decided_by=decided_by,
                actor_type="agent",
                selected_decision=(
                    "Proceed using the approved requirements, architecture and engineering "
                    "standards; choose the simplest in-scope option."
                ),
                rationale=(
                    "Escalated question resolved by the CTO/Deputy CTO within the approved "
                    "baseline. No human input is required and the task is unblocked."
                ),
                alternatives=["Block indefinitely", "Leave the task blocked"],
                risk_assessment={"level": "medium", "basis": "escalated in-scope decision"},
                instructions="Proceed, document the decision, and continue the task.",
                authority_level="ai_executive" if decided_by == "cto" else "deputy_fallback",
                confidence="medium",
                impact="low",
                result="resolved",
            )
        return existing

    text = f"{q.question}\n{q.context or ''}"
    kind = _classify_question(text)
    owner = decision_owner(db, kind)

    if kind in PROTECTED_KINDS:
        # Protected subjects are recorded and escalated, never decided here.
        proposal = create_proposal(
            db,
            title=f"Protected {kind} question: {q.question[:150]}",
            body=q.context or "",
            kind=kind,
            project_id=q.project_id,
            requested_by_agent_id=q.agent_id,
            source_question_id=q.id,
            source_task_id=q.task_id,
            actor_type="agent",
            actor_id=actor_id,
            confidence="low",
            impact="high",
        )
        proposal.decision_level = "cto_review"
        proposal.result = "escalated"
        proposal.authority_level = "protected"
        proposal.risk_assessment = {
            "level": "high",
            "protected": True,
            "escalation_required": True,
            "reason": (f"'{kind}' is a protected subject; the Decision Manager may not "
                       "decide it"),
        }
        proposal.instructions = (
            "CTO review required. No automatic change to permissions, security, "
            "destructive operations or phase boundaries."
        )
        db.commit()
        emit(db, "decision.escalated",
             f"Protected {kind} question escalated for CTO review",
             project_id=q.project_id, agent_id=q.agent_id, task_id=q.task_id,
             payload={"decision_id": proposal.id, "kind": kind, "protected": True},
             commit=True)
        return proposal

    prior = _prior_decision(db, q.project_id, kind)

    if prior is not None:
        selected = prior.selected_decision or "Follow the existing accepted decision."
        rationale = (
            f"Checked the project decision log and found accepted decision "
            f"#{prior.seq} ({prior.title}). Reused it to keep the project "
            f"consistent; no conflicting decision exists."
        )
        instructions = prior.instructions or "Proceed consistently with the accepted decision."
        alternatives = ["Re-open the earlier decision", "Leave the task blocked"]
        risk = {"level": "low", "basis": f"existing decision {prior.id}",
                "confidence": "high"}
    else:
        context = _workspace_context(db, q.project_id)
        excerpt = ""
        if context:
            first = re.split(r"\n+", context.strip())[0]
            excerpt = f" Approved context searched: {first[:400]}"
        selected = (
            "Proceed using the approved requirements, architecture and engineering "
            "standards; choose the simplest option that satisfies the SRS and does "
            "not expand scope."
        )
        rationale = (
            "Searched the approved SRS, project scope, architecture documents and "
            "the decision log. No conflicting decision was found, so the "
            "in-scope option that conforms to the approved baseline and minimises "
            "new risk was selected." + excerpt
        )
        instructions = (
            "Implement the selected approach, document it in the project decision "
            "log, and continue the assigned task without waiting for human input."
        )
        alternatives = ["Defer until more information exists", "Leave the task blocked"]
        risk = {"level": "medium" if kind in HIGH_RISK_KINDS else "low",
                "basis": "policy-conformant in-scope decision",
                "confidence": "medium" if context else "low",
                "evidence": "approved documents searched" if context else "no matching evidence found"}

    proposal = create_proposal(
        db,
        title=f"Resolve query: {q.question[:180]}",
        body=q.context or "",
        kind=kind,
        project_id=q.project_id,
        requested_by_agent_id=q.agent_id,
        source_question_id=q.id,
        source_task_id=q.task_id,
        actor_type="agent",
        actor_id=actor_id,
    )
    decided_by = owner if cto_available(db) or owner != "cto" else DECISION_MANAGER
    authority_level = "ai_executive" if decided_by == "cto" else "deputy_fallback"
    resolve_decision(
        db,
        proposal.id,
        decided_by=decided_by,
        actor_type="agent",
        selected_decision=selected,
        rationale=rationale,
        alternatives=alternatives,
        risk_assessment=risk,
        instructions=instructions,
        authority_level=authority_level,
        confidence=risk.get("confidence") if isinstance(risk, dict) else None,
        impact=risk.get("level") if isinstance(risk, dict) else None,
        result="resolved",
    )
    return proposal


def resolve_open_questions(
    db: Session,
    *,
    project_id: Optional[str] = None,
    limit: int = 100,
    actor_id: str = "decision-engine",
) -> list[Decision]:
    """Resolve every eligible open question. Safe to call on every tick."""
    q = db.query(AgentQuestion).filter(AgentQuestion.status == "open")
    if project_id:
        q = q.filter(AgentQuestion.project_id == project_id)
    rows = q.order_by(AgentQuestion.created_at).limit(max(1, limit)).all()
    out: list[Decision] = []
    for question in rows:
        try:
            decision = auto_resolve_question(db, question.id, actor_id=actor_id)
        except Exception:  # noqa: BLE001 — one bad question must not stop the sweep
            db.rollback()
            continue
        if decision is not None:
            out.append(decision)
    return out


def escalate_stale_questions(
    db: Session, *, timeout_s: int, actor_id: str = "system"
) -> list[Decision]:
    """Turn questions older than the configured timeout into CTO decisions.

    Idempotent: a question that already has a decision record is not proposed
    again. The deputy fallback resolves routine questions; high-risk ones stay
    with the CTO unless the CTO is explicitly unavailable.
    """
    cutoff = now_ms() - max(1, timeout_s) * 1000
    stale = (
        db.query(AgentQuestion)
        .filter(AgentQuestion.status == "open", AgentQuestion.created_at < cutoff)
        .order_by(AgentQuestion.created_at)
        .all()
    )
    created: list[Decision] = []
    deputy = str(_governance(db).get("deputy_cto_agent_key") or DECISION_MANAGER)
    fallback_level = str(_governance(db).get("fallback_decision_level") or "deputy_fallback")

    for q in stale:
        exists = (
            db.query(Decision.id)
            .filter(Decision.source_question_id == q.id)
            .first()
        )
        if exists is not None:
            continue
        proposal = create_proposal(
            db,
            title=f"Escalated query: {q.question[:180]}",
            body=q.context or "",
            kind=_classify_question(f"{q.question}\n{q.context or ''}"),
            project_id=q.project_id,
            requested_by_agent_id=q.agent_id,
            source_question_id=q.id,
            source_task_id=q.task_id,
            actor_type="system",
            actor_id=actor_id,
        )
        created.append(proposal)
        owner = decision_owner(db, proposal.kind)
        if proposal.kind in PROTECTED_KINDS:
            # Keep the proposal open for the CTO; no automatic resolution.
            continue
        if not cto_available(db):
            resolve_decision(
                db,
                proposal.id,
                decided_by=f"deputy:{deputy}",
                actor_type="agent",
                selected_decision="Follow the approved plan and existing documentation",
                rationale=("CTO unavailable; Deputy CTO fallback resolved an in-scope "
                           "question. No human action is required."),
                alternatives=["Wait for the CTO", "Leave the task blocked"],
                risk_assessment={"scope": "in-scope technical decision only"},
                instructions="Proceed with the approved plan; no human action required.",
                authority_level=fallback_level,
                confidence="medium",
                impact="low",
                result="resolved",
            )
        elif owner == DECISION_MANAGER:
            # Routine question: the Decision Manager resolves within delegated policy.
            resolve_decision(
                db,
                proposal.id,
                decided_by=f"deputy:{deputy}",
                actor_type="agent",
                selected_decision="Follow the approved requirements and existing decisions",
                rationale=("Routine in-scope query resolved by the AI Approval Manager "
                           "within delegated policy; no CTO escalation needed."),
                alternatives=["Escalate to CTO", "Leave the task blocked"],
                risk_assessment={"scope": "routine in-scope decision"},
                instructions="Proceed with the approved plan; no human action required.",
                authority_level="deputy_fallback",
                confidence="medium",
                impact="low",
                result="resolved",
            )
    return created


def _agent_by_key(db: Session, key: str) -> Optional[Agent]:
    return db.query(Agent).filter_by(agent_key=key).first()


def _agent_status(db: Session, key: str) -> dict[str, Any]:
    agent = _agent_by_key(db, key)
    if agent is None:
        return {"agent_key": key, "name": key, "status": "not configured",
                "available": False, "last_action": ""}
    return {
        "agent_key": agent.agent_key,
        "name": agent.name,
        "designation": agent.designation,
        "status": agent.status,
        "available": agent.status != "offline",
        "last_action": agent.last_action or "",
        "last_activity_at": agent.last_activity_at,
    }


def decision_centre(
    db: Session,
    *,
    project_id: Optional[str] = None,
    department: Optional[str] = None,
    agent_id: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
) -> dict[str, Any]:
    """Aggregate the AI Executive Decision Centre payload."""
    dept_agent_ids: Optional[set[str]] = None
    if department:
        dept = (db.query(Department).filter_by(key=department).first()
                or db.get(Department, department)
                or db.query(Department).filter_by(name=department).first())
        if dept is not None:
            dept_agent_ids = {a.id for a in db.query(Agent).filter_by(department_id=dept.id).all()}
        else:
            dept_agent_ids = set()

    q = db.query(Decision)
    if project_id:
        q = q.filter(Decision.project_id == project_id)
    if category:
        q = q.filter(Decision.kind == category)
    if status:
        q = q.filter(Decision.status == status)
    if agent_id:
        q = q.filter(Decision.requested_by_agent_id == agent_id)
    rows = q.order_by(Decision.created_at.desc(), Decision.seq.desc()).limit(1000).all()
    if dept_agent_ids is not None:
        rows = [r for r in rows if r.requested_by_agent_id in dept_agent_ids]

    question_q = db.query(AgentQuestion)
    if project_id:
        question_q = question_q.filter(AgentQuestion.project_id == project_id)
    questions = question_q.order_by(AgentQuestion.created_at.desc()).limit(1000).all()
    if dept_agent_ids is not None:
        questions = [x for x in questions if x.agent_id in dept_agent_ids]

    open_questions = [x for x in questions if x.status == "open"]
    auto_resolved = [x for x in questions if x.status == "answered" and (
        (x.answered_by or "").startswith(("cto", "deputy:", DECISION_MANAGER, LEGACY_DECISION_MANAGER, "system"))
        or x.answered_by == "decision-engine"
    )]

    status_counts = Counter(r.status for r in rows)
    executive_counts = Counter(r.decided_by or "unassigned" for r in rows if r.status != "proposed")

    # Potential conflicts: more than one active (accepted/proposed) decision of
    # the same kind for a project.
    by_key: dict[tuple[Optional[str], str], list[Decision]] = defaultdict(list)
    for r in rows:
        if r.status in ("accepted", "proposed"):
            by_key[(r.project_id, r.kind)].append(r)
    conflicts = []
    for (pid, kind), items in by_key.items():
        if len(items) > 1:
            conflicts.append({
                "project_id": pid, "kind": kind,
                "decisions": [public(x) for x in items[:5]],
                "reason": "multiple active decisions of the same category",
            })

    governance = _governance(db)
    timeout_s = 900
    timeout_row = db.get(Setting, "query_resolution")
    if timeout_row and timeout_row.value:
        try:
            timeout_s = max(1, int(timeout_row.value.get("timeout_s", 900)))
        except (TypeError, ValueError):
            pass
    stale_cutoff = now_ms() - timeout_s * 1000
    escalated = [x for x in open_questions if (x.created_at or 0) < stale_cutoff]
    escalated += [r for r in rows if r.status == "proposed" and r.kind in HIGH_RISK_KINDS]

    resolved = [r for r in rows if r.status in ("accepted", "rejected") and r.decided_at and r.created_at]
    avg_resolution_ms = (
        int(sum((r.decided_at or 0) - (r.created_at or 0) for r in resolved) / len(resolved))
        if resolved else 0
    )

    # Autonomous execution snapshot.
    projects_q = db.query(Project)
    if project_id:
        projects_q = projects_q.filter(Project.id == project_id)
    projects = projects_q.all()
    active_projects = [p for p in projects if p.status not in ("completed", "failed", "cancelled", "draft", "awaiting_requirements")]
    task_q = db.query(Task)
    if project_id:
        task_q = task_q.filter(Task.project_id == project_id)
    tasks = task_q.all()
    blocked_tasks = [t for t in tasks if t.status == "blocked"]
    failed_tasks = [t for t in tasks if t.status == "failed"]
    running_agents = db.query(Agent).filter(Agent.status == "working").count()

    owner = "cto" if cto_available(db) else DECISION_MANAGER

    return {
        "cto": _agent_status(db, "cto"),
        "decision_manager": _agent_status(db, DECISION_MANAGER),
        # Kept for older clients. The role is the Decision Manager now.
        "approval_manager": _agent_status(db, DECISION_MANAGER),
        "current_decision_owner": owner,
        "autonomous_execution": {
            "enabled": True,
            "active_projects": len(active_projects),
            "running_agents": running_agents,
            "blocked_tasks": len(blocked_tasks),
            "failed_tasks": len(failed_tasks),
            "open_questions": len(open_questions),
            "cto_available": cto_available(db),
            "deputy_cto_agent_key": governance.get("deputy_cto_agent_key", DECISION_MANAGER),
        },
        "counts": {
            "pending_questions": len(open_questions),
            "auto_resolved_questions": len(auto_resolved),
            "proposed": status_counts.get("proposed", 0),
            "accepted": status_counts.get("accepted", 0),
            "rejected": status_counts.get("rejected", 0),
            "superseded": status_counts.get("superseded", 0),
            "conflicting": len(conflicts),
            "escalated": len(escalated),
            "avg_resolution_ms": avg_resolution_ms,
        },
        "decisions_by_executive": [
            {"decided_by": key, "count": count}
            for key, count in executive_counts.most_common()
        ],
        "conflicting_decisions": conflicts[:20],
        "escalated_technical_issues": [public(r) if isinstance(r, Decision) else {
            "id": r.id, "project_id": r.project_id, "agent_id": r.agent_id,
            "question": r.question, "status": r.status, "created_at": r.created_at,
        } for r in escalated[:20]],
        "pending_questions": [{
            "id": x.id, "project_id": x.project_id, "agent_id": x.agent_id,
            "task_id": x.task_id, "question": x.question, "context": x.context,
            "status": x.status, "created_at": x.created_at,
        } for x in open_questions[:100]],
        "history": [public(r) for r in rows[:200]],
        "filters": {
            "project_id": project_id, "department": department, "agent_id": agent_id,
            "category": category, "status": status,
        },
    }
