"""Authority matrix API (read for CEO/auditor, guarded CEO mutations)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth.deps import require_ceo, require_ceo_or_auditor
from ..db import get_db
from .authority import decision_for, list_rules, rule_public, update_rule

router = APIRouter(prefix="/api/governance/authority", tags=["governance"])


class AuthorityPatch(BaseModel):
    enabled: Optional[bool] = None
    decision_level: Optional[str] = None
    description: Optional[str] = None


class ResolveRequest(BaseModel):
    scope: str
    subject: str
    context: Optional[dict] = None


@router.get("")
def read_rules(request: Request, db: Session = Depends(get_db)):
    require_ceo_or_auditor(request)
    return [rule_public(r) for r in list_rules(db)]


@router.post("/resolve")
def resolve(request: Request, payload: ResolveRequest, db: Session = Depends(get_db)):
    require_ceo_or_auditor(request)
    return decision_for(db, payload.scope, payload.subject, context=payload.context)


@router.patch("/{rule_id}")
def patch_rule(
    rule_id: str,
    payload: AuthorityPatch,
    request: Request,
    db: Session = Depends(get_db),
):
    principal = require_ceo(request)
    try:
        row = update_rule(
            db,
            rule_id,
            actor=principal.email or principal.id,
            enabled=payload.enabled,
            decision_level=payload.decision_level,
            description=payload.description,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return rule_public(row)
