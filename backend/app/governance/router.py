"""Phase 0 governance API: stop switch, audit chain, secrets and backups."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..audit.service import (
    audit,
    audit_count,
    export_audit_anchor,
    read_audit_anchor,
    verify_audit_anchor,
    verify_audit_chain,
)
from ..db import get_db
from ..models import AuditLog, Setting, now_ms
from ..auth.deps import Principal, require_ceo, require_ceo_or_auditor
from .backup import (
    create_backup,
    get_backup,
    list_backups,
    restore_backup,
    run_restore_drill,
    verify_backup,
)
from .secrets import (
    delete_secret,
    get_secret,
    key_fingerprint,
    list_secrets,
    rotate_key,
    secret_metadata,
    set_secret,
)
from .state import get_emergency_state, set_emergency_stop
from .budgets import evaluate_budgets, get_budgets, set_budgets

router = APIRouter(prefix="/api/governance", tags=["governance"])

CRITICAL_ACTIONS = {"emergency_stop", "backup_restore"}

# Human-configurable collaboration policy (master instruction §5, §6, §10).
COLLABORATION_SETTINGS = {"query_resolution", "governance"}


def _actor(principal: Principal) -> tuple[str, str]:
    return principal.actor()


def _audit_row(row: AuditLog) -> dict:
    return {
        "id": row.id,
        "seq": row.seq,
        "ts": row.ts,
        "actor_type": row.actor_type,
        "actor_id": row.actor_id,
        "action": row.action,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "before": row.before,
        "after": row.after,
        "request_id": row.request_id,
        "prev_hash": row.prev_hash,
        "hash": row.hash,
    }


@router.get("/state")
def state(request: Request, db: Session = Depends(get_db)):
    require_ceo_or_auditor(request)
    emergency = get_emergency_state(db)
    return {
        "emergency_stop": emergency,
        "audit": {"count": audit_count(db)},
        "secret_key_fingerprint": key_fingerprint(),
        "server_time": now_ms(),
    }


class CollaborationSettingsPatch(BaseModel):
    value: dict


@router.get("/settings")
def read_collaboration_settings(request: Request, db: Session = Depends(get_db)):
    require_ceo_or_auditor(request)
    return {
        key: (row.value or {})
        for key in sorted(COLLABORATION_SETTINGS)
        if (row := db.get(Setting, key)) is not None
    }


@router.patch("/settings/{key}")
def update_collaboration_settings(
    key: str,
    payload: CollaborationSettingsPatch,
    request: Request,
    db: Session = Depends(get_db),
):
    """Human Product Owner configures query timeouts and executive fallback."""
    principal = require_ceo(request)
    if key not in COLLABORATION_SETTINGS:
        raise HTTPException(404, f"unknown collaboration setting: {key}")
    value = dict(payload.value or {})
    if key == "query_resolution":
        try:
            if not (1 <= int(value.get("timeout_s", 900)) <= 86400):
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(400, "timeout_s must be an integer between 1 and 86400")
    if key == "governance":
        if "cto_available" in value and not isinstance(value["cto_available"], bool):
            raise HTTPException(400, "cto_available must be a boolean")
        if "deputy_cto_agent_key" in value and not str(value["deputy_cto_agent_key"]).strip():
            raise HTTPException(400, "deputy_cto_agent_key must be a non-empty string")

    actor_type, actor_id = _actor(principal)
    row = db.get(Setting, key)
    before = dict(row.value or {}) if row else {}
    if row is None:
        row = Setting(key=key, value={})
        db.add(row)
    row.value = {**before, **value}
    row.updated_at = now_ms()
    row.updated_by = actor_id
    db.commit()
    audit(
        db,
        "governance.collaboration_settings_updated",
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="setting",
        entity_id=key,
        before=before,
        after=row.value,
        commit=True,
    )
    return {"key": key, "value": row.value}


class EmergencyStopRequest(BaseModel):
    active: bool
    reason: str = ""


class BudgetSettingsPatch(BaseModel):
    value: dict


@router.get("/budgets")
def read_budgets(request: Request, db: Session = Depends(get_db)):
    require_ceo_or_auditor(request)
    return get_budgets(db)


@router.put("/budgets")
def write_budgets(payload: BudgetSettingsPatch, request: Request, db: Session = Depends(get_db)):
    principal = require_ceo(request)
    before = get_budgets(db)
    try:
        value = set_budgets(db, payload.value, updated_by=principal.email or principal.id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    actor_type, actor_id = _actor(principal)
    audit(
        db, "governance.budgets_updated", actor_type=actor_type, actor_id=actor_id,
        entity_type="budget", entity_id="budgets", before=before, after=value, commit=True,
    )
    return value


@router.post("/emergency-stop")
def emergency_stop(
    payload: EmergencyStopRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    principal = require_ceo(request)
    previous = get_emergency_state(db)
    value = set_emergency_stop(
        db,
        active=payload.active,
        actor=principal.email or principal.id,
        reason=payload.reason,
    )
    actor_type, actor_id = _actor(principal)
    audit(
        db,
        "governance.emergency_stop_activated" if payload.active else "governance.emergency_stop_cleared",
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="system",
        entity_id="emergency_stop",
        before=previous,
        after=value,
        commit=True,
    )
    return {"emergency_stop": value}


@router.get("/audit")
def read_audit(
    request: Request,
    limit: int = 100,
    action: Optional[str] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[str] = None,
    db: Session = Depends(get_db),
):
    require_ceo_or_auditor(request)
    q = db.query(AuditLog)
    if action:
        q = q.filter(AuditLog.action == action)
    if entity_type:
        q = q.filter(AuditLog.entity_type == entity_type)
    if entity_id:
        q = q.filter(AuditLog.entity_id == entity_id)
    rows = q.order_by(AuditLog.seq.desc()).limit(max(1, min(limit, 2000))).all()
    return [_audit_row(row) for row in rows]


@router.get("/audit/verify")
def verify(request: Request, db: Session = Depends(get_db)):
    require_ceo_or_auditor(request)
    result = verify_audit_chain(db)
    result["anchor"] = verify_audit_anchor(db)
    return result


@router.get("/audit/anchor")
def audit_anchor_status(request: Request, db: Session = Depends(get_db)):
    require_ceo_or_auditor(request)
    anchor = read_audit_anchor()
    return {
        "present": anchor is not None,
        "anchor": {k: v for k, v in anchor.items() if k != "signature"} if anchor else None,
        "verification": verify_audit_anchor(db),
    }


@router.post("/audit/anchor")
def create_audit_anchor(request: Request, db: Session = Depends(get_db)):
    principal = require_ceo(request)
    actor_type, actor_id = _actor(principal)
    audit(
        db,
        "governance.audit_anchor_exported",
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="audit",
        entity_id="head",
        commit=True,
    )
    try:
        anchor = export_audit_anchor(db, exported_by=actor_id)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return anchor


class SecretRequest(BaseModel):
    name: str
    value: str
    description: str = ""


@router.get("/secrets")
def read_secrets(request: Request, db: Session = Depends(get_db)):
    require_ceo_or_auditor(request)
    return [secret_metadata(row) for row in list_secrets(db)]


@router.post("/secrets")
def write_secret(payload: SecretRequest, request: Request, db: Session = Depends(get_db)):
    principal = require_ceo(request)
    try:
        row = set_secret(
            db,
            name=payload.name,
            value=payload.value,
            created_by=principal.email or principal.id,
            description=payload.description,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    actor_type, actor_id = _actor(principal)
    audit(
        db,
        "governance.secret_written",
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="secret",
        entity_id=row.name,
        after={"rotated": row.last_rotated_at is not None},
        commit=True,
    )
    return secret_metadata(row)


@router.post("/secrets/rotate-key")
def rotate_secret_key(request: Request, db: Session = Depends(get_db)):
    principal = require_ceo(request)
    try:
        result = rotate_key(db, actor=principal.email or principal.id)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001 - never expose ciphertext/key contents
        raise HTTPException(status_code=500, detail="secret key rotation failed") from e
    actor_type, actor_id = _actor(principal)
    audit(
        db,
        "governance.secret_key_rotated",
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="secret_key",
        entity_id=result["key_fingerprint"],
        after={k: v for k, v in result.items() if k != "rotated_by"},
        commit=True,
    )
    return result


@router.post("/secrets/{name}/reveal")
def reveal_secret(name: str, request: Request, db: Session = Depends(get_db)):
    principal = require_ceo(request)
    try:
        value = get_secret(db, name)
    except Exception as e:  # noqa: BLE001 — corrupt/missing key is a server error
        raise HTTPException(status_code=409, detail=f"cannot decrypt secret: {e}") from e
    if value is None:
        raise HTTPException(status_code=404, detail="secret not found")
    actor_type, actor_id = _actor(principal)
    audit(
        db,
        "governance.secret_revealed",
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="secret",
        entity_id=name,
        commit=True,
    )
    return {"name": name, "value": value}


@router.delete("/secrets/{name}")
def remove_secret(name: str, request: Request, db: Session = Depends(get_db)):
    principal = require_ceo(request)
    removed = delete_secret(db, name)
    if not removed:
        raise HTTPException(status_code=404, detail="secret not found")
    actor_type, actor_id = _actor(principal)
    audit(
        db,
        "governance.secret_deleted",
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="secret",
        entity_id=name,
        commit=True,
    )
    return {"ok": True, "deleted": name}


class BackupRequest(BaseModel):
    label: str = ""


@router.get("/backups")
def read_backups(request: Request, db: Session = Depends(get_db)):
    require_ceo_or_auditor(request)
    out = []
    for row in list_backups(db):
        check = verify_backup(row)
        out.append(
            {
                "id": row.id,
                "filename": row.filename,
                "path": row.path,
                "size_bytes": row.size_bytes,
                "sha256": row.sha256,
                "status": row.status,
                "created_at": row.created_at,
                "created_by": row.created_by,
                "verified": check["ok"],
                "verify_reason": check["reason"],
            }
        )
    return out


@router.post("/backups")
def make_backup(payload: BackupRequest, request: Request, db: Session = Depends(get_db)):
    principal = require_ceo(request)
    row = create_backup(db, actor=principal.email or principal.id, label=payload.label)
    actor_type, actor_id = _actor(principal)
    audit(
        db,
        "governance.backup_created",
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="backup",
        entity_id=row.id,
        after={"filename": row.filename, "size_bytes": row.size_bytes, "sha256": row.sha256},
        commit=True,
    )
    return {
        "id": row.id,
        "filename": row.filename,
        "path": row.path,
        "size_bytes": row.size_bytes,
        "sha256": row.sha256,
        "created_at": row.created_at,
    }


@router.get("/backups/{backup_id}/verify")
def check_backup(backup_id: str, request: Request, db: Session = Depends(get_db)):
    require_ceo_or_auditor(request)
    row = get_backup(db, backup_id)
    if row is None:
        raise HTTPException(status_code=404, detail="backup not found")
    return verify_backup(row)


class RestoreRequest(BaseModel):
    confirm: str


@router.post("/backups/{backup_id}/drill")
def backup_restore_drill(backup_id: str, request: Request, db: Session = Depends(get_db)):
    principal = require_ceo(request)
    row = get_backup(db, backup_id)
    if row is None:
        raise HTTPException(status_code=404, detail="backup not found")
    result = run_restore_drill(db, row)
    actor_type, actor_id = _actor(principal)
    audit(
        db,
        "governance.backup_restore_drill",
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="backup",
        entity_id=row.id,
        after={"ok": result["ok"], "duration_ms": result.get("duration_ms")},
        commit=True,
    )
    return result


@router.post("/backups/{backup_id}/restore")
def restore(
    backup_id: str,
    payload: RestoreRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    principal = require_ceo(request)
    if payload.confirm != "RESTORE":
        raise HTTPException(status_code=400, detail='confirm must be the word "RESTORE"')
    row = get_backup(db, backup_id)
    if row is None:
        raise HTTPException(status_code=404, detail="backup not found")
    if not get_emergency_state(db).get("active"):
        raise HTTPException(status_code=409, detail="activate emergency stop before restoring")
    actor_type, actor_id = _actor(principal)
    audit(
        db,
        "governance.backup_restore_started",
        actor_type=actor_type,
        actor_id=actor_id,
        entity_type="backup",
        entity_id=row.id,
        after={"filename": row.filename},
        commit=True,
    )
    try:
        result = restore_backup(db, row, actor=principal.email or principal.id)
    except (PermissionError, ValueError, OSError) as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return result
