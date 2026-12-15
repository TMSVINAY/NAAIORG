"""Audit logging helper — every state change is recorded.

Phase 0 makes the audit log tamper-evident: each row stores its monotonic
sequence number, the hash of the previous row, and a SHA-256 hash over the
entire record. Any edit, deletion or re-ordering breaks the chain and is
reported by :func:`verify_audit_chain`.

The chain is intentionally append-only. Startup back-fills rows written before
Phase 0 (``hash is None``) but never rewrites an existing hash — otherwise an
attacker could edit a row and rely on a restart to "heal" it.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import AuditLog, new_id, now_ms

GENESIS_HASH = "0" * 64


def _canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def compute_hash(
    *,
    row_id: str,
    seq: int,
    ts: int,
    actor_type: str,
    actor_id: str | None,
    action: str,
    entity_type: str | None,
    entity_id: str | None,
    before: Any,
    after: Any,
    request_id: str | None,
    prev_hash: str,
) -> str:
    """Return the deterministic hash for one audit record."""
    payload = {
        "id": row_id,
        "seq": seq,
        "ts": ts,
        "actor_type": actor_type,
        "actor_id": actor_id,
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "before": before,
        "after": after,
        "request_id": request_id,
        "prev_hash": prev_hash,
    }
    body = _canonical(payload).encode("utf-8")
    return hashlib.sha256(prev_hash.encode("ascii") + b"|" + body).hexdigest()


def _row_hash(row: AuditLog) -> str:
    return compute_hash(
        row_id=row.id,
        seq=int(row.seq or 0),
        ts=int(row.ts or 0),
        actor_type=row.actor_type or "system",
        actor_id=row.actor_id,
        action=row.action or "",
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        before=row.before,
        after=row.after,
        request_id=row.request_id,
        prev_hash=row.prev_hash or GENESIS_HASH,
    )


def audit(
    db: Session,
    action: str,
    *,
    actor_type: str = "system",
    actor_id: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    before: Any = None,
    after: Any = None,
    request_id: str | None = None,
    commit: bool = True,
) -> AuditLog:
    """Append one audited action and extend the hash chain."""
    for _ in range(3):
        previous = (
            db.query(AuditLog)
            .filter(AuditLog.hash.isnot(None))
            .order_by(AuditLog.seq.desc(), AuditLog.ts.desc())
            .first()
        )
        seq = int(previous.seq or 0) + 1 if previous is not None else 1
        prev_hash = previous.hash if previous is not None and previous.hash else GENESIS_HASH
        ts = now_ms()
        row_id = new_id("aud")
        row = AuditLog(
            id=row_id,
            seq=seq,
            ts=ts,
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before=before,
            after=after,
            request_id=request_id,
            prev_hash=prev_hash,
        )
        row.hash = compute_hash(
            row_id=row_id,
            seq=seq,
            ts=ts,
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before=before,
            after=after,
            request_id=request_id,
            prev_hash=prev_hash,
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
            break
        except IntegrityError:
            db.expire_all()
    else:
        raise RuntimeError("could not append audit row after concurrent sequence conflict")
    if commit:
        db.commit()
    return row


def backfill_audit_chain(db: Session) -> dict[str, int]:
    """Give pre-Phase-0 rows a sequence number and hash. Idempotent."""
    rows = (
        db.query(AuditLog)
        .order_by(AuditLog.ts.asc(), AuditLog.id.asc())
        .all()
    )
    changed = 0
    prev_hash = GENESIS_HASH
    for index, row in enumerate(rows, start=1):
        if row.hash is None:
            row.seq = index
            row.prev_hash = prev_hash
            row.hash = _row_hash(row)
            changed += 1
        prev_hash = row.hash or GENESIS_HASH
    if changed:
        db.commit()
    return {"total": len(rows), "backfilled": changed}


def verify_audit_chain(db: Session) -> dict[str, Any]:
    """Verify sequence continuity, prev-hash links and record hashes."""
    rows = (
        db.query(AuditLog)
        .order_by(AuditLog.seq.asc(), AuditLog.ts.asc(), AuditLog.id.asc())
        .all()
    )
    expected_seq = 1
    prev_hash = GENESIS_HASH
    for row in rows:
        if row.seq != expected_seq:
            return {
                "ok": False,
                "checked": expected_seq - 1,
                "total": len(rows),
                "reason": "sequence gap or reordering",
                "bad_id": row.id,
                "bad_seq": row.seq,
                "expected_seq": expected_seq,
                "head_hash": prev_hash,
            }
        if (row.prev_hash or GENESIS_HASH) != prev_hash:
            return {
                "ok": False,
                "checked": expected_seq - 1,
                "total": len(rows),
                "reason": "previous-hash mismatch",
                "bad_id": row.id,
                "bad_seq": row.seq,
                "expected_seq": expected_seq,
                "head_hash": prev_hash,
            }
        if not row.hash or _row_hash(row) != row.hash:
            return {
                "ok": False,
                "checked": expected_seq - 1,
                "total": len(rows),
                "reason": "record hash mismatch",
                "bad_id": row.id,
                "bad_seq": row.seq,
                "expected_seq": expected_seq,
                "head_hash": prev_hash,
            }
        prev_hash = row.hash
        expected_seq += 1
    return {
        "ok": True,
        "checked": len(rows),
        "total": len(rows),
        "reason": None,
        "bad_id": None,
        "bad_seq": None,
        "expected_seq": None,
        "head_hash": prev_hash,
    }


def audit_count(db: Session) -> int:
    return int(db.query(func.count(AuditLog.id)).scalar() or 0)
