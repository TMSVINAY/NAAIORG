"""Activity event emission (persisted + live broadcast)."""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from .models import ActivityEvent, new_id


def emit(
    db: Session,
    event_type: str,
    summary: str,
    *,
    project_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    task_id: Optional[str] = None,
    department_id: Optional[str] = None,
    session_id: Optional[str] = None,
    payload: Optional[dict[str, Any]] = None,
    commit: bool = False,
) -> ActivityEvent:
    seq = (db.query(func.max(ActivityEvent.seq)).scalar() or 0) + 1
    row = ActivityEvent(
        id=new_id("act"),
        seq=seq,
        project_id=project_id,
        agent_id=agent_id,
        task_id=task_id,
        department_id=department_id,
        session_id=session_id,
        type=event_type,
        summary=summary,
        payload=payload or {},
    )
    db.add(row)
    if commit:
        db.commit()
    try:
        from .orchestrator.pubsub import bus

        bus.publish(
            {
                "id": row.id,
                "seq": row.seq,
                "type": row.type,
                "summary": row.summary,
                "project_id": row.project_id,
                "agent_id": row.agent_id,
                "task_id": row.task_id,
                "session_id": row.session_id,
                "created_at": row.created_at,
                "payload": row.payload,
            }
        )
    except Exception:  # noqa: BLE001 — pub/sub must never break persistence
        pass
    return row
