"""Persisted notification centre API.

Deduplication is keyed by a stable event key supplied by the event source
(e.g. `project.completed:<project_id>`), so repeated SSE events can never
produce duplicate notifications.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth.deps import require_authenticated
from ..db import get_db
from ..models import Notification, Setting, new_id, now_ms

router = APIRouter(prefix="/api/notifications", tags=["notifications"])

DEFAULT_PREFERENCES = {
    "enabled": True,
    "categories": {
        "project": True, "agent": True, "decision": True, "question": True,
        "task": True, "qa": True, "security": True, "deployment": True,
    },
    "history_days": 30,
}


def _preferences(db: Session) -> dict:
    row = db.get(Setting, "notification_preferences")
    value = dict(row.value or {}) if row else {}
    return {**DEFAULT_PREFERENCES, **value,
            "categories": {**DEFAULT_PREFERENCES["categories"], **(value.get("categories") or {})}}


def _public(row: Notification) -> dict:
    return {
        "id": row.id, "event_key": row.event_key, "category": row.category,
        "title": row.title, "body": row.body, "project_id": row.project_id,
        "task_id": row.task_id, "agent_id": row.agent_id, "href": row.href,
        "read": row.read_at is not None, "read_at": row.read_at,
        "created_at": row.created_at,
    }


def _visible(db: Session, principal) -> list[Notification]:
    q = db.query(Notification)
    if principal.kind == "user":
        q = q.filter(
            (Notification.user_id == principal.id) | Notification.user_id.is_(None)
        )
    return q.order_by(Notification.created_at.desc()).all()


@router.get("")
def list_notifications(
    request: Request,
    unread_only: bool = False,
    limit: int = 50,
    db: Session = Depends(get_db),
):
    principal = require_authenticated(request)
    rows = _visible(db, principal)
    if unread_only:
        rows = [r for r in rows if r.read_at is None]
    return [_public(r) for r in rows[: max(1, min(limit, 500))]]


@router.get("/unread-count")
def unread_count(request: Request, db: Session = Depends(get_db)):
    principal = require_authenticated(request)
    return {"count": sum(1 for r in _visible(db, principal) if r.read_at is None)}


@router.get("/preferences")
def get_preferences(request: Request, db: Session = Depends(get_db)):
    require_authenticated(request)
    return _preferences(db)


class PreferencesPatch(BaseModel):
    value: dict


@router.patch("/preferences")
def patch_preferences(
    payload: PreferencesPatch, request: Request, db: Session = Depends(get_db)
):
    principal = require_authenticated(request)
    if not principal.is_ceo:
        raise HTTPException(403, "CEO role required to change notification preferences")
    value = dict(payload.value or {})
    if "enabled" in value and not isinstance(value["enabled"], bool):
        raise HTTPException(400, "enabled must be a boolean")
    categories = value.get("categories")
    if categories is not None:
        if not isinstance(categories, dict) or any(not isinstance(v, bool) for v in categories.values()):
            raise HTTPException(400, "categories must map names to booleans")
        value["categories"] = categories
    current = _preferences(db)
    merged = {**current, **value}
    row = db.get(Setting, "notification_preferences")
    if row is None:
        row = Setting(key="notification_preferences", value=merged)
        db.add(row)
    else:
        row.value = merged
        row.updated_by = principal.email or principal.id
    db.commit()
    return merged


class NotificationCreate(BaseModel):
    event_key: str
    category: str = "system"
    title: str
    body: str = ""
    project_id: Optional[str] = None
    task_id: Optional[str] = None
    agent_id: Optional[str] = None
    href: str = ""


@router.post("", status_code=201)
def create_notification(
    payload: NotificationCreate, request: Request, db: Session = Depends(get_db)
):
    principal = require_authenticated(request)
    key = (payload.event_key or "").strip()
    title = (payload.title or "").strip()
    if not key or not title:
        raise HTTPException(400, "event_key and title are required")
    existing = db.query(Notification).filter_by(event_key=key).first()
    if existing is not None:
        return {**_public(existing), "duplicate": True}

    prefs = _preferences(db)
    if not prefs.get("enabled", True) or not prefs["categories"].get(payload.category, True):
        return {"skipped": True, "event_key": key, "reason": "disabled by preferences"}

    row = Notification(
        id=new_id("ntf"),
        event_key=key[:200],
        user_id=principal.id if principal.kind == "user" else None,
        category=payload.category[:40],
        title=title[:200],
        body=payload.body,
        project_id=payload.project_id,
        task_id=payload.task_id,
        agent_id=payload.agent_id,
        href=payload.href,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {**_public(row), "duplicate": False}


@router.post("/{notification_id}/read")
def mark_read(notification_id: str, request: Request, db: Session = Depends(get_db)):
    principal = require_authenticated(request)
    row = db.get(Notification, notification_id)
    if row is None:
        raise HTTPException(404, "notification not found")
    if row.user_id not in (None, principal.id):
        raise HTTPException(403, "notification belongs to another user")
    if row.read_at is None:
        row.read_at = now_ms()
        db.commit()
    return _public(row)


@router.post("/read-all")
def mark_all_read(request: Request, db: Session = Depends(get_db)):
    principal = require_authenticated(request)
    count = 0
    for row in _visible(db, principal):
        if row.read_at is None:
            row.read_at = now_ms()
            count += 1
    db.commit()
    return {"marked": count}


@router.delete("")
def clear_history(request: Request, db: Session = Depends(get_db)):
    principal = require_authenticated(request)
    rows = _visible(db, principal)
    for row in rows:
        db.delete(row)
    db.commit()
    return {"cleared": len(rows)}
