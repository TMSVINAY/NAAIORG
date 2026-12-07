"""Dependency-aware task engine with execution locking and retry handling."""

from __future__ import annotations

from typing import Iterable, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import Task, TaskDependency, TaskExecution, now_ms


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


def claim_execution(db: Session, task: Task, agent_id: Optional[str], session_id: Optional[str]) -> TaskExecution:
    # Fail if a running execution already exists for this task.
    existing = db.query(TaskExecution).filter_by(task_id=task.id, status="running").first()
    if existing:
        raise RuntimeError(f"task {task.task_key} already running (execution {existing.id})")
    task.status = "in_progress"
    task.attempt_count = (task.attempt_count or 0) + 1
    task.started_at = task.started_at or now_ms()
    task.next_attempt_at = None
    exe = TaskExecution(task_id=task.id, agent_id=agent_id, session_id=session_id,
                        status="running", attempt=task.attempt_count)
    db.add(exe)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise RuntimeError(f"task {task.task_key} already running (duplicate execution rejected)") from None
    db.refresh(exe)
    return exe


def complete_execution(db: Session, execution: TaskExecution, summary: str = "") -> None:
    execution.status = "succeeded"
    execution.result_summary = summary
    from datetime import datetime, timezone
    execution.finished_at = int(datetime.now(timezone.utc).timestamp() * 1000)
    task = db.query(Task).filter_by(id=execution.task_id).first()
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


def fail_execution(db: Session, execution: TaskExecution, error: str, retry: bool = True) -> None:
    execution.status = "failed"
    execution.error = error
    from datetime import datetime, timezone
    execution.finished_at = int(datetime.now(timezone.utc).timestamp() * 1000)
    task = db.query(Task).filter_by(id=execution.task_id).first()
    if task:
        if retry and (task.attempt_count or 0) < (task.max_attempts or 3):
            task.status = "backlog"
            task.ready_at = now_ms()
        else:
            task.status = "blocked"
            task.blocked_reason = error
            task.next_attempt_at = None
    db.commit()