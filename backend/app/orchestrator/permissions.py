"""Runtime permission broker, file claims and workspace change guard.

This module enforces, at execution time, what the prompt text asks the agent to
do. It is default-deny:

* every permission request is decided by ``governance.policy``;
* a write needs a free file claim;
* every session is snapshotted, and unauthorised changes are restored or
  quarantined without ever overwriting another writer's file.

Nothing here trusts the agent's own report.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from ..audit.service import audit
from ..governance.policy import PermissionDecision, check_action, check_write, normalize_path
from ..models import FileClaim, Task, TaskExecution, new_id, now_ms

log = logging.getLogger("orchestrator.permissions")

FILE_CLAIM_TTL_S = 1800
QUARANTINE_DIR = ".quarantine"
SNAPSHOT_MAX_FILES = 4000
SNAPSHOT_MAX_CONTENT_BYTES = 512 * 1024
SNAPSHOT_MAX_TOTAL_BYTES = 64 * 1024 * 1024
SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "dist", "build", ".next",
    "__pycache__", ".pytest_cache", ".mypy_cache", QUARANTINE_DIR,
}

# Repair tasks may write only inside the folders that belong to the failing
# stage. Never an unrestricted grant.
STAGE_REPAIR_SCOPES: dict[str, list[str]] = {
    "analysis": ["requirements/**", "product-management/**", "reports/**", "shared/**"],
    "architecture": ["architecture/**", "design/**", "database/schema.md",
                     "architecture/dev-plan.json", "reports/**", "shared/**"],
    "development": ["frontend/**", "backend/**", "database/**", "reports/**", "shared/**"],
    "qa": ["testing/**", "reports/**", "shared/**"],
    "security": ["security/**", "reports/**", "shared/**"],
    "documentation": ["documentation/**", "reports/**", "shared/**"],
    "deployment_prep": ["devops/**", "deployment/**", "docker-compose*", "Dockerfile*",
                        ".env.example", "reports/**", "shared/**"],
    "release_review": ["releases/**", "reports/**", "shared/**"],
}


def grants_for_task(task: Task) -> list[str]:
    """Write grants for one task. Only stage folders, never ``**``."""
    key = (task.task_key or "").upper()
    if key.startswith("TOP-REC-") or key.startswith("FREV-"):
        return list(STAGE_REPAIR_SCOPES.get(task.phase or "", []))
    return list(task.write_grants or [])


def confinement_stage(task: Task) -> Optional[str]:
    key = (task.task_key or "").upper()
    if key.startswith("TOP-REC-") or key.startswith("FREV-"):
        return task.phase
    return None


# ---------------------------------------------------------------------------
# File claims
# ---------------------------------------------------------------------------

def _active_claims(db: Session, project_id: str, path: str):
    return (db.query(FileClaim)
            .filter(FileClaim.project_id == project_id,
                    FileClaim.path == path,
                    FileClaim.released_at.is_(None)))


def claim_holder(db: Session, project_id: str, path: str,
                 excluding_task_id: str | None = None) -> Optional[FileClaim]:
    q = _active_claims(db, project_id, path)
    if excluding_task_id:
        q = q.filter(FileClaim.task_id != excluding_task_id)
    return q.first()


def claim_path(db: Session, *, project_id: str, task_id: str, agent_id: str | None,
               session_id: str | None, path: str) -> tuple[bool, str]:
    """Claim one path for a task. False and a reason when another task holds it."""
    holder = claim_holder(db, project_id, path, excluding_task_id=task_id)
    if holder is not None:
        return False, f"file is being written by another agent ({holder.task_id}); wait or report BLOCKED"
    existing = (db.query(FileClaim)
                .filter(FileClaim.project_id == project_id,
                        FileClaim.task_id == task_id,
                        FileClaim.path == path,
                        FileClaim.released_at.is_(None))
                .first())
    if existing is not None:
        existing.heartbeat_at = now_ms()
        return True, "renewed"
    db.add(FileClaim(
        id=new_id("clm"), project_id=project_id, task_id=task_id, agent_id=agent_id,
        session_id=session_id, path=path, created_at=now_ms(), heartbeat_at=now_ms(),
    ))
    # Flush so the next claim check in the same transaction sees this one.
    db.flush()
    return True, "claimed"


def renew_claims(db: Session, session_id: str | None) -> int:
    """Heartbeat renewal for long-running sessions."""
    if not session_id:
        return 0
    rows = (db.query(FileClaim)
            .filter(FileClaim.session_id == session_id, FileClaim.released_at.is_(None))
            .all())
    now = now_ms()
    for row in rows:
        row.heartbeat_at = now
    return len(rows)


def release_claims(db: Session, *, session_id: str | None = None, task_id: str | None = None,
                   reason: str = "completed") -> int:
    """Release claims on completion, failure, cancellation or recovery."""
    if not session_id and not task_id:
        return 0
    q = db.query(FileClaim).filter(FileClaim.released_at.is_(None))
    if session_id:
        q = q.filter(FileClaim.session_id == session_id)
    if task_id:
        q = q.filter(FileClaim.task_id == task_id)
    rows = q.all()
    now = now_ms()
    for row in rows:
        row.released_at = now
        row.release_reason = reason[:80]
    db.flush()
    return len(rows)


def sweep_expired_claims(db: Session, ttl_s: int = FILE_CLAIM_TTL_S) -> int:
    """Release claims whose heartbeat is older than the TTL (dead sessions)."""
    cutoff = now_ms() - max(60, ttl_s) * 1000
    rows = (db.query(FileClaim)
            .filter(FileClaim.released_at.is_(None), FileClaim.heartbeat_at < cutoff)
            .all())
    now = now_ms()
    for row in rows:
        row.released_at = now
        row.release_reason = "expired"
    db.flush()
    return len(rows)


# ---------------------------------------------------------------------------
# Workspace snapshot and change guard
# ---------------------------------------------------------------------------

def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def snapshot_workspace(workspace: str | Path | None) -> dict[str, dict[str, Any]]:
    """Record path -> sha256 (and content for small files) before a session."""
    if not workspace:
        return {}
    root = Path(workspace)
    if not root.exists():
        return {}
    snap: dict[str, dict[str, Any]] = {}
    total = 0
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".quarantine")]
        for name in filenames:
            if count >= SNAPSHOT_MAX_FILES:
                return snap
            full = Path(dirpath) / name
            try:
                rel = full.relative_to(root).as_posix()
            except ValueError:
                continue
            try:
                size = full.stat().st_size
                raw = full.read_bytes()
            except OSError:
                continue
            content = None
            if size <= SNAPSHOT_MAX_CONTENT_BYTES and total + size <= SNAPSHOT_MAX_TOTAL_BYTES:
                content = raw
                total += size
            snap[rel] = {"sha256": _sha256(raw), "content": content}
            count += 1
    return snap


def _current_hash(root: Path, rel: str) -> str | None:
    full = root / rel
    try:
        return _sha256(full.read_bytes())
    except OSError:
        return None


def _quarantine(root: Path, rel: str, session_id: str) -> str | None:
    """Copy one unauthorised file into the quarantine folder."""
    source = root / rel
    if not source.exists():
        return None
    target = root / QUARANTINE_DIR / (session_id or "unknown") / rel
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        return target.relative_to(root).as_posix()
    except OSError as exc:  # pragma: no cover - filesystem failure
        log.warning("quarantine failed for %s: %s", rel, exc)
        return None


def verify_and_recover(db: Session, *, execution: TaskExecution | None,
                       project_id: str, task_id: str, agent_key: str,
                       grants: list[str] | None, workspace: str | Path | None,
                       before: dict[str, dict[str, Any]] | None,
                       session_id: str | None,
                       after: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Compare the workspace with the snapshot and handle unauthorised changes.

    A change is restored only when the file still has the exact hash the agent
    produced. If another writer changed it, or no content backup exists, the
    file is quarantined instead. The function never overwrites another change.
    """
    if not workspace or before is None:
        return []
    root = Path(workspace)
    if not root.exists():
        return []
    # `after` is the state recorded when the session ended. Comparing with it
    # (not with the current state) proves whether a third party wrote later.
    if after is None:
        after = snapshot_workspace(root)
    records: list[dict[str, Any]] = []
    paths = sorted(set(before) | set(after))
    for rel in paths:
        old = before.get(rel)
        new = after.get(rel)
        old_hash = old["sha256"] if old else None
        new_hash = new["sha256"] if new else None
        if old_hash == new_hash:
            continue
        decision = check_write(agent_key, rel, grants or [], str(root))
        record: dict[str, Any] = {
            "path": rel,
            "before_sha256": old_hash,
            "after_sha256": new_hash,
            "status": "allowed" if decision.allowed else "violation",
        }
        if decision.allowed:
            records.append(record)
            continue

        try:
            other_holder = claim_holder(db, project_id, rel, excluding_task_id=task_id)
        except Exception:  # noqa: BLE001 - never fail the guard on a lookup
            other_holder = None
        current = _current_hash(root, rel)
        if other_holder is not None:
            record["status"] = "third_party_modified"
            record["reason"] = "another session holds a claim on this path; left untouched"
        elif current != new_hash:
            record["status"] = "third_party_modified"
            record["reason"] = "file changed after the session wrote it; left untouched"
        elif old is None:
            # New file outside scope: move to quarantine.
            qpath = _quarantine(root, rel, session_id or task_id)
            try:
                (root / rel).unlink()
            except OSError:
                pass
            record["status"] = "quarantined"
            record["quarantine_path"] = qpath
        elif old.get("content") is not None:
            content = old["content"]
            # Re-check the hash immediately before writing.
            if _current_hash(root, rel) == new_hash:
                try:
                    (root / rel).parent.mkdir(parents=True, exist_ok=True)
                    (root / rel).write_bytes(content)
                    record["status"] = "restored"
                except OSError as exc:  # pragma: no cover
                    record["status"] = "quarantined"
                    record["reason"] = f"restore failed: {exc}"
            else:
                record["status"] = "third_party_modified"
                record["reason"] = "file changed during restore; left untouched"
        else:
            # No content backup: isolate the unauthorised change.
            qpath = _quarantine(root, rel, session_id or task_id)
            if qpath:
                try:
                    (root / rel).unlink()
                except OSError:
                    pass
            record["status"] = "quarantined"
            record["quarantine_path"] = qpath
            record["reason"] = "no content backup; quarantined copy kept"

        if record["status"] in ("restored", "quarantined"):
            record["exists_after"] = _current_hash(root, rel) is not None
        records.append(record)
        try:
            audit(db, "permission.violation", actor_type="agent", actor_id=agent_key,
                  entity_type="task", entity_id=task_id,
                  after={"path": rel, "action": record["status"],
                         "reason": decision.reason},
                  commit=False)
        except Exception:  # noqa: BLE001
            pass

    if execution is not None:
        execution.modified_files = records[-500:]
    return records


# ---------------------------------------------------------------------------
# Broker
# ---------------------------------------------------------------------------

def parse_permission_request(data: dict[str, Any]) -> tuple[str, str, str | None]:
    """Return (action, resource, request_id) from an event payload.

    The OpenCode event shape has changed between versions. Unknown shapes end
    in a default-deny decision, never in an allow.
    """
    payload = data.get("permission") if isinstance(data.get("permission"), dict) else data
    request_id = (data.get("id") or data.get("requestID") or data.get("requestId")
                  or payload.get("id"))
    action = (payload.get("action") or payload.get("type") or payload.get("name") or "")
    resource = payload.get("resource") or payload.get("path") or payload.get("command")
    if not resource and action == "shell":
        # OpenCode v2.5.1 splits a compound shell command into one resource
        # per simple command (for example "cmd 2>&1" and "tee out.log").
        # Re-join those segments so every segment is checked, never dropped.
        resources = payload.get("resources")
        if isinstance(resources, list) and resources:
            resource = " | ".join(str(item) for item in resources)
    if not resource:
        patterns = payload.get("patterns") or payload.get("paths") or payload.get("resources")
        if isinstance(patterns, list) and patterns:
            resource = patterns[0] if len(patterns) == 1 else None
            if resource is None:
                return str(action), "", request_id
    return str(action), str(resource or ""), request_id


def decide(agent_key: str, action: str, resource: str, grants: list[str] | None = None,
           workspace: str | None = None) -> PermissionDecision:
    return check_action(agent_key, action, resource, grants or [], workspace)


def record_decision(db: Session, *, session_id: str | None, task_id: str | None,
                    agent_key: str, action: str, resource: str,
                    decision: PermissionDecision) -> None:
    try:
        audit(
            db,
            "permission.decision",
            actor_type="agent",
            actor_id=agent_key,
            entity_type="task",
            entity_id=task_id,
            after={"session_id": session_id, "action": action, "resource": resource,
                   "allowed": decision.allowed, "rule": decision.rule,
                   "reason": decision.reason},
            commit=False,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("permission audit failed: %s", exc)


def normalise_resource(resource: str, workspace: str | None) -> str | None:
    return normalize_path(resource, workspace)
