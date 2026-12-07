"""Read-only historical approval archive.

The human CEO approval workflow has been removed. Approval rows are retained
for audit/history only; new routine work never creates a pending human gate.
All live decisions are made through the AI Executive Decision Centre
(``/api/decisions``).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Approval, Project

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


@router.get("")
def list_approvals(status: str | None = None, project_id: str | None = None,
                   kind: str | None = None, db: Session = Depends(get_db)):
    """Historical archive (read-only). No pending human queue exists."""
    q = db.query(Approval)
    if status:
        q = q.filter(Approval.status == status)
    if project_id:
        q = q.filter(Approval.project_id == project_id)
    if kind:
        q = q.filter(Approval.kind == kind)
    rows = q.order_by(Approval.created_at.desc()).all()
    out = []
    for a in rows:
        d = {c.name: getattr(a, c.name) for c in a.__table__.columns}
        proj = db.query(Project).filter_by(id=a.project_id).first() if a.project_id else None
        d["project_name"] = proj.name if proj else None
        d["historical"] = True
        out.append(d)
    return out


@router.post("/{approval_id}/decide")
def decide(approval_id: str, request: Request):
    """Human approval decisions are no longer part of the workflow."""
    raise HTTPException(
        status_code=410,
        detail=(
            "The human approval workflow has been removed. Decisions are made "
            "autonomously by the CTO / AI Approval Manager via /api/decisions."
        ),
    )
