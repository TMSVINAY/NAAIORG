"""Durable system state, including the emergency-stop switch."""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy.orm import Session

from ..db import db_session
from ..models import SystemState, now_ms

EMERGENCY_KEY = "emergency_stop"


def get_state(db: Session, key: str, default: Optional[dict] = None) -> dict:
    row = db.get(SystemState, key)
    return dict(row.value or {}) if row is not None else dict(default or {})


def set_state(db: Session, key: str, value: dict[str, Any], *, updated_by: str) -> SystemState:
    row = db.get(SystemState, key)
    if row is None:
        row = SystemState(key=key, value=value, updated_by=updated_by)
        db.add(row)
    else:
        row.value = value
        row.updated_by = updated_by
        row.updated_at = now_ms()
    db.commit()
    return row


def get_emergency_state(db: Session) -> dict:
    return get_state(
        db,
        EMERGENCY_KEY,
        {"active": False, "reason": "", "activated_at": None, "activated_by": None},
    )


def is_emergency_stopped(db: Optional[Session] = None) -> bool:
    """Read the stop flag. A fresh session is used when none is supplied."""
    if db is not None:
        return bool(get_emergency_state(db).get("active"))
    with db_session() as own:
        return bool(get_emergency_state(own).get("active"))


def set_emergency_stop(
    db: Session, *, active: bool, actor: str, reason: str = ""
) -> dict:
    previous = get_emergency_state(db)
    value = {
        "active": bool(active),
        "reason": (reason or "")[:1000],
        "activated_at": now_ms() if active else previous.get("activated_at"),
        "activated_by": actor if active else previous.get("activated_by"),
        "cleared_at": None if active else now_ms(),
        "cleared_by": None if active else actor,
    }
    set_state(db, EMERGENCY_KEY, value, updated_by=actor)
    return value
