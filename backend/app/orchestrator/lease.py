"""Single-row dispatcher lease.

Phase 3, milestone M1. Only the lease holder dispatches and consumes the
OpenCode event stream. A second process may serve the API, but it stays standby.

The lease is a row, not a service: no Redis, no lock daemon. It expires, so a
crashed holder is replaced after the TTL without manual action.
"""

from __future__ import annotations

import logging
import os
import socket
import uuid
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import OrchestratorLease, now_ms

log = logging.getLogger("orchestrator.lease")

LEASE_ID = "dispatcher"
DEFAULT_TTL_S = 60

#: Set once per process. Used on executions this process owns.
INSTANCE_ID = f"inst_{uuid.uuid4().hex[:16]}"


def _host() -> str:
    try:
        return socket.gethostname()[:120]
    except OSError:  # pragma: no cover - unusual host failure
        return "unknown"


def current(db: Session) -> Optional[OrchestratorLease]:
    return db.get(OrchestratorLease, LEASE_ID)


def holder(db: Session) -> Optional[dict]:
    row = current(db)
    if row is None:
        return None
    return {
        "instance_id": row.instance_id,
        "host": row.host,
        "pid": row.pid,
        "started_at": row.started_at,
        "heartbeat_at": row.heartbeat_at,
        "expires_at": row.expires_at,
        "status": row.status,
        "expired": row.expires_at < now_ms(),
    }


def acquire(
    db: Session,
    *,
    instance_id: Optional[str] = None,
    ttl_s: int = DEFAULT_TTL_S,
    force: bool = False,
) -> bool:
    """Take the lease when it is free, expired, or already ours.

    ``force=True`` is for tests and for an explicit operator override; the
    normal path never takes a lease from a live holder.
    """
    me = instance_id or INSTANCE_ID
    ttl_ms = max(5, int(ttl_s)) * 1000
    now = now_ms()
    row = current(db)

    if row is None:
        try:
            db.add(
                OrchestratorLease(
                    id=LEASE_ID, instance_id=me, host=_host(), pid=os.getpid(),
                    started_at=now, heartbeat_at=now, expires_at=now + ttl_ms,
                    status="active",
                )
            )
            db.commit()
            return True
        except IntegrityError:
            # Another process inserted first: fall through to the update path.
            db.rollback()
            row = current(db)
            if row is None:  # pragma: no cover - defensive
                return False

    free = (
        force
        or row.instance_id == me
        or row.status != "active"
        or row.expires_at < now
    )
    if not free:
        return False

    query = db.query(OrchestratorLease).filter(OrchestratorLease.id == LEASE_ID)
    if not force:
        query = query.filter(
            (OrchestratorLease.instance_id == me)
            | (OrchestratorLease.status != "active")
            | (OrchestratorLease.expires_at < now)
        )
    applied = query.update(
        {
            "instance_id": me,
            "host": _host(),
            "pid": os.getpid(),
            "started_at": now,
            "heartbeat_at": now,
            "expires_at": now + ttl_ms,
            "status": "active",
        },
        synchronize_session=False,
    )
    db.commit()
    # The UPDATE bypassed the identity map; drop cached copies so readers see it.
    db.expire_all()
    return bool(applied)


def renew(db: Session, *, instance_id: Optional[str] = None,
          ttl_s: int = DEFAULT_TTL_S) -> bool:
    """Extend the lease if we still hold it. False means we lost it."""
    me = instance_id or INSTANCE_ID
    now = now_ms()
    applied = (
        db.query(OrchestratorLease)
        .filter(
            OrchestratorLease.id == LEASE_ID,
            OrchestratorLease.instance_id == me,
            OrchestratorLease.status == "active",
        )
        .update(
            {"heartbeat_at": now, "expires_at": now + max(5, int(ttl_s)) * 1000},
            synchronize_session=False,
        )
    )
    db.commit()
    db.expire_all()
    return bool(applied)


def release(db: Session, *, instance_id: Optional[str] = None) -> bool:
    me = instance_id or INSTANCE_ID
    applied = (
        db.query(OrchestratorLease)
        .filter(OrchestratorLease.id == LEASE_ID, OrchestratorLease.instance_id == me)
        .update({"status": "released"}, synchronize_session=False)
    )
    db.commit()
    db.expire_all()
    return bool(applied)


def is_held_by(db: Session, instance_id: Optional[str] = None) -> bool:
    me = instance_id or INSTANCE_ID
    row = current(db)
    if row is None:
        return False
    return (
        row.instance_id == me
        and row.status == "active"
        and row.expires_at >= now_ms()
    )
