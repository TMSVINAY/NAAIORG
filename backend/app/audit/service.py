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

import base64
import hashlib
import hmac
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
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
    if request_id is None:
        from ..observability import get_request_id

        request_id = get_request_id()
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


# ---------------------------------------------------------------------------
# External signed audit-head anchor
# ---------------------------------------------------------------------------

_ANCHOR_KEY_BYTES = 32


def _anchor_key_path() -> Path:
    return get_settings().audit_signing_key_path


def _anchor_path() -> Path:
    return get_settings().audit_anchor_path


def _read_anchor_key(path: Path) -> bytes:
    key = base64.b64decode(path.read_text(encoding="ascii").strip().encode("ascii"))
    if len(key) != _ANCHOR_KEY_BYTES:
        raise ValueError(f"audit signing key at {path} must be 32 bytes")
    return key


def _load_or_create_anchor_key() -> bytes:
    env_key = os.environ.get("ORCH_AUDIT_SIGNING_KEY_B64")
    if env_key:
        key = base64.b64decode(env_key.encode("ascii"))
        if len(key) != _ANCHOR_KEY_BYTES:
            raise ValueError("ORCH_AUDIT_SIGNING_KEY_B64 must decode to 32 bytes")
        return key
    path = _anchor_key_path()
    if path.exists():
        return _read_anchor_key(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    key = os.urandom(_ANCHOR_KEY_BYTES)
    fd, tmp_raw = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_raw)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(base64.b64encode(key) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            return _read_anchor_key(path)
        except OSError:
            try:
                fd2 = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                return _read_anchor_key(path)
            with os.fdopen(fd2, "wb") as handle:
                handle.write(base64.b64encode(key) + b"\n")
                handle.flush()
                os.fsync(handle.fileno())
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return key
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _anchor_signature(payload: dict[str, Any], key: bytes) -> str:
    body = _canonical({k: v for k, v in payload.items() if k != "signature"})
    return hmac.new(key, body.encode("utf-8"), hashlib.sha256).hexdigest()


def export_audit_anchor(db: Session, *, exported_by: str = "system") -> dict[str, Any]:
    """Write a signed audit-head anchor outside the database.

    Refuses to export when the chain is already broken. The anchor records the
    head at a sequence number; later valid appends do not invalidate it.
    """
    chain = verify_audit_chain(db)
    if not chain["ok"]:
        raise ValueError(f"audit chain is invalid: {chain['reason']}")
    head = (
        db.query(AuditLog)
        .filter(AuditLog.hash.isnot(None))
        .order_by(AuditLog.seq.desc())
        .first()
    )
    payload: dict[str, Any] = {
        "version": 1,
        "head_hash": head.hash if head is not None else GENESIS_HASH,
        "seq": int(head.seq or 0) if head is not None else 0,
        "count": audit_count(db),
        "exported_at": now_ms(),
        "exported_by": exported_by,
    }
    key = _load_or_create_anchor_key()
    payload["signature"] = _anchor_signature(payload, key)
    path = _anchor_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, sort_keys=True, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return {**payload, "anchor_path": str(path), "ok": True}


def read_audit_anchor() -> dict[str, Any] | None:
    path = _anchor_path()
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def verify_audit_anchor(db: Session) -> dict[str, Any]:
    """Verify the database chain against the externally signed head."""
    chain = verify_audit_chain(db)
    anchor = read_audit_anchor()
    if anchor is None:
        return {"present": False, "ok": False, "reason": "anchor_missing", "chain": chain}
    key = _load_or_create_anchor_key()
    expected = _anchor_signature(anchor, key)
    signature_ok = hmac.compare_digest(str(anchor.get("signature") or ""), expected)
    if not signature_ok:
        return {"present": True, "ok": False, "reason": "anchor_signature_invalid",
                "anchor": {k: v for k, v in anchor.items() if k != "signature"}, "chain": chain}
    if not chain["ok"]:
        return {"present": True, "ok": False, "reason": "chain_invalid",
                "anchor": {k: v for k, v in anchor.items() if k != "signature"}, "chain": chain}
    seq = int(anchor.get("seq") or 0)
    if seq == 0:
        anchored_ok = chain["head_hash"] == GENESIS_HASH or chain["total"] == 0
    else:
        row = db.query(AuditLog).filter(AuditLog.seq == seq).first()
        anchored_ok = row is not None and row.hash == anchor.get("head_hash")
    return {
        "present": True,
        "ok": anchored_ok,
        "reason": None if anchored_ok else "anchored_head_mismatch",
        "anchor": {k: v for k, v in anchor.items() if k != "signature"},
        "chain": chain,
    }
