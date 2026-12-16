"""SQLite online backup, verification and guarded restore."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import BackupRun, new_id, now_ms
from .state import is_emergency_stopped


def _backup_dir() -> Path:
    path = get_settings().backup_dir
    path.mkdir(parents=True, exist_ok=True)
    return path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_sqlite(source: Path, destination: Path) -> None:
    if not source.exists():
        raise FileNotFoundError(f"database not found: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(source), timeout=30)
    dst = sqlite3.connect(str(destination), timeout=30)
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()


def create_backup(
    db: Session, *, actor: str, label: str = "", include_manifest: bool = True
) -> BackupRun:
    settings = get_settings()
    source = settings.db_path
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    filename = f"orchestrator-{stamp}-{secrets.token_hex(3)}.db"
    target = _backup_dir() / filename
    _copy_sqlite(source, target)
    size = target.stat().st_size
    digest = _sha256(target)
    manifest = {
        "id": None,
        "filename": filename,
        "source_database": str(source),
        "size_bytes": size,
        "sha256": digest,
        "created_at": now_ms(),
        "created_by": actor,
        "label": label,
    }
    row = BackupRun(
        id=new_id("bkp"),
        filename=filename,
        path=str(target),
        size_bytes=size,
        sha256=digest,
        status="completed",
        created_at=manifest["created_at"],
        created_by=actor,
        manifest=manifest,
    )
    if include_manifest:
        manifest["id"] = row.id
        row.manifest = manifest
        manifest_path = target.with_suffix(target.suffix + ".json")
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        row.manifest_path = str(manifest_path)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_backup(db: Session, backup_id: str) -> Optional[BackupRun]:
    return db.query(BackupRun).filter_by(id=backup_id).first()


def list_backups(db: Session, limit: int = 50) -> list[BackupRun]:
    return (
        db.query(BackupRun)
        .order_by(BackupRun.created_at.desc())
        .limit(max(1, min(limit, 500)))
        .all()
    )


REQUIRED_TABLES = {
    "users",
    "auth_sessions",
    "audit_log",
    "system_state",
    "projects",
    "tasks",
}


def verify_backup(run: BackupRun) -> dict:
    """Verify checksum, SQLite integrity and the tables a live restore needs."""
    path = Path(run.path)
    if not path.exists():
        return {"ok": False, "reason": "backup file missing", "path": str(path)}
    actual = _sha256(path)
    result = {
        "ok": False,
        "reason": None,
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "expected_sha256": run.sha256,
        "actual_sha256": actual,
        "integrity_check": None,
        "missing_tables": [],
    }
    if actual != run.sha256:
        result["reason"] = "checksum mismatch"
        return result
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=30)
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        finally:
            conn.close()
    except sqlite3.Error as e:
        result["reason"] = f"sqlite verification failed: {e}"
        return result
    result["integrity_check"] = integrity
    result["missing_tables"] = sorted(REQUIRED_TABLES - tables)
    if integrity != "ok":
        result["reason"] = f"integrity_check returned {integrity!r}"
        return result
    if result["missing_tables"]:
        result["reason"] = "backup is missing required tables: " + ", ".join(result["missing_tables"])
        return result
    result["ok"] = True
    return result


def restore_backup(
    db: Session,
    run: BackupRun,
    *,
    actor: str,
    target_path: Optional[Path] = None,
    require_emergency_stop: bool = True,
) -> dict:
    """Restore a verified backup.

    Restoring into the live database is destructive and therefore requires the
    emergency stop to be active. A pre-restore snapshot is always taken first.
    """
    check = verify_backup(run)
    if not check["ok"]:
        raise ValueError(f"backup verification failed: {check['reason']}")

    settings = get_settings()
    live = target_path is None
    target = Path(target_path) if target_path is not None else settings.db_path
    if live and require_emergency_stop and not is_emergency_stopped(db):
        raise PermissionError("activate emergency stop before restoring the live database")

    pre_restore_id = None
    if live:
        pre = create_backup(db, actor=actor, label="pre-restore safety snapshot")
        pre_restore_id = pre.id

    _copy_sqlite(Path(run.path), target)
    if live:
        # Existing pooled connections must reconnect to the restored file.
        from ..audit.service import audit
        from ..db import db_session, engine
        from .state import set_emergency_stop

        engine.dispose()
        # The restored snapshot may predate the stop switch. Re-assert it so
        # the orchestrator cannot resume just because the flag was rolled back.
        with db_session() as restored:
            set_emergency_stop(
                restored,
                active=True,
                actor=actor,
                reason="emergency stop re-applied after live restore",
            )
            audit(
                restored,
                "governance.backup_restored",
                actor_type="human",
                actor_id=actor,
                entity_type="backup",
                entity_id=run.id,
                after={
                    "filename": run.filename,
                    "pre_restore_backup_id": pre_restore_id,
                    "restart_required": True,
                },
                commit=True,
            )
    return {
        "restored": True,
        "backup_id": run.id,
        "target": str(target),
        "live_database": live,
        "pre_restore_backup_id": pre_restore_id,
        "restart_required": live,
        "emergency_stop_reapplied": live,
    }


def run_restore_drill(db: Session, run: BackupRun) -> dict:
    """Restore one backup into a disposable file and verify the result.

    Never touches the live database and never requires emergency stop. This is
    the repeatable restore drill used before relying on a backup.
    """
    started = time.perf_counter()
    check = verify_backup(run)
    if not check["ok"]:
        return {"ok": False, "backup_id": run.id, "reason": check["reason"],
                "duration_ms": round((time.perf_counter() - started) * 1000, 2)}
    with tempfile.TemporaryDirectory(prefix="orch-restore-drill-") as tmp:
        target = Path(tmp) / "restored.db"
        _copy_sqlite(Path(run.path), target)
        conn = sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True, timeout=30)
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            counts = {}
            for table in ("users", "projects", "tasks", "audit_log"):
                if table in tables:
                    counts[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        finally:
            conn.close()
        missing = sorted(REQUIRED_TABLES - tables)
        ok = integrity == "ok" and not missing
        return {
            "ok": ok,
            "backup_id": run.id,
            "reason": None if ok else ("integrity_check_failed" if integrity != "ok" else "missing_tables"),
            "integrity_check": integrity,
            "missing_tables": missing,
            "row_counts": counts,
            "live_database_touched": False,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        }


def run_scheduled_backup_if_due(
    db: Session, *, interval_s: int, now: Optional[int] = None, actor: str = "scheduler"
) -> Optional[BackupRun]:
    """Create one backup when the configured interval has elapsed."""
    if interval_s <= 0:
        return None
    now_value = now if now is not None else now_ms()
    latest = (
        db.query(BackupRun)
        .filter(BackupRun.created_by == actor)
        .order_by(BackupRun.created_at.desc())
        .first()
    )
    if latest is not None and now_value - latest.created_at < interval_s * 1000:
        return None
    return create_backup(db, actor=actor, label="scheduled backup")
