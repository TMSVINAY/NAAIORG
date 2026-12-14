"""Durable execution lifecycle: states, legal transitions and ownership.

Phase 3, milestone M1. The database row is the source of truth, so every state
change is one compare-and-set UPDATE plus one append-only row in
``task_state_transitions``.

Two rules keep this safe with more than one process:

* a transition only applies when the row is still in the state the caller
  observed, so a lost race changes nothing and returns False;
* a terminal state is never left, so a completion and a timeout cannot both win.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from sqlalchemy import func, inspect
from sqlalchemy.orm import Session

from ..models import (
    EXECUTION_STATES,
    LIVE_EXECUTION_STATES,
    OCCUPYING_EXECUTION_STATES,
    TERMINAL_EXECUTION_STATES,
    Task,
    TaskExecution,
    TaskStateTransition,
    new_id,
    now_ms,
)

log = logging.getLogger("orchestrator.lifecycle")

DETAIL_MAX_CHARS = 2000

#: Legal state changes. A terminal state has no exit; a re-run is a new row.
#: ``pending -> dispatching`` is allowed because the scheduler creates the row
#: only when the task is already dispatchable, so no queue wait exists yet. A
#: row that must wait for capacity or backoff goes through ``queued`` instead.
ALLOWED_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("queued", "dispatching", "cancelled"),
    "queued": ("dispatching", "cancelled"),
    # A synchronous runner (or a very short session) may finish before the
    # row reaches `running`, so a terminal state is allowed here too.
    "dispatching": ("running", "completed", "retrying", "failed", "cancelled"),
    "running": ("waiting", "completed", "retrying", "failed", "cancelled"),
    "waiting": ("running", "retrying", "failed", "cancelled"),
    "retrying": ("queued", "failed", "cancelled"),
    "completed": (),
    "failed": (),
    "cancelled": (),
}

#: A row created by an earlier version has no state. It may only move to a
#: decided state, never back into an active one.
LEGACY_ALLOWED_TRANSITIONS: tuple[str, ...] = (
    "running",
    "retrying",
    "completed",
    "failed",
    "cancelled",
)

#: Coarse task status written in the same transaction (one writer, no drift).
TASK_STATUS_FOR_STATE: dict[str, str] = {
    "pending": "assigned",
    "queued": "backlog",
    "dispatching": "in_progress",
    "running": "in_progress",
    "waiting": "in_progress",
    "retrying": "backlog",
    "completed": "completed",
    "failed": "failed",
    "cancelled": "cancelled",
}

#: Legacy execution status kept in parallel for existing readers.
LEGACY_STATUS_FOR_STATE: dict[str, str] = {
    "pending": "running",
    "queued": "running",
    "dispatching": "running",
    "running": "running",
    "waiting": "running",
    "retrying": "running",
    "completed": "succeeded",
    "failed": "failed",
    "cancelled": "interrupted",
}

_UNSET: Any = object()


class IllegalTransition(Exception):
    """Raised when a requested state change is not allowed by the machine."""


class StaleExecution(Exception):
    """Raised when the row moved between the read and the write."""


def is_terminal(state: Optional[str]) -> bool:
    return state in TERMINAL_EXECUTION_STATES


def _expire_if_persistent(db: Session, execution: TaskExecution) -> None:
    """Reload a live object after a wide UPDATE; ignore a detached one.

    Tests and callers may pass an object that is not in this session (for
    example a deliberately stale copy). Expiring it would raise, so check first.
    """
    try:
        if inspect(execution).persistent:
            db.expire(execution)
    except Exception:  # noqa: BLE001 - never fail a state change over a refresh
        pass


def _detail_value(detail: Any) -> dict[str, Any]:
    """Keep a small, JSON-serialisable detail object (never a raw dump)."""
    if not detail:
        return {}
    if isinstance(detail, dict):
        out: dict[str, Any] = {}
        for key, value in list(detail.items())[:20]:
            if isinstance(value, (int, float, bool)) or value is None:
                out[str(key)] = value
            else:
                out[str(key)] = str(value)[:400]
        return out
    return {"value": str(detail)[:DETAIL_MAX_CHARS]}


def record_transition(
    db: Session,
    execution: TaskExecution,
    from_state: Optional[str],
    to_state: str,
    *,
    reason_code: str = "",
    actor: str = "orchestrator",
    detail: Any = None,
    task_id: Optional[str] = None,
    project_id: Optional[str] = None,
) -> TaskStateTransition:
    """Append one history row. Pure insert; never changes execution state."""
    row = TaskStateTransition(
        id=new_id("trn"),
        task_id=task_id or execution.task_id,
        execution_id=execution.id,
        project_id=project_id,
        from_state=from_state,
        to_state=to_state,
        reason_code=(reason_code or "")[:60],
        actor=(actor or "orchestrator")[:80],
        detail=_detail_value(detail),
        created_at=now_ms(),
    )
    db.add(row)
    return row


def transition(
    db: Session,
    execution: TaskExecution,
    to_state: str,
    *,
    from_state: Optional[str] = None,
    reason_code: str = "",
    actor: str = "orchestrator",
    detail: Any = None,
    task_status: Any = _UNSET,
    project_id: Optional[str] = None,
    commit: bool = True,
    owner_instance_id: Optional[str] = None,
    owner_epoch: Optional[int] = None,
) -> bool:
    """Move one execution to ``to_state`` with a compare-and-set.

    Returns True when the change applied. Returns False when another actor
    changed the row first (a lost race, not an error).

    Raises :class:`IllegalTransition` when the pair is not in the machine, so a
    programming error is loud instead of silently corrupting the lifecycle.
    """
    if to_state not in EXECUTION_STATES:
        raise IllegalTransition(f"unknown state '{to_state}'")

    current = execution.state
    expected = current if from_state is None else from_state
    if from_state is not None and current != from_state:
        # The caller's view is already stale.
        return False

    if current is None:
        if to_state not in LEGACY_ALLOWED_TRANSITIONS:
            raise IllegalTransition(
                f"legacy execution {execution.id} may not move to '{to_state}'"
            )
    else:
        if current in TERMINAL_EXECUTION_STATES:
            raise IllegalTransition(
                f"execution {execution.id} is terminal ('{current}') and cannot move to "
                f"'{to_state}'"
            )
        if to_state not in ALLOWED_TRANSITIONS.get(current, ()):
            raise IllegalTransition(
                f"execution {execution.id}: '{current}' -> '{to_state}' is not allowed"
            )

    now = now_ms()
    # Persist the caller's pending field changes (latency, summary, session id)
    # before the row is expired below; `expire()` would discard them.
    db.flush()
    values: dict[str, Any] = {
        "state": to_state,
        "state_changed_at": now,
        "status": LEGACY_STATUS_FOR_STATE[to_state],
    }
    query = db.query(TaskExecution).filter(TaskExecution.id == execution.id)
    if expected is None:
        query = query.filter(TaskExecution.state.is_(None))
    else:
        query = query.filter(TaskExecution.state == expected)
    if owner_instance_id is not None:
        query = query.filter(TaskExecution.instance_id == owner_instance_id)
    if owner_epoch is not None:
        query = query.filter(TaskExecution.ownership_epoch == owner_epoch)
    applied = query.update(values, synchronize_session=False)
    if not applied:
        _expire_if_persistent(db, execution)
        return False

    record_transition(
        db, execution, expected, to_state,
        reason_code=reason_code, actor=actor, detail=detail, project_id=project_id,
    )
    _expire_if_persistent(db, execution)

    if task_status is _UNSET:
        effective_status = TASK_STATUS_FOR_STATE[to_state]
    else:
        effective_status = task_status
    if effective_status:
        task = db.query(Task).filter(Task.id == execution.task_id).first()
        if task is not None:
            task.status = effective_status
            if to_state == "completed":
                task.completed_at = task.completed_at or now
            if to_state in ("dispatching", "running", "waiting"):
                task.started_at = task.started_at or now
                task.next_attempt_at = None

    if commit:
        db.commit()
    else:
        db.flush()
    return True


def set_owner(
    db: Session,
    execution_id: str,
    instance_id: str,
    *,
    expected_epoch: Optional[int] = None,
    commit: bool = True,
) -> bool:
    """Compare-and-set ownership of one execution (design §7.6).

    With ``expected_epoch=None`` the caller takes over whatever epoch it read:
    this is the boot path, where the previous owner is known to be gone. With an
    explicit epoch the caller must still be the owner.
    """
    query = db.query(TaskExecution).filter(TaskExecution.id == execution_id)
    if expected_epoch is None:
        query = query.filter(TaskExecution.instance_id.isnot(None))
    else:
        query = query.filter(TaskExecution.ownership_epoch == expected_epoch)
    applied = query.update(
        {
            "instance_id": instance_id,
            "ownership_epoch": func.coalesce(TaskExecution.ownership_epoch, 0) + 1,
        },
        synchronize_session=False,
    )
    if commit:
        db.commit()
        # The UPDATE bypassed the identity map; drop cached copies.
        db.expire_all()
    else:
        db.flush()
    return bool(applied)


def active_executions(db: Session) -> list[TaskExecution]:
    """Rows that still own their task (new states plus un-migrated legacy rows)."""
    return (
        db.query(TaskExecution)
        .filter(
            (TaskExecution.state.in_(LIVE_EXECUTION_STATES))
            | ((TaskExecution.state.is_(None)) & (TaskExecution.status == "running"))
        )
        .all()
    )


def occupying_execution(db: Session, task_id: str) -> Optional[TaskExecution]:
    """The one row that prevents a second active execution for this task."""
    return (
        db.query(TaskExecution)
        .filter(TaskExecution.task_id == task_id)
        .filter(
            (TaskExecution.state.in_(OCCUPYING_EXECUTION_STATES))
            | ((TaskExecution.state.is_(None)) & (TaskExecution.status == "running"))
        )
        .first()
    )


def active_agent_counts(db: Session) -> dict[str, int]:
    """Running executions per agent, read from the database (survives restarts)."""
    rows = (
        db.query(TaskExecution.agent_id, func.count(TaskExecution.id))
        .filter(TaskExecution.agent_id.isnot(None))
        .filter(
            (TaskExecution.state.in_(OCCUPYING_EXECUTION_STATES))
            | ((TaskExecution.state.is_(None)) & (TaskExecution.status == "running"))
        )
        .group_by(TaskExecution.agent_id)
        .all()
    )
    return {agent_id: int(count) for agent_id, count in rows if agent_id}


def close_orphan(
    db: Session,
    execution: TaskExecution,
    *,
    reason_code: str,
    actor: str = "orchestrator",
    detail: Any = None,
    to_state: str = "failed",
) -> bool:
    """End an execution that cannot continue, and record why.

    M1 deliberately does not reconcile with the OpenCode server; that is M2.
    The decision here is only "this attempt is over".

    ``to_state`` is ``failed`` for an error (the default) and ``cancelled`` for
    an attempt that was abandoned, for example by a restart. ``cancelled`` keeps
    the legacy ``status='interrupted'`` that existing readers expect.
    """
    state = execution.state
    if state is not None and is_terminal(state):
        return False
    target = to_state if to_state in ("failed", "cancelled") else "failed"
    if target not in ALLOWED_TRANSITIONS.get(state or "", LEGACY_ALLOWED_TRANSITIONS):
        if target not in LEGACY_ALLOWED_TRANSITIONS:
            target = "failed"
    return transition(
        db, execution, target,
        reason_code=reason_code, actor=actor, detail=detail, task_status=None,
    )
