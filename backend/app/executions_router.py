"""Read-only agent execution ledger for the operations console.

Joins task executions with their task, project and agent and exposes the
durable state transitions and checkpoint records already stored by the
orchestrator.  No session is started, stopped or mutated here.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .db import get_db
from .models import (
    Agent,
    Department,
    Project,
    Task,
    TaskCheckpoint,
    TaskExecution,
    TaskStateTransition,
)

router = APIRouter(prefix="/api/executions", tags=["executions"])


def _checkpoint_json(row: TaskCheckpoint) -> dict:
    return {
        "id": row.id,
        "seq": row.seq,
        "kind": row.kind,
        "file_count": row.file_count,
        "total_bytes": row.total_bytes,
        "manifest_sha256": row.manifest_sha256,
        "created_at": row.created_at,
        "invalidated_at": row.invalidated_at,
        "is_valid": row.invalidated_at is None,
    }


def _transition_json(row: TaskStateTransition) -> dict:
    return {
        "id": row.id,
        "from_state": row.from_state,
        "to_state": row.to_state,
        "reason_code": row.reason_code,
        "actor": row.actor,
        "detail": row.detail or {},
        "created_at": row.created_at,
    }


def _executions_json(db: Session, executions: list[TaskExecution]) -> list[dict]:
    """Serialize executions with bulk lookups (no per-row N+1 queries)."""
    if not executions:
        return []

    task_ids = {row.task_id for row in executions if row.task_id}
    tasks = {row.id: row for row in db.query(Task).filter(Task.id.in_(task_ids)).all()} if task_ids else {}

    project_ids = {task.project_id for task in tasks.values() if task and task.project_id}
    projects = {row.id: row for row in db.query(Project).filter(Project.id.in_(project_ids)).all()} if project_ids else {}

    agent_ids = {row.agent_id for row in executions if row.agent_id}
    agents = {row.id: row for row in db.query(Agent).filter(Agent.id.in_(agent_ids)).all()} if agent_ids else {}

    department_ids = {agent.department_id for agent in agents.values() if agent and agent.department_id}
    departments = (
        {row.id: row for row in db.query(Department).filter(Department.id.in_(department_ids)).all()}
        if department_ids else {}
    )

    execution_ids = [row.id for row in executions]
    transitions: dict[str, list[dict]] = {}
    for row in (
        db.query(TaskStateTransition)
        .filter(TaskStateTransition.execution_id.in_(execution_ids))
        .order_by(TaskStateTransition.created_at.asc())
        .all()
    ):
        if row.execution_id:
            transitions.setdefault(row.execution_id, []).append(_transition_json(row))

    checkpoints: dict[str, list[dict]] = {}
    for row in (
        db.query(TaskCheckpoint)
        .filter(TaskCheckpoint.execution_id.in_(execution_ids))
        .order_by(TaskCheckpoint.seq.asc())
        .all()
    ):
        if row.execution_id:
            checkpoints.setdefault(row.execution_id, []).append(_checkpoint_json(row))

    out: list[dict] = []
    for execution in executions:
        data = {c.name: getattr(execution, c.name) for c in execution.__table__.columns}
        task = tasks.get(execution.task_id) if execution.task_id else None
        project = projects.get(task.project_id) if task and task.project_id else None
        agent = agents.get(execution.agent_id) if execution.agent_id else None
        department = departments.get(agent.department_id) if agent and agent.department_id else None
        started = execution.locked_at or execution.created_at
        finished = execution.finished_at
        data.update({
            "project_id": project.id if project else None,
            "project_name": project.name if project else None,
            "task_key": task.task_key if task else None,
            "task_title": task.title if task else None,
            "task_status": task.status if task else None,
            "task_phase": task.phase if task else None,
            "task_attempt_count": task.attempt_count if task else None,
            "task_max_attempts": task.max_attempts if task else None,
            "agent_name": agent.name if agent else None,
            "agent_key": agent.agent_key if agent else None,
            "agent_role": agent.designation if agent else None,
            "department": department.name if department else ("Executive" if agent and agent.level <= 2 else None),
            "duration_ms": (finished - started) if finished and started else None,
            "transitions": transitions.get(execution.id, []),
            "checkpoints": checkpoints.get(execution.id, []),
        })
        out.append(data)
    return out


@router.get("")
def list_executions(
    project_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    status: Optional[str] = None,
    task_id: Optional[str] = None,
    limit: int = 100,
    db: Session = Depends(get_db),
) -> list[dict]:
    q = db.query(TaskExecution)
    if project_id:
        q = q.join(Task, Task.id == TaskExecution.task_id).filter(Task.project_id == project_id)
    if task_id:
        q = q.filter(TaskExecution.task_id == task_id)
    if agent_id:
        q = q.filter(TaskExecution.agent_id == agent_id)
    if status:
        q = q.filter(
            (TaskExecution.status == status) | (TaskExecution.state == status)
        )
    rows = (
        q.order_by(TaskExecution.created_at.desc())
        .limit(max(1, min(limit, 500)))
        .all()
    )
    return _executions_json(db, rows)


@router.get("/{execution_id}")
def get_execution(execution_id: str, db: Session = Depends(get_db)) -> dict:
    row = db.get(TaskExecution, execution_id)
    if row is None:
        raise HTTPException(404, "execution not found")
    return _executions_json(db, [row])[0]
