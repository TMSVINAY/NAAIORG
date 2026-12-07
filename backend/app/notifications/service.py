"""Event-driven notifications for major organisational events only.

Routine agent questions and technical decisions deliberately do not create
notifications: the autonomous hierarchy resolves them. Only the events a
Product Owner genuinely needs to see are surfaced here (major architecture,
critical security, failed deployment, phase/project completion and
unrecoverable autonomous failures).
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from ..models import Notification, Setting, new_id

DEFAULT_PREFERENCES = {
    "enabled": True,
    "categories": {
        "project": True, "agent": True, "decision": True, "question": True,
        "task": True, "qa": True, "security": True, "deployment": True,
        "recovery": True,
    },
    "history_days": 30,
}


def preferences(db: Session) -> dict:
    row = db.get(Setting, "notification_preferences")
    value = dict(row.value or {}) if row else {}
    return {
        **DEFAULT_PREFERENCES,
        **value,
        "categories": {
            **DEFAULT_PREFERENCES["categories"],
            **(value.get("categories") or {}),
        },
    }


def notify_major(
    db: Session,
    *,
    event_key: str,
    category: str,
    title: str,
    body: str = "",
    project_id: Optional[str] = None,
    task_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    href: str = "",
    commit: bool = True,
) -> Optional[Notification]:
    """Create a deduplicated notification for a major event.

    Returns the existing row when the event key was already recorded, or None
    when notifications are disabled by user preference.
    """
    key = (event_key or "").strip()
    if not key or not (title or "").strip():
        return None
    existing = db.query(Notification).filter_by(event_key=key).first()
    if existing is not None:
        return existing
    prefs = preferences(db)
    if not prefs.get("enabled", True):
        return None
    if not prefs["categories"].get(category, True):
        return None
    row = Notification(
        id=new_id("ntf"),
        event_key=key[:200],
        category=category[:40],
        title=title[:200],
        body=body,
        project_id=project_id,
        task_id=task_id,
        agent_id=agent_id,
        href=href,
    )
    db.add(row)
    if commit:
        db.commit()
        db.refresh(row)
    return row
