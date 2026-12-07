"""Decision-log API: shared CTO decision centre and query escalation."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth.deps import require_authenticated, require_read_principal
from ..db import get_db
from ..models import Setting
from .service import (
    create_proposal,
    decision_centre,
    escalate_stale_questions,
    list_decisions,
    public,
    resolve_decision,
    resolve_open_questions,
)

router = APIRouter(prefix="/api/decisions", tags=["decisions"])

DEFAULT_QUERY_TIMEOUT_S = 900


def _query_timeout(db: Session) -> int:
    row = db.get(Setting, "query_resolution")
    value = (row.value or {}) if row else {}
    try:
        return max(1, int(value.get("timeout_s", DEFAULT_QUERY_TIMEOUT_S)))
    except (TypeError, ValueError):
        return DEFAULT_QUERY_TIMEOUT_S


class DecisionCreate(BaseModel):
    title: str
    body: str = ""
    kind: str = "technical"
    project_id: Optional[str] = None
    source_question_id: Optional[str] = None
    source_task_id: Optional[str] = None
    # Set when an existing final decision must be changed. The old decision
    # is marked superseded only when the replacement is published.
    supersedes_id: Optional[str] = None


class DecisionResolve(BaseModel):
    selected_decision: str
    rationale: str = ""
    alternatives: list[str] = []
    risk_assessment: dict = {}
    instructions: str = ""
    status: str = "accepted"


class EscalateRequest(BaseModel):
    timeout_s: Optional[int] = None


@router.get("")
def read_decisions(
    request: Request,
    project_id: Optional[str] = None,
    status: Optional[str] = None,
    kind: Optional[str] = None,
    db: Session = Depends(get_db),
):
    require_read_principal(request)
    return [public(r) for r in list_decisions(db, project_id=project_id, status=status, kind=kind)]


@router.get("/centre")
def read_decision_centre(
    request: Request,
    project_id: Optional[str] = None,
    department: Optional[str] = None,
    agent_id: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """AI Executive Decision Centre: informational, never an approval queue."""
    require_read_principal(request)
    return decision_centre(
        db,
        project_id=project_id,
        department=department,
        agent_id=agent_id,
        category=category,
        status=status,
    )


@router.post("/resolve-open")
def resolve_open(
    request: Request,
    project_id: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Trigger the central autonomous resolver for all open questions."""
    principal = require_authenticated(request)
    actor_type, actor_id = principal.actor()
    created = resolve_open_questions(db, project_id=project_id, actor_id=actor_id)
    return {"resolved": len(created), "decisions": [public(r) for r in created]}


@router.post("")
def propose_decision(
    payload: DecisionCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    principal = require_authenticated(request)
    actor_type, actor_id = principal.actor()
    try:
        row = create_proposal(
            db,
            title=payload.title,
            body=payload.body,
            kind=payload.kind,
            project_id=payload.project_id,
            requested_by_agent_id=principal.agent_id if principal.kind == "agent" else None,
            source_question_id=payload.source_question_id,
            source_task_id=payload.source_task_id,
            supersedes_id=payload.supersedes_id,
            actor_type=actor_type,
            actor_id=actor_id,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return public(row)


@router.post("/escalate-stale")
def escalate(
    payload: EscalateRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Configurable timeout → escalation to the CTO decision queue."""
    principal = require_authenticated(request)
    actor_type, actor_id = principal.actor()
    timeout = payload.timeout_s if payload.timeout_s is not None else _query_timeout(db)
    created = escalate_stale_questions(db, timeout_s=timeout, actor_id=actor_id)
    return {"created": len(created), "timeout_s": timeout,
            "decisions": [public(r) for r in created]}


@router.post("/{decision_id}/resolve")
def resolve(
    decision_id: str,
    payload: DecisionResolve,
    request: Request,
    db: Session = Depends(get_db),
):
    principal = require_authenticated(request)
    actor_type, actor_id = principal.actor()
    decided_by = principal.email or principal.agent_key or principal.id
    try:
        row = resolve_decision(
            db,
            decision_id,
            decided_by=decided_by,
            actor_type=actor_type,
            selected_decision=payload.selected_decision,
            rationale=payload.rationale,
            alternatives=payload.alternatives,
            risk_assessment=payload.risk_assessment,
            instructions=payload.instructions,
            status=payload.status,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return public(row)
