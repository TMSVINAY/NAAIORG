"""Dependency-aware task engine with durable execution claiming and retries.

Phase 3 M1: an execution row is created and committed before any OpenCode
session exists, and every lifecycle change goes through
``orchestrator.lifecycle.transition`` (compare-and-set + history row).
"""

from __future__ import annotations

from typing import Iterable, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import Task, TaskDependency, TaskExecution, now_ms
from ..orchestrator.lifecycle import (
    is_terminal,
    occupying_execution,
    record_transition,
    transition,
)


def create_task(db: Session, *, project_id: str, task_key: str, title: str,
                description: str = "", department_id: Optional[str] = None,
                assigned_agent_id: Optional[str] = None, priority: str = "medium",
                phase: Optional[str] = None, depends_on_keys: Iterable[str] = ()) -> Task:
    t = Task(project_id=project_id, task_key=task_key, title=title, description=description,
             department_id=department_id, assigned_agent_id=assigned_agent_id,
             priority=priority, phase=phase, status="backlog", ready_at=now_ms())
    db.add(t)
    db.flush()
    for dep_key in depends_on_keys:
        dep = db.query(Task).filter_by(project_id=project_id, task_key=dep_key).first()
        if dep:
            db.add(TaskDependency(task_id=t.id, depends_on_task_id=dep.id))
    db.commit()
    db.refresh(t)
    return t


def dependencies_done(db: Session, task: Task) -> bool:
    deps = db.query(TaskDependency).filter_by(task_id=task.id).all()
    if not deps:
        return True
    ids = [d.depends_on_task_id for d in deps]
    rows = db.query(Task).filter(Task.id.in_(ids)).all()
    return all(r.status == "completed" for r in rows)


def ready_tasks(db: Session, project_id: str) -> list[Task]:
    tasks = db.query(Task).filter_by(project_id=project_id).all()
    now = now_ms()
    out = []
    for t in tasks:
        if t.status not in ("backlog", "assigned"):
            continue
        # Retry backoff: a task is not dispatchable before its cooldown ends.
        if t.next_attempt_at and t.next_attempt_at > now:
            continue
        if dependencies_done(db, t):
            out.append(t)
    return out


def claim_execution(
    db: Session,
    task: Task,
    agent_id: Optional[str],
    session_id: Optional[str],
    *,
    instance_id: Optional[str] = None,
) -> TaskExecution:
    """Create the durable execution row for one attempt.

    The row is committed before the caller creates an OpenCode session, so a
    crash cannot leave an untracked session. The partial unique index
    ``uq_active_exec`` is the database-level duplicate guard.
    """
    existing = occupying_execution(db, task.id)
    if existing is not None:
        raise RuntimeError(
            f"task {task.task_key} already has an active execution ({existing.id})"
        )

    task.status = "in_progress"
    task.attempt_count = (task.attempt_count or 0) + 1
    task.started_at = task.started_at or now_ms()
    task.next_attempt_at = None
    exe = TaskExecution(
        task_id=task.id,
        agent_id=agent_id,
        session_id=session_id,
        status="running",              # legacy, kept in parallel
        state="pending",
        state_changed_at=now_ms(),
        instance_id=instance_id,
        ownership_epoch=1 if instance_id else 0,
        attempt=task.attempt_count,
        locked_at=now_ms(),
    )
    db.add(exe)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise RuntimeError(
            f"task {task.task_key} already has an active execution "
            "(duplicate execution rejected)"
        ) from None
    db.refresh(exe)

    record_transition(
        db, exe, None, "pending",
        reason_code="claimed", actor="scheduler",
        detail={"agent_id": agent_id, "instance_id": instance_id},
        project_id=task.project_id,
    )
    transition(
        db, exe, "dispatching",
        reason_code="dispatch_started", actor="scheduler",
        detail={"attempt": exe.attempt, "instance_id": instance_id},
        project_id=task.project_id,
    )
    return exe


def complete_execution(db: Session, execution: TaskExecution, summary: str = "",
                      *, owner_instance_id: Optional[str] = None,
                      owner_epoch: Optional[int] = None) -> bool:
    from datetime import datetime, timezone

    if owner_instance_id is None:
        owner_instance_id = getattr(execution, "instance_id", None)
    if owner_epoch is None:
        owner_epoch = getattr(execution, "ownership_epoch", None)

    row = (db.query(TaskExecution.instance_id, TaskExecution.ownership_epoch,
                    TaskExecution.state)
           .filter(TaskExecution.id == execution.id).first())
    if row is None or is_terminal(row.state):
        return False
    # Legacy rows (no instance id) remain mutable for backward compatibility;
    # production rows always carry an instance id and are checked strictly.
    if row.instance_id is not None:
        if row.instance_id != owner_instance_id:
            return False
        if owner_epoch is not None and row.ownership_epoch != owner_epoch:
            return False

    execution.result_summary = summary
    execution.finished_at = int(datetime.now(timezone.utc).timestamp() * 1000)
    task = db.query(Task).filter_by(id=execution.task_id).first()
    moved = transition(
        db, execution, "completed",
        reason_code="execution_succeeded", actor="agent",
        detail={"summary": (summary or "")[:400]},
        task_status=None,
        project_id=task.project_id if task is not None else None,
        commit=False,
        owner_instance_id=owner_instance_id,
        owner_epoch=owner_epoch,
    )
    if not moved:
        db.rollback()
        return False
    if task:
        task.status = "completed"
        task.summary = summary
        task.completed_at = execution.finished_at
        task.next_attempt_at = None
        db.flush()
        # A completed task may unblock dependants: reset their queue-wait clock.
        dependants = db.query(TaskDependency).filter_by(depends_on_task_id=task.id).all()
        for dep in dependants:
            child = db.query(Task).filter_by(id=dep.task_id).first()
            if (child is not None and child.status in ("backlog", "assigned")
                    and dependencies_done(db, child)):
                child.ready_at = task.completed_at
    db.commit()
    return True


def fail_execution(db: Session, execution: TaskExecution, error: str, retry: bool = True,
                   reason_code: str = "execution_failed", *,
                   owner_instance_id: Optional[str] = None,
                   owner_epoch: Optional[int] = None) -> bool:
    from datetime import datetime, timezone

    if owner_instance_id is None:
        owner_instance_id = getattr(execution, "instance_id", None)
    if owner_epoch is None:
        owner_epoch = getattr(execution, "ownership_epoch", None)

    row = (db.query(TaskExecution.instance_id, TaskExecution.ownership_epoch,
                    TaskExecution.state)
           .filter(TaskExecution.id == execution.id).first())
    if row is None or is_terminal(row.state):
        return False
    # Legacy rows (no instance id) remain mutable for backward compatibility;
    # production rows always carry an instance id and are checked strictly.
    if row.instance_id is not None:
        if row.instance_id != owner_instance_id:
            return False
        if owner_epoch is not None and row.ownership_epoch != owner_epoch:
            return False

    execution.error = error
    execution.finished_at = int(datetime.now(timezone.utc).timestamp() * 1000)
    task = db.query(Task).filter_by(id=execution.task_id).first()
    moved = transition(
        db, execution, "failed",
        reason_code=reason_code, actor="agent",
        detail={"error": (error or "")[:400]},
        task_status=None,
        project_id=task.project_id if task is not None else None,
        commit=False,
        owner_instance_id=owner_instance_id,
        owner_epoch=owner_epoch,
    )
    if not moved:
        db.rollback()
        return False
    if task:
        if retry and (task.attempt_count or 0) < (task.max_attempts or 3):
            task.status = "backlog"
            task.ready_at = now_ms()
        else:
            task.status = "blocked"
            task.blocked_reason = error
            task.next_attempt_at = None
    db.commit()
    return True
