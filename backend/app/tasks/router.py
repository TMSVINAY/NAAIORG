"""Task board router."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..activity import emit
from ..db import get_db
from ..models import TASK_STATUSES, Task, TaskDependency, TaskDeliverable, TaskExecution, now_ms

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


@router.get("")
def list_tasks(project_id: str | None = None, status: str | None = None,  # noqa
               phase: str | None = None, db: Session = Depends(get_db)):
    q = db.query(Task)
    if project_id:
        q = q.filter(Task.project_id == project_id)
    if status:
        q = q.filter(Task.status == status)
    if phase:
        q = q.filter(Task.phase == phase)
    return [t for t in q.all()]


def _detail(db: Session, t: Task) -> dict:
    base = {c.name: getattr(t, c.name) for c in t.__table__.columns}
    dep_ids = [d.depends_on_task_id for d in db.query(TaskDependency).filter_by(task_id=t.id).all()]
    deps = []
    for did in dep_ids:
        dt = db.query(Task).filter_by(id=did).first()
        if dt:
            deps.append({"id": dt.id, "task_key": dt.task_key, "status": dt.status})
    exes = (db.query(TaskExecution).filter_by(task_id=t.id)
            .order_by(TaskExecution.attempt).all())
    dels = db.query(TaskDeliverable).filter_by(task_id=t.id).all()
    base["dependencies"] = deps
    base["executions"] = [
        {c.name: getattr(e, c.name) for c in e.__table__.columns} for e in exes
    ]
    base["deliverables"] = [
        {c.name: getattr(d, c.name) for c in d.__table__.columns} for d in dels
    ]
    return base


@router.get("/{task_id}")
def get_task(task_id: str, db: Session = Depends(get_db)):
    t = db.query(Task).filter_by(id=task_id).first()
    if not t:
        raise HTTPException(404, "task not found")
    return _detail(db, t)


class TaskPatch(BaseModel):
    status: str | None = None
    assigned_agent_id: str | None = None
    priority: str | None = None
    blocked_reason: str | None = None
    max_attempts: int | None = None


@router.patch("/{task_id}")
def patch_task(task_id: str, patch: TaskPatch, db: Session = Depends(get_db)):
    t = db.query(Task).filter_by(id=task_id).first()
    if not t:
        raise HTTPException(404, "task not found")
    before = {"status": t.status, "assigned_agent_id": t.assigned_agent_id, "priority": t.priority}

    if patch.status is not None:
        if patch.status not in TASK_STATUSES:
            raise HTTPException(400, f"status must be one of {TASK_STATUSES}")
        t.status = patch.status
        if patch.status in ("backlog", "assigned"):
            t.blocked_reason = None
            if patch.status == "backlog":
                # CEO retry: allow a fresh attempt cycle and clear any retry cooldown.
                t.attempt_count = 0
                t.next_attempt_at = None
                t.ready_at = now_ms()
    if patch.assigned_agent_id is not None:
        t.assigned_agent_id = patch.assigned_agent_id or None
    if patch.priority is not None:
        t.priority = patch.priority
    if patch.blocked_reason is not None:
        t.blocked_reason = patch.blocked_reason
    if patch.max_attempts is not None:
        t.max_attempts = patch.max_attempts

    db.commit()
    emit(db, "task.updated", f"{t.task_key} updated ({before} -> {t.status})",
         project_id=t.project_id, task_id=t.id, payload={"before": before}, commit=True)
    return _detail(db, t)
