"""AgentQuestion router — administrative view of autonomous clarifications.

Routine questions are resolved automatically by the central decision engine.
This endpoint remains for administrators/agents to inspect or override a
question; it is not a human approval gate and is not required for progress.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .activity import emit
from .audit.service import audit
from .auth.deps import get_principal
from .db import get_db
from .models import AgentQuestion, Task, now_ms

router = APIRouter(prefix="/api/questions", tags=["questions"])


@router.get("")
def list_questions(project_id: str | None = None, status: str | None = None,
                   db: Session = Depends(get_db)):
    q = db.query(AgentQuestion)
    if project_id:
        q = q.filter(AgentQuestion.project_id == project_id)
    if status:
        q = q.filter(AgentQuestion.status == status)
    return [{c.name: getattr(r, c.name) for c in r.__table__.columns}
            for r in q.order_by(AgentQuestion.created_at.desc()).all()]


class Answer(BaseModel):
    answer: str
    # Kept for backwards compatibility; the authenticated principal always wins.
    answered_by: str = "operator"


@router.post("/{question_id}/answer")
def answer_question(question_id: str, payload: Answer, request: Request,
                    db: Session = Depends(get_db)):
    principal = get_principal(request)
    if principal is None:
        raise HTTPException(401, "authentication required")
    q = db.query(AgentQuestion).filter_by(id=question_id).first()
    if not q:
        raise HTTPException(404, "question not found")
    if q.status != "open":
        raise HTTPException(409, f"question already {q.status}")
    if not payload.answer.strip():
        raise HTTPException(400, "answer cannot be empty")

    actor_id = principal.email or principal.id
    q.status = "answered"
    q.answer = payload.answer.strip()
    q.answered_by = actor_id
    q.answered_at = now_ms()

    # unblock the task that asked; it will re-run with the answer in context
    if q.task_id:
        t = db.query(Task).filter_by(id=q.task_id).first()
        if t and t.status == "blocked":
            t.status = "backlog"
            t.blocked_reason = None

    db.commit()
    emit(db, "question.answered", "Question answered and task unblocked",
         project_id=q.project_id, task_id=q.task_id, commit=True)
    audit(db, "question.answered", actor_type="human", actor_id=actor_id,
          entity_type="question", entity_id=q.id,
          after={"project_id": q.project_id, "task_id": q.task_id}, commit=True)
    return {c.name: getattr(q, c.name) for c in q.__table__.columns}
