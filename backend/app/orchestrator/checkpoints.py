"""Durable checkpoints: write, validate, choose a resume, prune.

Phase 3, design §5.3 and §10. A checkpoint is one JSON manifest plus content
blobs of the changed files. It lives outside the project workspace
(``data/checkpoints/<execution_id>/<seq>/``), so it can never be mistaken for a
deliverable and no agent can write it.

Two rules are absolute:

* a checkpoint records observations, never power. It cannot grant a claim,
  change a write grant, or add a permission;
* the database row points at a manifest that already exists on disk. A crash
  can leave an unreferenced file, never a referenced half-written one.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from ..config import get_settings
from ..governance.policy import is_hard_denied
from ..models import (
    TERMINAL_EXECUTION_STATES,
    FileClaim,
    Task,
    TaskCheckpoint,
    TaskExecution,
    new_id,
    now_ms,
)
from .permissions import (
    SNAPSHOT_MAX_FILES,
    _sha256,
    snapshot_workspace,
)

log = logging.getLogger("orchestrator.checkpoints")

CHECKPOINT_VERSION = 1
RETAIN_COMPLETE = 2
MANIFEST_NAME = "manifest.json"
MANIFEST_TMP = "manifest.json.tmp"
#: Upper bound on the folder probes used to allocate a unique sequence.
SEQ_ALLOCATE_LIMIT = 10000


class CheckpointWriteRejected(Exception):
    """A writer that no longer owns the execution may not write a checkpoint."""



def checkpoint_root() -> Path:
    """Directory that holds every checkpoint (outside the workspaces)."""
    return Path(get_settings().checkpoint_dir)


# ---------------------------------------------------------------------------
# hashing helpers
# ---------------------------------------------------------------------------

def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      default=str).encode("utf-8")


def body_hash(manifest: dict[str, Any]) -> str:
    body = {k: v for k, v in manifest.items() if k != "integrity"}
    return _sha256(_canonical(body))


def manifest_hash(manifest: dict[str, Any]) -> str:
    """Hash of the manifest without its own ``manifest_sha256`` value."""
    body = {k: v for k, v in manifest.items() if k != "integrity"}
    integrity = dict(manifest.get("integrity") or {})
    integrity.pop("manifest_sha256", None)
    return _sha256(_canonical({**body, "integrity": integrity}))


# ---------------------------------------------------------------------------
# atomic file writes
# ---------------------------------------------------------------------------

def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:  # pragma: no cover - Windows directory handles vary
        return
    try:
        os.fsync(fd)
    except OSError:  # pragma: no cover
        pass
    finally:
        os.close(fd)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


# ---------------------------------------------------------------------------
# manifest construction
# ---------------------------------------------------------------------------

def _workspace_section(
    snapshot: dict[str, dict[str, Any]], target: Path, workspace_root: str,
) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    total = 0
    for rel in sorted(snapshot):
        info = snapshot[rel] or {}
        sha = info.get("sha256") or ""
        content = info.get("content")
        size = len(content) if isinstance(content, (bytes, bytearray)) else None
        if size is not None:
            total += size
        blob: Optional[str] = None
        # A hard-deny path is hashed but never copied and never restored.
        if content is not None and sha and not is_hard_denied(rel):
            blob = f"blobs/{sha}"
            target.joinpath("blobs").mkdir(parents=True, exist_ok=True)
            blob_path = target / blob
            if not blob_path.exists():
                _atomic_write(blob_path, bytes(content))
        files.append({"path": rel, "sha256": sha, "size": size, "blob": blob})
    return {
        "root": workspace_root,
        "manifest_sha256": _sha256(_canonical(files)),
        "file_count": len(files),
        "total_bytes": total,
        # The snapshot stops at the Phase 2 cap; the manifest says so.
        "truncated": len(files) >= SNAPSHOT_MAX_FILES,
        "files": files,
    }


def _claims_observed(db: Session, task_id: str) -> list[dict[str, Any]]:
    rows = (db.query(FileClaim)
            .filter(FileClaim.task_id == task_id,
                    FileClaim.released_at.is_(None))
            .all())
    return [
        {
            "path": row.path,
            "task_id": row.task_id,
            "agent_id": row.agent_id,
            "session_id": row.session_id,
            "heartbeat_at": row.heartbeat_at,
        }
        for row in rows
    ]


def _next_seq(db: Session, execution_id: str) -> int:
    last = (db.query(TaskCheckpoint.seq)
            .filter(TaskCheckpoint.execution_id == execution_id)
            .order_by(TaskCheckpoint.seq.desc())
            .first())
    return int(last[0]) + 1 if last else 1


def _allocate_target(db: Session, execution_id: str) -> tuple[int, Path]:
    """Take one checkpoint sequence and its private folder.

    ``mkdir(exist_ok=False)`` is atomic, so two processes that read the same
    ``_next_seq`` cannot share a folder: the loser moves to the next number.
    """
    root = checkpoint_root() / execution_id
    root.mkdir(parents=True, exist_ok=True)
    seq = _next_seq(db, execution_id)
    for _ in range(SEQ_ALLOCATE_LIMIT):
        target = root / str(seq)
        try:
            target.mkdir(exist_ok=False)
            return seq, target
        except FileExistsError:
            seq += 1
    raise RuntimeError(f"could not allocate a checkpoint folder for {execution_id}")


def _mark_write_invalid(db: Session, execution_id: str, owner_epoch: int) -> None:
    """Mark only this writer's failed attempt. Never a completed checkpoint."""
    try:
        db.query(TaskExecution).filter(
            TaskExecution.id == execution_id,
            TaskExecution.ownership_epoch == owner_epoch,
            TaskExecution.checkpoint_state == "writing",
        ).update({"checkpoint_state": "invalid"}, synchronize_session=False)
        db.commit()
    except Exception:  # noqa: BLE001 - the original error is the one to raise
        db.rollback()


def _owned_query(
    db: Session,
    execution_id: str,
    *,
    owner_instance_id: str,
    owner_epoch: int,
    allow_terminal: bool = False,
):
    """Rows this writer may still change: same instance, same ownership epoch.

    The epoch is the value the writer read when it claimed the execution, so a
    takeover that incremented the epoch makes every later write miss.
    """
    query = (db.query(TaskExecution)
             .filter(TaskExecution.id == execution_id,
                     TaskExecution.instance_id == owner_instance_id,
                     TaskExecution.ownership_epoch == owner_epoch))
    if not allow_terminal:
        query = query.filter(
            TaskExecution.state.is_(None)
            | ~TaskExecution.state.in_(TERMINAL_EXECUTION_STATES)
        )
    return query


def _resolve_workspace(project: Any, execution: Any, workspace: Any) -> str:
    raw = workspace or getattr(project, "workspace_path", None) \
        or getattr(execution, "workspace_path", None) or "."
    return str(Path(raw).resolve())


# ---------------------------------------------------------------------------
# write
# ---------------------------------------------------------------------------

def save_checkpoint(
    db: Session,
    *,
    execution: TaskExecution,
    task: Task,
    project: Any,
    owner_instance_id: str,
    owner_epoch: int,
    agent: Any = None,
    workspace: Any = None,
    snapshot: Optional[dict[str, dict[str, Any]]] = None,
    kind: str = "pre_session",
    grants: Optional[list[str]] = None,
    session_id: Optional[str] = None,
    last_operation: Optional[dict[str, Any]] = None,
    guard: Optional[dict[str, Any]] = None,
) -> Optional[TaskCheckpoint]:
    """Persist one complete checkpoint, or leave the row ``invalid``.

    Order (design §10.2): mark ``writing`` -> write blobs -> write manifest ->
    row + ``complete`` in one transaction. A failure never leaves a row that
    looks usable.

    Every write is gated on the execution still belonging to
    ``owner_instance_id`` at ``owner_epoch``. The two compare-and-set updates
    make a stale writer change nothing: it cannot replace ``checkpoint_id`` and
    it cannot reset the state of a checkpoint another writer completed.
    """
    exe_id = execution.id
    workspace_root = _resolve_workspace(project, execution, workspace)
    # A post-task checkpoint is written after the attempt ended, by the same
    # owner, so a terminal state is legal for it and for nothing else.
    allow_terminal = kind == "post_task"
    target: Optional[Path] = None
    try:
        applied = _owned_query(
            db, exe_id,
            owner_instance_id=owner_instance_id, owner_epoch=owner_epoch,
            allow_terminal=allow_terminal,
        ).update({"checkpoint_state": "writing"}, synchronize_session=False)
        db.commit()
        if not applied:
            raise CheckpointWriteRejected(
                f"execution {exe_id} is not owned by {owner_instance_id} "
                f"at epoch {owner_epoch}"
            )

        seq, target = _allocate_target(db, exe_id)
        checkpoint_id = new_id("ckp")

        snap = snapshot if snapshot is not None else snapshot_workspace(workspace_root)
        workspace_section = _workspace_section(snap, target, workspace_root)
        observed = _claims_observed(db, task.id)

        now = now_ms()
        task_grants = list(grants if grants is not None else [])
        manifest: dict[str, Any] = {
            "version": CHECKPOINT_VERSION,
            "checkpoint_id": checkpoint_id,
            "seq": seq,
            "kind": kind,
            "created_at": now,
            "execution": {
                "id": exe_id,
                "attempt": execution.attempt,
                "state": execution.state,
                "instance_id": execution.instance_id,
                "ownership_epoch": execution.ownership_epoch,
                "started_at": execution.locked_at,
                "last_progress_at": execution.heartbeat_at,
                "terminal_event": getattr(execution, "terminal_event", None),
            },
            "task": {
                "id": task.id,
                "task_key": task.task_key,
                "project_id": task.project_id,
                "phase": task.phase,
                "status": task.status,
                "retry_count": getattr(task, "retry_count", 0) or 0,
                "reassign_count": getattr(task, "reassign_count", 0) or 0,
                "grants_sha256": _sha256(_canonical(task_grants)),
                "last_completed_operation": last_operation or {},
            },
            "agent": {
                "id": getattr(agent, "id", None),
                "agent_key": getattr(agent, "agent_key", None),
                "model_used": getattr(execution, "model_used", None),
            },
            "session": {
                "session_id": session_id or execution.session_id,
                "message_count": getattr(execution, "session_message_count", None),
                "last_message_id": getattr(execution, "last_message_id", None),
            },
            "grants_in_force": task_grants,
            "claims_observed": observed,
            "workspace": workspace_section,
            "guard": {
                "pre_session_manifest_sha256": (guard or {}).get(
                    "pre_session_manifest_sha256"),
                "violations": int((guard or {}).get("violations") or 0),
            },
        }
        # `completed_at` is set only when the manifest is fully built, so a
        # reader can tell a finished manifest from a partial one.
        manifest["completed_at"] = now_ms()
        manifest["integrity"] = {"body_sha256": body_hash(manifest)}
        manifest["integrity"]["manifest_sha256"] = manifest_hash(manifest)

        _atomic_write(target / MANIFEST_NAME, _canonical(manifest))

        row = TaskCheckpoint(
            id=checkpoint_id,
            task_id=task.id,
            execution_id=exe_id,
            project_id=task.project_id,
            seq=seq,
            kind=kind,
            manifest_sha256=manifest["integrity"]["manifest_sha256"],
            manifest_path=str(target / MANIFEST_NAME),
            file_count=workspace_section["file_count"],
            total_bytes=workspace_section["total_bytes"],
            workspace_path=workspace_root,
            created_at=now,
        )
        db.add(row)
        db.flush()
        # Second compare-and-set: the writer that still owns the row publishes
        # the pointer. A losing writer rolls back and removes only its folder.
        applied = _owned_query(
            db, exe_id,
            owner_instance_id=owner_instance_id, owner_epoch=owner_epoch,
            allow_terminal=allow_terminal,
        ).update(
            {"checkpoint_id": checkpoint_id, "checkpoint_state": "complete"},
            synchronize_session=False,
        )
        if not applied:
            db.rollback()
            shutil.rmtree(target, ignore_errors=True)
            raise CheckpointWriteRejected(
                f"ownership of execution {exe_id} changed during the checkpoint write"
            )
        db.commit()
        # The checkpoint is durable now: a later pruning error must not delete
        # the folder or mark the state invalid.
        target = None
        _prune(db, task.id)
        return row
    except CheckpointWriteRejected:
        db.rollback()
        if target is not None:
            shutil.rmtree(target, ignore_errors=True)
        # Guarded: a takeover leaves the new owner's state alone.
        _mark_write_invalid(db, exe_id, owner_epoch)
        log.warning("checkpoint write rejected for execution %s", exe_id)
        raise
    except Exception as exc:  # noqa: BLE001 - a failed checkpoint must not lie
        db.rollback()
        if target is not None:
            shutil.rmtree(target, ignore_errors=True)
        log.warning("checkpoint write failed for execution %s: %s", exe_id, exc)
        _mark_write_invalid(db, exe_id, owner_epoch)
        raise


# ---------------------------------------------------------------------------
# retention
# ---------------------------------------------------------------------------

def _prune(db: Session, task_id: str, keep: int = RETAIN_COMPLETE) -> int:
    """Keep the newest ``keep`` valid checkpoints of one task.

    Runs only after the replacement checkpoint is committed, so the newest
    valid checkpoint is never deleted first (design §20.5).
    """
    rows = (db.query(TaskCheckpoint)
            .filter(TaskCheckpoint.task_id == task_id,
                    TaskCheckpoint.invalidated_at.is_(None))
            .order_by(TaskCheckpoint.seq.desc())
            .all())
    removed = 0
    for row in rows[keep:]:
        folder = Path(row.manifest_path).parent
        db.delete(row)
        db.commit()
        shutil.rmtree(folder, ignore_errors=True)
        removed += 1
    return removed


# ---------------------------------------------------------------------------
# validation and invalid marking
# ---------------------------------------------------------------------------

def mark_invalid(db: Session, row: TaskCheckpoint, reason: str) -> None:
    row.invalidated_at = row.invalidated_at or now_ms()
    row.invalid_reason = (reason or "invalid")[:200]
    exe = (db.query(TaskExecution).filter_by(id=row.execution_id).first()
           if row.execution_id else None)
    # Only the row this execution points at may mark it invalid; an older
    # checkpoint that fails validation never hides a newer, valid one.
    if exe is not None and exe.checkpoint_id == row.id:
        exe.checkpoint_state = "invalid"
    db.commit()


def load_manifest(row: TaskCheckpoint) -> tuple[Optional[dict[str, Any]], str]:
    """Read the manifest file. Returns (manifest, reason)."""
    folder = Path(row.manifest_path).parent
    if (folder / MANIFEST_TMP).exists():
        return None, "incomplete_write"
    path = Path(row.manifest_path)
    if not path.exists():
        return None, "manifest_missing"
    try:
        return json.loads(path.read_text(encoding="utf-8")), ""
    except (OSError, ValueError):
        return None, "manifest_unreadable"


def validate_checkpoint(
    db: Session,
    row: TaskCheckpoint,
    *,
    project: Any = None,
    check_blobs: bool = True,
) -> tuple[bool, str]:
    """Check every §10.3 gate that does not need the live policy.

    Returns (ok, reason). A False result never raises; the caller decides.
    """
    manifest, reason = load_manifest(row)
    if manifest is None:
        return False, reason
    if manifest.get("version") != CHECKPOINT_VERSION:
        return False, "unknown_version"
    if not manifest.get("completed_at"):
        return False, "incomplete_manifest"
    integrity = manifest.get("integrity") or {}
    if integrity.get("manifest_sha256") != manifest_hash(manifest):
        return False, "manifest_hash_mismatch"
    if integrity.get("body_sha256") != body_hash(manifest):
        return False, "body_hash_mismatch"
    if row.manifest_sha256 and integrity.get("manifest_sha256") != row.manifest_sha256:
        return False, "row_manifest_mismatch"
    if manifest.get("checkpoint_id") != row.id:
        return False, "checkpoint_identity_mismatch"
    if row.execution_id and (manifest.get("execution") or {}).get("id") != row.execution_id:
        return False, "execution_identity_mismatch"
    workspace = manifest.get("workspace") or {}
    if project is not None:
        expected = str(Path(project.workspace_path or ".").resolve())
        if workspace.get("root") != expected:
            return False, "workspace_root_mismatch"
    if check_blobs:
        folder = Path(row.manifest_path).parent
        for entry in workspace.get("files") or []:
            blob = entry.get("blob")
            if not blob:
                continue
            blob_path = folder / blob
            try:
                raw = blob_path.read_bytes()
            except OSError:
                return False, f"blob_missing:{entry.get('path')}"
            if _sha256(raw) != entry.get("sha256"):
                return False, f"blob_hash_mismatch:{entry.get('path')}"
    return True, "ok"


def latest_checkpoint(db: Session, execution_id: str) -> Optional[TaskCheckpoint]:
    return (db.query(TaskCheckpoint)
            .filter(TaskCheckpoint.execution_id == execution_id)
            .order_by(TaskCheckpoint.seq.desc())
            .first())


def newest_valid_checkpoint(db: Session, execution_id: str,
                            *, project: Any = None) -> Optional[TaskCheckpoint]:
    for row in (db.query(TaskCheckpoint)
                .filter(TaskCheckpoint.execution_id == execution_id,
                        TaskCheckpoint.invalidated_at.is_(None))
                .order_by(TaskCheckpoint.seq.desc())
                .all()):
        ok, reason = validate_checkpoint(db, row, project=project)
        if ok:
            return row
        mark_invalid(db, row, reason)
    return None


# ---------------------------------------------------------------------------
# resume decision (design §10.3)
# ---------------------------------------------------------------------------

def _current_hashes(workspace_root: str,
                    files: list[dict[str, Any]]) -> dict[str, Optional[str]]:
    root = Path(workspace_root)
    out: dict[str, Optional[str]] = {}
    for entry in files:
        rel = entry.get("path") or ""
        try:
            out[rel] = _sha256((root / rel).read_bytes())
        except OSError:
            out[rel] = None
    return out


def choose_resume(db: Session, execution: TaskExecution, project: Any) -> dict[str, Any]:
    """Decide what a checkpoint allows. Never resumes by itself.

    Returns ``{"decision", "reason", "checkpoint_id"}``. Only a caller that has
    also revalidated the lease, the ownership epoch, the agent permissions and
    the live file claims may act on it.
    """
    row = newest_valid_checkpoint(db, execution.id, project=project)
    if row is None:
        return {"decision": "restart_clean", "reason": "no_valid_checkpoint",
                "checkpoint_id": None}
    manifest, reason = load_manifest(row)
    if manifest is None:  # pragma: no cover - newest_valid_checkpoint guards it
        return {"decision": "restart_clean", "reason": reason, "checkpoint_id": row.id}

    files = (manifest.get("workspace") or {}).get("files") or []
    workspace_root = (manifest.get("workspace") or {}).get("root")
    if not workspace_root:
        return {"decision": "restart_clean", "reason": "no_workspace_root",
                "checkpoint_id": row.id}

    # Gate 6: live claims are read fresh. A path now held by another task can
    # never be restored, whatever the manifest says.
    from .permissions import claim_holder

    task_id = manifest.get("task", {}).get("id") or execution.task_id
    for entry in files:
        rel = entry.get("path") or ""
        if not rel:
            continue
        holder = claim_holder(db, row.project_id, rel, excluding_task_id=task_id)
        if holder is not None:
            return {"decision": "needs_repair", "reason": f"claim_held:{rel}",
                    "checkpoint_id": row.id}

    current = _current_hashes(workspace_root, files)
    changed = [rel for rel, sha in current.items()
               if sha is not None and sha != dict(
                   (f.get("path"), f.get("sha256")) for f in files).get(rel)]
    missing = [rel for rel, sha in current.items() if sha is None]
    if not changed and not missing:
        return {"decision": "resume_prompt", "reason": "workspace_matches",
                "checkpoint_id": row.id}

    # A file the checkpoint holds can be restored; a hard-deny path never can.
    restorable = {f.get("path") for f in files if f.get("blob")}
    if all(rel in restorable and not is_hard_denied(rel)
           for rel in changed + missing):
        return {"decision": "restore_then_resume", "reason": "workspace_differs",
                "checkpoint_id": row.id}
    return {"decision": "restart_clean", "reason": "workspace_differs_unattributed",
            "checkpoint_id": row.id}
