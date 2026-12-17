"""Orchestrator service: asyncio event consumer + dispatcher + stage driver."""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re
import time
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from ..activity import emit
from ..audit.service import audit
from ..config import DEFAULT_MODEL_TIERS, get_settings
from ..db import db_session
from ..decisions.service import (
    create_proposal,
    escalate_stale_questions,
    resolve_decision,
    resolve_open_questions,
)
from ..models import (
    Agent,
    AgentQuestion,
    Communication,
    Decision,
    Project,
    Requirement,
    RequirementCoverage,
    Task,
    TaskDependency,
    TaskDeliverable,
    TaskExecution,
    new_id,
    now_ms,
)
from ..notifications.service import notify_major
from ..opencode.client import OpenCodeClient
from ..org.catalog import agent_def, is_active_agent_key
from ..governance.policy import PermissionDecision, scopes_overlap
from ..tasks.engine import claim_execution, complete_execution, fail_execution, ready_tasks
from . import lease as dispatcher_lease
from .lifecycle import (
    active_agent_counts,
    active_executions,
    close_orphan,
    is_terminal,
    set_owner,
    transition,
)
from .permissions import (
    STAGE_REPAIR_SCOPES,
    claim_path,
    decide,
    grants_for_task,
    normalise_resource,
    parse_permission_request,
    record_decision,
    release_claims,
    renew_claims,
    snapshot_workspace,
    sweep_expired_claims,
    verify_and_recover,
)
from ..tickets.service import active_ticket_project_ids, on_task_completed
from .prompts import build_task_packet
from .pubsub import bus  # noqa: F401  (re-exported)
from .report import (
    STATUS_BLOCKED,
    STATUS_NEEDS_CLARIFICATION,
    TaskReport,
    parse_task_report,
)
from .stages import (
    LEGACY_STATUS_MAP,
    LIVE_STATUSES,
    STAGE_BY_KEY,
    STAGES,
    agent_id_for,
    default_agent_for_type,
    recompute_progress,
    stage_tasks,
)

log = logging.getLogger("orchestrator.service")

PROMPT_TIMEOUT_S = 1800.0
TICK_S = 1.5
RECOVERY_STALE_MS = 45 * 60 * 1000

# Autonomous recovery bounds. Every loop is finite: after these limits the
# CTO records a decision and the Product Owner is notified instead of the
# project waiting silently forever.
MAX_AUTO_REASSIGN = 2
MAX_AUTO_RESTART = 2
SECURITY_REMEDIATION_LIMIT = 2
MAX_TOP_RECOVERIES = 3
STALL_TRIGGER_S = 8 * 60
QUERY_TIMEOUT_DEFAULT_S = 900
TOP_AGENT_KEY = "chief-ai-officer"
REVIEW_TAG = "[awaiting-review]"
REVIEW_PREFIX = "FREV-"

# Agents that may pick up a task of a given type when its assigned owner is
# saturated (work stealing). Restricted to the same discipline so write scopes
# and quality expectations still hold — never an arbitrary agent.
TYPE_ELIGIBLE_AGENTS: dict[str, tuple[str, ...]] = {
    "requirement": ("product-manager",),
    "architecture": ("solution-architect", "ui-ux-designer"),
    "development": ("backend-developer", "frontend-developer", "database-engineer"),
    "frontend": ("frontend-developer",),
    "backend": ("backend-developer", "database-engineer"),
    "database": ("database-engineer",),
    "testing": ("qa-engineer",),
    "security": ("security-engineer",),
    "devops": ("devops-engineer",),
    "documentation": ("technical-writer",),
    "release": ("release-manager", "cto"),
    "management": ("chief-ai-officer", "engineering-manager", "cto"),
}
PRIORITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
RATE_LIMIT_NEEDLES = (
    "429", "rate limit", "rate-limit", "free-limit", "freeusage", "free usage",
    "quota", "too many requests", "retryafterms", "resource_exhausted",
)
TRANSIENT_NEEDLES = (
    "model is unavailable", "503", "timeout", "timed out", "connection reset",
    "connection refused", "service unavailable", "upstream request failed",
    "temporarily unavailable",
)

# in-memory registries (single-process orchestrator)
_sessions: dict[str, dict[str, Any]] = {}       # sessionID -> ctx
_waiters: dict[str, asyncio.Future] = {}       # sessionID -> future
# Running executions per agent. An agent may run up to `max_parallel_tasks`
# concurrent sessions; the global ceiling still applies on top.
_agent_runs: dict[str, int] = {}
_busy_agents: set[str] = set()                 # agents with >= 1 running execution
_scheduled_tasks: set[str] = set()             # tasks already handed to a session
_watchdog_released_tasks: set[str] = set()     # tasks whose capacity watchdog already released
_file_snapshots: dict[str, dict] = {}          # sessionID -> workspace snapshot
_rr_cursor = 0                                 # per-project fairness rotation
_last_action_written: dict[str, float] = {}    # agent id -> last db write time
_oc: Optional[OpenCodeClient] = None
_tasks_spawned = 0

# Phase 3 M1: durable execution ownership + the single dispatcher lease.
_instance_id = dispatcher_lease.INSTANCE_ID
_lease_held = False
# True only when this process went through start_orchestrator(). Tests call the
# worker functions directly, so the lease gate must not apply to them.
_lease_required = False
_last_lease_renew = 0.0
LEASE_TTL_S = int(os.environ.get("ORCH_LEASE_TTL_S", "60"))
LEASE_RENEW_S = max(5, LEASE_TTL_S // 3)

_stop = asyncio.Event()
_main_task: Optional[asyncio.Task] = None
_emergency_active = False


def _enabled() -> bool:
    return os.environ.get("ORCH_DISPATCH_ENABLED", "1").lower() not in ("0", "false", "no")


# ---------------------------------------------------------------------------
# lifecycle
# ---------------------------------------------------------------------------

async def start_orchestrator() -> None:
    global _main_task, _oc, _lease_held, _lease_required
    if not _enabled():
        log.info("orchestrator dispatch disabled (ORCH_DISPATCH_ENABLED)")
        return
    _stop.clear()
    try:
        _oc = OpenCodeClient(timeout=PROMPT_TIMEOUT_S)
    except Exception as e:  # noqa: BLE001 — keep API up even if OpenCode creds missing
        log.error("cannot init OpenCodeClient: %s", e)
        _oc = None
    _lease_required = True
    if not _acquire_lease():
        log.warning(
            "another orchestrator instance holds the dispatcher lease; this process "
            "serves the API but stays standby and will not dispatch"
        )
        return
    recover_on_boot()
    _main_task = asyncio.create_task(_loop(), name="orchestrator-loop")
    log.info("orchestrator started (instance %s)", _instance_id)


def _acquire_lease() -> bool:
    """Take the single dispatcher lease. False means another process owns it."""
    global _lease_held, _last_lease_renew
    try:
        with db_session() as db:
            _lease_held = dispatcher_lease.acquire(
                db, instance_id=_instance_id, ttl_s=LEASE_TTL_S
            )
            if not _lease_held:
                info = dispatcher_lease.holder(db)
                log.warning("lease held by %s", info)
        _last_lease_renew = time.time()
        return _lease_held
    except Exception as e:  # noqa: BLE001 — never take the API down for a lease
        log.error("could not acquire the dispatcher lease: %s", e)
        _lease_held = False
        return False


def _renew_lease() -> None:
    """Renew the lease on a timer. Losing it stops dispatch and event handling."""
    global _lease_held, _last_lease_renew
    if not _lease_held:
        return
    if time.time() - _last_lease_renew < LEASE_RENEW_S:
        return
    try:
        with db_session() as db:
            _lease_held = dispatcher_lease.renew(
                db, instance_id=_instance_id, ttl_s=LEASE_TTL_S
            )
        _last_lease_renew = time.time()
        if not _lease_held:
            log.error(
                "dispatcher lease lost by %s; dispatch and event handling stop",
                _instance_id,
            )
    except Exception as e:  # noqa: BLE001
        log.warning("lease renewal failed: %s", e)


async def stop_orchestrator() -> None:
    global _main_task, _lease_held
    _stop.set()
    if _main_task:
        _main_task.cancel()
        try:
            await _main_task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
    if _oc:
        try:
            await _oc.aclose()
        except Exception:  # noqa: BLE001
            pass
    _main_task = None
    if _lease_held:
        try:
            with db_session() as db:
                dispatcher_lease.release(db, instance_id=_instance_id)
        except Exception as e:  # noqa: BLE001
            log.warning("lease release failed: %s", e)
        _lease_held = False
    log.info("orchestrator stopped")


def recover_on_boot(db: Optional[Session] = None) -> None:
    """Close executions left open by a previous process (Phase 3 M1).

    M1 does not talk to the OpenCode server yet: it only ends the durable
    lifecycle of every row a dead process left open, with a recorded reason, so
    no task is dispatched on top of an undecided execution. Orphan-session
    reconciliation and re-attachment are milestone M2.

    Pass ``db`` to run recovery inside an existing session; this is what tests
    use, so they see their own uncommitted rows.
    """
    try:
        if db is not None:
            _recover_orphans(db)
            return
        with db_session() as session:
            _recover_orphans(session)
    except Exception as e:  # noqa: BLE001
        log.error("boot recovery failed: %s", e)


def _recover_orphans(db: Session) -> None:
    from .checkpoints import choose_resume

    for exe in active_executions(db):
        previous_owner = exe.instance_id
        previous_epoch = exe.ownership_epoch
        state_at_boot = exe.state
        detail = {"previous_instance": previous_owner,
                  "previous_epoch": previous_epoch,
                  "state_at_boot": state_at_boot}
        # Production takeover: this process owns the decision, so the epoch
        # moves. Any later write by the old instance is rejected.
        try:
            if exe.instance_id is not None:
                set_owner(db, exe.id, _instance_id, expected_epoch=None, commit=False)
                db.expire(exe)
                detail["new_instance"] = _instance_id
                detail["ownership_epoch_after"] = exe.ownership_epoch
        except Exception as exc:  # noqa: BLE001 - recovery must still finish
            db.rollback()
            log.warning("ownership takeover failed for execution %s: %s",
                        exe.id, exc)
            detail["ownership_takeover_error"] = str(exc)[:200]
        # M1 validates the checkpoint and records the resume decision. It never
        # resumes on its own: a checkpoint is evidence, not permission. The
        # decision is what M2 reconciliation acts on.
        try:
            task_row = db.query(Task).filter_by(id=exe.task_id).first()
            project_row = (db.query(Project).filter_by(id=task_row.project_id).first()
                           if task_row is not None else None)
            if project_row is not None:
                decision = choose_resume(db, exe, project_row)
                detail["checkpoint_id"] = decision["checkpoint_id"]
                detail["resume_decision"] = decision["decision"]
                detail["resume_reason"] = decision["reason"]
        except Exception as exc:  # noqa: BLE001 - recovery must still finish
            log.warning("checkpoint review failed for execution %s: %s", exe.id, exc)
            detail["checkpoint_review_error"] = str(exc)[:200]
        close_orphan(
            db, exe,
            reason_code="restart_orphan",
            actor="orchestrator",
            detail=detail,
            to_state="cancelled",
        )
        exe = db.query(TaskExecution).filter_by(id=exe.id).first()
        if exe is None:
            continue
        exe.error = (exe.error or "") + " [orchestrator restart: orphaned execution]"
        exe.finished_at = exe.finished_at or now_ms()
        task = db.query(Task).filter_by(id=exe.task_id).first()
        if task and task.status in ("in_progress", "assigned"):
            task.status = "backlog"
            task.ready_at = now_ms()
            task.next_attempt_at = None
        if exe.agent_id:
            agent = db.query(Agent).filter_by(id=exe.agent_id).first()
            if agent and agent.status == "working":
                agent.status = "idle"
                agent.current_task_id = None
    # Safety net: any agent stuck "working" with no active execution.
    running_agent_ids = set(active_agent_counts(db))
    stuck = db.query(Agent).filter(Agent.status == "working").all()
    for a in stuck:
        if a.id not in running_agent_ids:
            a.status = "idle"
            a.current_task_id = None
            a.last_action = (a.last_action or "") + " [recovered: no running execution]"
    db.commit()
    _busy_agents.clear()
    _agent_runs.clear()
    _scheduled_tasks.clear()
    _watchdog_released_tasks.clear()


# ---------------------------------------------------------------------------
# main loop
# ---------------------------------------------------------------------------

async def _loop() -> None:
    event_task = asyncio.create_task(_event_consumer(), name="oc-events")
    try:
        while not _stop.is_set():
            try:
                _tick()   # sync + fast; must run on the event-loop thread to spawn tasks
            except Exception as e:  # noqa: BLE001
                log.exception("tick failed: %s", e)
            try:
                await asyncio.wait_for(_stop.wait(), timeout=TICK_S)
            except asyncio.TimeoutError:
                pass
    finally:
        event_task.cancel()


def _tick() -> None:
    """One scheduling pass: stage driver first, then watchdog, cleanup, dispatch."""
    global _emergency_active
    _renew_lease()
    try:
        from ..governance.state import is_emergency_stopped

        if is_emergency_stopped():
            _enforce_emergency_stop()
            return
        if _emergency_active:
            _emergency_active = False
            log.info("emergency stop cleared; resuming scheduling")
    except Exception as e:  # noqa: BLE001 — never let the stop check kill the loop
        log.warning("emergency-stop check failed: %s", e)

    try:
        _stage_driver()
    except Exception as e:  # noqa: BLE001
        log.exception("stage driver error: %s", e)
    try:
        _watchdog_stale_executions()
    except Exception as e:  # noqa: BLE001
        log.warning("watchdog error: %s", e)
    try:
        _cleanup_stale_agents()
    except Exception as e:  # noqa: BLE001
        log.warning("stale-agent cleanup error: %s", e)
    try:
        _resolve_questions()
    except Exception as e:  # noqa: BLE001
        log.warning("question resolution error: %s", e)
    try:
        _recover_tasks()
    except Exception as e:  # noqa: BLE001
        log.warning("task recovery error: %s", e)
    try:
        _recover_stalled_projects()
    except Exception as e:  # noqa: BLE001
        log.warning("stall recovery error: %s", e)
    try:
        with db_session() as db:
            sweep_expired_claims(db)
            db.commit()
    except Exception as e:  # noqa: BLE001
        log.warning("claim sweep failed: %s", e)
    _dispatch()


def _enforce_emergency_stop() -> None:
    """Halt all scheduling and interrupt in-flight agent sessions (best effort)."""
    global _emergency_active
    if _emergency_active:
        return
    _emergency_active = True
    log.warning("EMERGENCY STOP active: halting dispatch and interrupting sessions")
    if _oc is None or not _sessions:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    for session_id in list(_sessions):
        loop.create_task(_interrupt_quiet(session_id))


async def _interrupt_quiet(session_id: str) -> None:
    try:
        if _oc is not None:
            await _oc.interrupt(session_id)
    except Exception as e:  # noqa: BLE001
        log.warning("emergency interrupt failed for %s: %s", session_id, e)


def _watchdog_stale_executions() -> None:
    """Requeue long-stalled executions that stopped heartbeating (best-effort)."""
    try:
        with db_session() as db:
            now = now_ms()
            # 20 min stale threshold
            stale = (db.query(TaskExecution)
                     .filter(TaskExecution.status == "running")
                     .all())
            changed = False
            for exe in stale:
                last = exe.heartbeat_at or exe.locked_at or exe.created_at
                if not last or (now - last) < (20 * 60 * 1000):
                    continue
                # Skip only executions that still have a live in-memory session;
                # the same agent may legitimately run other tasks in parallel.
                if exe.session_id and exe.session_id in _sessions:
                    continue
                # A standby process, or one that lost the row, must not close it.
                if exe.instance_id is not None and exe.instance_id != _instance_id:
                    continue
                # One writer: the lifecycle transition sets the state and the
                # legacy status together, so they can never disagree.
                closed = close_orphan(
                    db, exe,
                    reason_code="watchdog_stale",
                    actor="watchdog",
                    detail={"last_progress_at": last, "state_before": exe.state},
                    to_state="cancelled",
                )
                if not closed:
                    continue
                exe = db.query(TaskExecution).filter_by(id=exe.id).first()
                if exe is None:
                    continue
                exe.error = (exe.error or "") + " [watchdog: stale execution]"
                exe.finished_at = exe.finished_at or now
                task = db.query(Task).filter_by(id=exe.task_id).first()
                if task and task.status in ("in_progress", "assigned"):
                    task.status = "backlog"
                    task.blocked_reason = None
                    task.ready_at = now
                    task.next_attempt_at = None
                if exe.agent_id:
                    ag = db.query(Agent).filter_by(id=exe.agent_id).first()
                    if ag and ag.status == "working":
                        ag.status = "idle"
                        ag.current_task_id = None
                        ag.last_action = (ag.last_action or "") + " [watchdog recovery]"
                # Reconcile in-memory capacity: release one reservation for this
                # execution, but never below the durable active count for the agent.
                if exe.agent_id:
                    durable_remaining = active_agent_counts(db).get(exe.agent_id, 0)
                    current = _agent_runs.get(exe.agent_id, 0)
                    new_count = max(durable_remaining, current - 1)
                    if new_count > 0:
                        _agent_runs[exe.agent_id] = new_count
                        _busy_agents.add(exe.agent_id)
                    else:
                        _agent_runs.pop(exe.agent_id, None)
                        _busy_agents.discard(exe.agent_id)
                if exe.id not in _watchdog_released_tasks:
                    _watchdog_released_tasks.add(exe.id)
                if task is not None:
                    _scheduled_tasks.discard(task.id)
                    _watchdog_released_tasks.add(task.id)
                changed = True
            if changed:
                db.commit()
    except Exception as e:  # noqa: BLE001
        log.warning("watchdog_stale_executions failed: %s", e)


def _resolve_questions() -> None:
    """Resolve every open agent question through the autonomous hierarchy.

    The central decision engine searches prior decisions, the approved SRS and
    architecture, then records a decision with rationale and unblocks the task.
    Stale questions are escalated to the CTO / Deputy CTO. No human gate.
    """
    try:
        from ..models import Setting

        with db_session() as db:
            resolved = resolve_open_questions(db, actor_id="decision-engine")
            if resolved:
                log.info("auto-resolved %d question(s)", len(resolved))
            timeout_s = QUERY_TIMEOUT_DEFAULT_S
            row = db.get(Setting, "query_resolution")
            if row and row.value:
                try:
                    timeout_s = max(1, int(row.value.get("timeout_s", QUERY_TIMEOUT_DEFAULT_S)))
                except (TypeError, ValueError):
                    pass
            escalated = escalate_stale_questions(db, timeout_s=timeout_s, actor_id="system")
            if escalated:
                log.info("escalated %d stale question(s)", len(escalated))
    except Exception as e:  # noqa: BLE001
        log.warning("_resolve_questions failed: %s", e)


def _alternate_agent(db: Session, task: Task) -> Optional[Agent]:
    """Pick a different idle agent, preferring the type's default specialist."""
    wanted = default_agent_for_type(task.type)
    idle = db.query(Agent).filter(Agent.status == "idle",
                                Agent.status != "retired").all()
    for agent in idle:
        if agent.id != task.assigned_agent_id and agent.agent_key == wanted:
            return agent
    for agent in idle:
        if agent.id != task.assigned_agent_id:
            return agent
    return None


def _failure_reviews(db: Session, project_id: str, task_key: str) -> list[Task]:
    """Existing failure-review tasks for one failed task, oldest first."""
    prefix = f"{REVIEW_PREFIX}{task_key}-"
    rows = (db.query(Task)
            .filter(Task.project_id == project_id,
                    Task.task_key.like(f"{prefix}%"))
            .all())
    return sorted(rows, key=lambda t: t.task_key)


REVIEW_TERMINAL = ("completed", "failed", "cancelled")


def _review_pending(review: Task) -> bool:
    """True while a review task can still run or is running."""
    return review.status not in REVIEW_TERMINAL


def _review_origin(task_key: str) -> Optional[str]:
    """Return the original task key for a review task key (FREV-<key>-<n>)."""
    match = re.match(rf"^{REVIEW_PREFIX}(.+)-(\d+)$", task_key or "", re.I)
    return match.group(1) if match else None


def _has_pending_review(db: Session, project_id: str, task_key: str) -> bool:
    """True while an existing agent has a failure review in progress."""
    return any(_review_pending(r)
               for r in _failure_reviews(db, project_id, task_key))


def _is_nonblocking_question(question: AgentQuestion) -> bool:
    text = (question.question or "").strip().lower()
    return (
        text.startswith("none blocking")
        or text in {"none", "none.", "no blocking question", "no blocking issues"}
    )


def _missing_deliverables_resolved(project: Project, blocked_reason: str) -> bool:
    """Return true when every path named by a missing-deliverable block exists."""
    marker = "missing deliverables:"
    lower = (blocked_reason or "").lower()
    if marker not in lower:
        return False
    detail = (blocked_reason or "").split(marker, 1)[1]
    candidates: list[str] = []
    pieces: list[str] = []
    start = 0
    depth = 0
    for index, char in enumerate(detail):
        if char == "(":
            depth += 1
        elif char == ")" and depth:
            depth -= 1
        elif char in ",;" and depth == 0:
            pieces.append(detail[start:index])
            start = index + 1
    pieces.append(detail[start:])
    for piece in pieces:
        candidate = piece.strip().split(" ", 1)[0].strip("`'\"")
        candidate = candidate.split("(", 1)[0].strip()
        if candidate:
            candidates.append(candidate)
    if not candidates:
        return False
    workspace = Path(project.workspace_path) if project.workspace_path else None
    if workspace is None:
        return False
    root = workspace.resolve()
    for candidate in candidates:
        rel = candidate.replace("\\", "/").strip("/")
        if not rel or ".." in Path(rel).parts:
            return False
        try:
            target = (root / rel).resolve()
            target.relative_to(root)
        except (OSError, ValueError):
            return False
        if not target.is_file():
            return False
    return True


def _review_agent_id(db: Session, task: Task,
                     exclude_id: Optional[str] = None) -> Optional[str]:
    """Pick an existing agent to review why ``task`` failed."""
    top = agent_id_for(db, TOP_AGENT_KEY)
    if top is not None and top != exclude_id:
        return top
    alt = _alternate_agent(db, task)
    if alt is not None and alt.id != exclude_id:
        return alt.id
    q = db.query(Agent).filter(Agent.status != "retired")
    if exclude_id:
        q = q.filter(Agent.id != exclude_id)
    others = q.all()
    if others:
        for a in others:
            if a.id != task.assigned_agent_id:
                return a.id
        return others[0].id
    if task.assigned_agent_id and task.assigned_agent_id != exclude_id:
        return task.assigned_agent_id
    return None


def _raise_failure_review(db: Session, project: Project, task: Task,
                          n: int, *, exclude_agent_id: Optional[str] = None,
                          cause: Optional[str] = None) -> Optional[Task]:
    """Create a review task for one failed task, assigned to an existing agent."""
    agent_id = _review_agent_id(db, task, exclude_id=exclude_agent_id)
    if agent_id is None:
        log.warning("no agent available to review failure of %s", task.task_key)
        return None
    reason = (task.blocked_reason or "unknown failure")[:800]
    cause_line = f"Previous review failed: {cause}\n" if cause else ""
    recent = (db.query(TaskExecution)
              .filter_by(task_id=task.id)
              .order_by(TaskExecution.locked_at.desc())
              .limit(3).all())
    history = "\n".join(
        f"- attempt {e.attempt}: {e.status}: {(e.error or 'no error text')[:200]}"
        for e in recent
    ) or "- no execution rows"
    review = Task(
        id=new_id("tsk"), project_id=project.id,
        task_key=f"{REVIEW_PREFIX}{task.task_key}-{n}",
        title=f"Review failure of {task.task_key} and fix the cause",
        description=(
            f"Task {task.task_key} ({task.title}) failed and must NOT be retried "
            "blindly. As an existing agent in this organisation, review why it "
            "failed and fix the cause.\n"
            f"Failure reason: {reason}\n"
            f"Attempts so far: {task.attempt_count or 0}\n"
            f"{cause_line}"
            "Recent executions:\n"
            f"{history}\n"
            "1. Read the task description, its reports, recent execution records "
            "and the workspace.\n"
            "2. Find the real root cause of the failure (wrong path, missing "
            "permission, missing input file, bad prompt, broken deliverable).\n"
            "3. Fix the root cause in the workspace (write only in the folders "
            "granted to this task). If the task deliverable itself is missing, "
            "complete it.\n"
            f"4. Write your findings to reports/failure-review-{task.task_key}-{n}.md.\n"
            "5. Report DONE with real verification. The failed task is re-queued "
            "automatically after this review completes."
        ),
        type="management", assigned_agent_id=agent_id, priority="high",
        phase=task.phase, status="backlog", ready_at=now_ms(),
        write_grants=list(STAGE_REPAIR_SCOPES.get(task.phase or "", [])),
        definition_of_done=(
            f"Root cause of the {task.task_key} failure is identified, fixed and "
            "recorded in the review report."
        ),
    )
    db.add(review)
    db.flush()
    return review


def _report_recovery_failure(db: Session, task: Task, project: Project) -> None:
    """Record a CTO decision and notify the Product Owner once recovery is exhausted."""
    existing = (
        db.query(Decision)
        .filter_by(project_id=project.id, kind="technical", status="accepted",
                   source_task_id=task.id)
        .first()
    )
    if existing is not None:
        return
    reason = (task.blocked_reason or "unknown blocker")[:600]
    try:
        proposal = create_proposal(
            db,
            title=f"Recovery exhausted: {task.task_key}",
            body=f"Task {task.task_key} could not be recovered automatically after bounded "
                 f"retries. Reason: {reason}",
            kind="technical",
            project_id=project.id,
            source_task_id=task.id,
            actor_type="system",
            actor_id="agent-monitor",
        )
        resolve_decision(
            db,
            proposal.id,
            decided_by="cto",
            actor_type="agent",
            selected_decision=(
                "PM/CTO review required: split or reassign the blocked task and resume "
                "execution. The project stays active; the Product Owner is informed."
            ),
            rationale=(
                "Bounded autonomous recovery was exhausted. A recorded CTO decision "
                "prevents an indefinite silent stall and gives the PM a concrete action."
            ),
            alternatives=["Loop indefinitely", "Abandon the project"],
            risk_assessment={"level": "high", "recovery": "exhausted"},
            instructions="PM reviews the blocker, decomposes or reassigns the task, then resumes.",
            authority_level="ai_executive",
        )
    except Exception as e:  # noqa: BLE001
        log.warning("could not record recovery decision for %s: %s", task.task_key, e)
    notify_major(
        db,
        event_key=f"recovery.failed:{task.id}",
        category="recovery",
        title=f"Autonomous recovery failed: {task.task_key}"[:200],
        body=reason,
        project_id=project.id,
        task_id=task.id,
        href=f"/projects/{project.id}",
        commit=True,
    )


def _find_dependency_cycles(db: Session, project_id: str) -> list[list[Task]]:
    tasks = db.query(Task).filter_by(project_id=project_id).all()
    by_id = {t.id: t for t in tasks}
    graph: dict[str, list[str]] = {}
    for t in tasks:
        deps = db.query(TaskDependency).filter_by(task_id=t.id).all()
        graph[t.id] = [d.depends_on_task_id for d in deps if d.depends_on_task_id in by_id]

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {tid: WHITE for tid in graph}
    cycles: list[list[Task]] = []

    def dfs(node: str, stack: list[str]) -> None:
        color[node] = GRAY
        stack.append(node)
        for nxt in graph.get(node, []):
            if color.get(nxt) == GRAY:
                idx = stack.index(nxt)
                cycles.append([by_id[x] for x in stack[idx:]])
            elif color.get(nxt) == WHITE:
                dfs(nxt, stack)
        stack.pop()
        color[node] = BLACK

    for tid in graph:
        if color[tid] == WHITE:
            dfs(tid, [])
    return cycles


def _break_circular_dependencies(db: Session, project: Project) -> None:
    changed = False
    for cycle in _find_dependency_cycles(db, project.id):
        if not cycle:
            continue
        dependent, dependency = cycle[-1], cycle[0]
        edge = (
            db.query(TaskDependency)
            .filter_by(task_id=dependent.id, depends_on_task_id=dependency.id)
            .first()
        )
        if edge is None:
            continue
        db.delete(edge)
        if dependent.status in ("blocked", "backlog"):
            dependent.status = "backlog"
            dependent.blocked_reason = "circular dependency broken automatically"
        changed = True
        emit(
            db,
            "dependency.cycle_broken",
            f"Broke circular dependency {dependency.task_key} -> {dependent.task_key}",
            project_id=project.id,
            task_id=dependent.id,
            commit=False,
        )
    if changed:
        db.commit()


def _recover_tasks() -> None:
    """Keep execution moving without human intervention.

    * break circular dependencies
    * reassign and requeue failed tasks (bounded)
    * restart blocked tasks whose question has been answered (bounded)
    * after the bound, record a CTO decision and notify the Product Owner
    """
    try:
        with db_session() as db:
            projects = {p.id: p for p in db.query(Project).all()}
            for project in projects.values():
                if project.status in ("completed", "cancelled", "draft", "awaiting_requirements"):
                    continue
                if project.paused_at:
                    continue
                _break_circular_dependencies(db, project)

            changed = False
            for task in db.query(Task).filter(Task.status == "failed").all():
                project = projects.get(task.project_id)
                if project is None or project.paused_at:
                    continue
                if project.status in ("completed", "cancelled"):
                    continue
                # Guard: while a top-agent recovery task is in flight for this
                # project/phase, do not auto-reassign/restart the stuck work;
                # the top agent owns it. This prevents a repeated recovery loop.
                if _top_recovery_in_flight(db, project.id, task.phase):
                    continue
                tag = task.blocked_reason or ""
                if (task.task_key or "").upper().startswith(REVIEW_PREFIX):
                    # A failed review task is also failed work: assign another
                    # existing agent to redo the review. The new review joins
                    # the same family (FREV-<original>-<n>), so the original
                    # task keeps waiting until a review completes.
                    orig_key = _review_origin(task.task_key)
                    if not orig_key:
                        continue
                    family = _failure_reviews(db, project.id, orig_key)
                    if any(_review_pending(r) for r in family):
                        continue
                    orig = (db.query(Task)
                            .filter_by(project_id=project.id,
                                       task_key=orig_key).first())
                    if orig is None:
                        continue
                    if len(family) >= MAX_AUTO_REASSIGN:
                        _report_recovery_failure(db, orig, project)
                        continue
                    review = _raise_failure_review(
                        db, project, orig, len(family) + 1,
                        exclude_agent_id=task.assigned_agent_id,
                        cause=f"{task.task_key}: {tag[:400]}",
                    )
                    if review is None:
                        continue
                    changed = True
                    reviewer = db.query(Agent).filter_by(id=review.assigned_agent_id).first()
                    emit(
                        db, "task.created",
                        f"{review.task_key}: {reviewer.name if reviewer else 'existing agent'}"
                        f" assigned to review why {orig.task_key} failed"
                        f" and why review {task.task_key} failed",
                        project_id=project.id, task_id=review.id,
                        agent_id=review.assigned_agent_id, commit=False,
                    )
                    continue
                reviews = _failure_reviews(db, project.id, task.task_key)
                if any(_review_pending(r) for r in reviews):
                    # A review is in progress: do not retry the failed task
                    # blindly and do not create a duplicate review. It resumes
                    # only after a review completes.
                    task.next_attempt_at = None
                    continue
                if REVIEW_TAG in tag and any(r.status == "completed" for r in reviews):
                    # The review raised for this failure completed: resume the
                    # original task once. The tag is cleared below, so a later
                    # failure raises a fresh review instead of looping here.
                    alt = _alternate_agent(db, task)
                    if alt is not None:
                        task.assigned_agent_id = alt.id
                    task.attempt_count = 0
                    task.status = "backlog"
                    task.model_override = None
                    task.next_attempt_at = None
                    task.ready_at = now_ms()
                    review_key = reviews[-1].task_key if reviews else "review"
                    task.blocked_reason = re.sub(
                        rf"\s*{re.escape(REVIEW_TAG)}", "", tag).strip()
                    changed = True
                    emit(
                        db, "task.reassigned",
                        f"{task.task_key}: resuming after failure review "
                        f"({review_key})",
                        project_id=task.project_id, task_id=task.id, commit=False,
                    )
                    continue
                if len(reviews) >= MAX_AUTO_REASSIGN:
                    # Recovery cycles exhausted: keep the durable counter and
                    # record a CTO decision instead of looping forever.
                    cleaned = re.sub(r"\[auto-reassign:\d+\]", "", tag).strip()
                    task.blocked_reason = (
                        f"{cleaned} [auto-reassign:{MAX_AUTO_REASSIGN}]"
                    ).strip()
                    changed = True
                    _report_recovery_failure(db, task, project)
                    continue
                # Never retry blindly: an existing agent reviews the failure,
                # fixes the cause, and this task resumes after that review.
                n = len(reviews) + 1
                review = _raise_failure_review(
                    db, project, task, n,
                    exclude_agent_id=task.assigned_agent_id if reviews else None,
                    cause=f"{task.task_key}: {tag[:400]}" if reviews else None,
                )
                if review is None:
                    continue
                cleaned = re.sub(r"\[auto-reassign:\d+\]", "", tag).strip()
                task.blocked_reason = (
                    f"{cleaned} [auto-reassign:{n}] {REVIEW_TAG}"
                ).strip()
                changed = True
                reviewer = db.query(Agent).filter_by(id=review.assigned_agent_id).first()
                emit(
                    db, "task.created",
                    f"{review.task_key}: {reviewer.name if reviewer else 'existing agent'}"
                    f" assigned to review why {task.task_key} failed",
                    project_id=project.id, task_id=review.id,
                    agent_id=review.assigned_agent_id, commit=False,
                )

            # A task must not retry while its failure review is in progress.
            # Skip dispatching it this cycle so other tasks can proceed; it will
            # be retried after the review completes naturally.
            for task in db.query(Task).filter(Task.status.in_(("backlog", "assigned"))).all():
                project = projects.get(task.project_id)
                if project is None or project.paused_at:
                    continue
                if _has_pending_review(db, project.id, task.task_key):
                    # Do not change status - just skip this task this cycle.
                    continue

            for task in db.query(Task).filter(Task.status == "blocked").all():
                project = projects.get(task.project_id)
                if project is None or project.paused_at:
                    continue
                if project.status in ("completed", "cancelled"):
                    continue
                open_questions = (
                    db.query(AgentQuestion)
                    .filter_by(task_id=task.id, status="open")
                    .all()
                )
                reviews = _failure_reviews(db, project.id, task.task_key)
                completed_review_fixed_files = (
                    any(r.status == "completed" for r in reviews)
                    and _missing_deliverables_resolved(project, task.blocked_reason or "")
                )
                if completed_review_fixed_files:
                    for question in open_questions:
                        if _is_nonblocking_question(question):
                            question.status = "answered"
                            question.answer = "Resolved by completed failure review; no blocking clarification remains."
                            question.answered_by = "orchestrator-recovery"
                            question.answered_at = now_ms()
                    open_questions = [
                        question for question in open_questions
                        if question.status == "open"
                    ]
                if open_questions:
                    continue
                if _top_recovery_in_flight(db, project.id, task.phase):
                    continue
                tag = task.blocked_reason or ""
                if "budget stop:" in tag:
                    continue
                if completed_review_fixed_files:
                    task.status = "backlog"
                    task.blocked_reason = None
                    task.attempt_count = 0
                    task.next_attempt_at = None
                    task.ready_at = now_ms()
                    changed = True
                    emit(
                        db, "task.restarted",
                        f"{task.task_key}: completed failure review fixed missing deliverables",
                        project_id=task.project_id, task_id=task.id, commit=False,
                    )
                    continue
                match = re.search(r"\[auto-restart:(\d+)\]", tag)
                count = int(match.group(1)) if match else 0
                if count >= MAX_AUTO_RESTART:
                    _report_recovery_failure(db, task, project)
                    continue
                task.status = "backlog"
                task.next_attempt_at = None
                task.ready_at = now_ms()
                cleaned = re.sub(r"\[auto-restart:\d+\]", "", tag).strip()
                task.blocked_reason = (f"{cleaned} [auto-restart:{count + 1}]").strip()
                changed = True
                emit(
                    db, "task.restarted",
                    f"{task.task_key}: blocked task auto-restarted",
                    project_id=task.project_id, task_id=task.id, commit=False,
                )
            if changed:
                db.commit()
    except Exception as e:  # noqa: BLE001
        log.warning("_recover_tasks failed: %s", e)


def _recover_stalled_projects() -> None:
    """Hand a stalled project to the top AI agent instead of leaving it idle.

    A project is stalled when its current stage still has unfinished work but
    nothing is running, nothing is dispatchable, no question is open, and the
    dispatcher has spare capacity (otherwise the backlog is simply waiting its
    turn). After a sustained stall the top agent gets a management task to
    diagnose and fix the blocker, and the stage's stuck work gets one fresh
    bounded retry budget. Stall first-seen time is persisted on the project so
    detection survives an orchestrator restart.
    """
    try:
        with db_session() as db:
            projects = (db.query(Project)
                        .filter(Project.status.in_(list(LIVE_STATUSES)))
                        .filter(Project.paused_at.is_(None)).all())
            now_ms_val = now_ms()
            trigger_ms = STALL_TRIGGER_S * 1000
            # Per-project capacity gate: a backlog is only a stall when the
            # project itself could make progress if capacity were available.
            # Global saturation alone does not stall a project whose own
            # agents still have free slots, and a fully saturated system is
            # just waiting its turn (not a stall).
            settings = get_settings()
            global_capacity = settings.max_concurrent_executions - sum(_agent_runs.values())
            for project in projects:
                stage = STAGE_BY_KEY.get(project.status)
                tasks = stage_tasks(db, project.id, stage.key) if stage else []
                # A project is a stall candidate only when its current stage has
                # unfinished work that is neither running nor dispatchable, with
                # no open question blocking it.
                is_candidate = (
                    stage is not None
                    and bool(tasks)
                    and not any(t.status in ("in_progress", "assigned") for t in tasks)
                    and db.query(AgentQuestion).filter_by(
                        project_id=project.id, status="open").count() == 0
                    and not ready_tasks(db, project.id)
                    and not all(t.status == "completed" for t in tasks)
                )
                # Per-project capacity: a saturated project is waiting, not stalled.
                if is_candidate:
                    has_slot = global_capacity > 0 or any(
                        (a := db.query(Agent).filter_by(id=t.assigned_agent_id).first())
                        is not None and _agent_slots(a) > 0
                        for t in tasks if t.assigned_agent_id
                    )
                    if not has_slot:
                        is_candidate = False
                if not is_candidate:
                    project.stall_first_seen_at = None
                    continue
                if project.stall_first_seen_at is None:
                    project.stall_first_seen_at = now_ms_val
                    continue
                if (now_ms_val - project.stall_first_seen_at) < trigger_ms:
                    continue
                _raise_top_recovery(db, project, stage, tasks)
                # Reset the clock whether or not recovery fired, so we do not
                # re-trigger on every tick while a recovery task is running.
                project.stall_first_seen_at = now_ms_val
            db.commit()
    except Exception as e:  # noqa: BLE001
        log.warning("_recover_stalled_projects failed: %s", e)


def _raise_top_recovery(db: Session, project: Project, stage, tasks) -> None:
    prefix = f"TOP-REC-{stage.key.upper()}"
    existing = sorted((t for t in tasks if t.task_key.startswith(prefix)),
                      key=lambda t: t.task_key)
    # A recovery task already running on this stage: wait for it.
    if any(t.status != "completed" for t in existing):
        return
    if len(existing) >= MAX_TOP_RECOVERIES:
        stuck = next((t for t in tasks if t.status != "completed"), None)
        if stuck is not None:
            _report_recovery_failure(db, stuck, project)
        return
    top_agent_id = agent_id_for(db, TOP_AGENT_KEY)
    if top_agent_id is None:
        log.warning("top agent %s not found; cannot recover stalled project %s",
                    TOP_AGENT_KEY, project.id)
        return
    n = len(existing) + 1
    task = Task(
        id=new_id("tsk"), project_id=project.id,
        task_key=f"{prefix}-{n}",
        title=f"Resolve stalled {stage.label} stage and drive delivery forward",
        description=(
            f"Project '{project.name}' is stalled in the {stage.label} stage "
            f"(phase '{stage.key}') with no running or dispatchable work. As the "
            f"top AI agent you own the recovery.\n"
            "1. Read the current stage tasks, their reports and the workspace "
            "deliverables.\n"
            "2. Diagnose the real blocker (missing artifact, wrong path, failed "
            "verification, conflicting reports).\n"
            "3. Fix it end to end: create/repair the missing deliverables "
            "yourself - write only inside the folders granted to this task.\n"
            "4. Make the stage's remaining deliverables complete and verified "
            "with real commands/output.\n"
            "5. Only if the blocker is a genuine business decision, report "
            "NEEDS_CLARIFICATION with precise questions.\n"
            "Do not leave the project stalled and do not invent evidence."
        ),
        type="management", assigned_agent_id=top_agent_id, priority="critical",
        phase=stage.key, status="backlog",
        write_grants=list(STAGE_REPAIR_SCOPES.get(stage.key, [])),
        definition_of_done=(
            f"Stage '{stage.key}' unblocked and its deliverables complete and "
            "verified; the project advances."
        ),
    )
    db.add(task)
    # Give the stage's BLOCKED work (waiting on a question/dependency) a fresh
    # retry budget so it can run again once the top agent has repaired the
    # deliverables. FAILED tasks are deliberately NOT reset here: they keep
    # their status and bounded auto-reassign counter, and the top agent's
    # management task addresses them. Resetting failed tasks into backlog on
    # every recovery would create a repeated recovery loop.
    for t in tasks:
        if t.status != "blocked":
            continue
        t.status = "backlog"
        t.attempt_count = 0
        t.model_override = None
        t.next_attempt_at = None
        t.ready_at = now_ms()
        cleaned = re.sub(r"\[(auto-reassign|auto-restart):\d+\]",
                        "", t.blocked_reason or "").strip()
        t.blocked_reason = (f"{cleaned} [top-agent-recovery]").strip()
    db.commit()
    emit(db, "task.created",
         f"{task.task_key}: top-agent recovery for stalled {stage.key}",
         project_id=project.id, task_id=task.id, agent_id=top_agent_id,
         commit=True)
    notify_major(
        db,
        event_key=f"recovery.top:{project.id}:{stage.key}:{n}",
        category="recovery",
        title=f"Top agent recovering stalled stage: {stage.label}"[:200],
        body=(f"Project '{project.name}' stalled in {stage.label}; "
              f"{TOP_AGENT_KEY} has been assigned to resolve it."),
        project_id=project.id, task_id=task.id,
        href=f"/projects/{project.id}", commit=True,
    )

def _top_recovery_in_flight(db: Session, project_id: str, phase: Optional[str]) -> bool:
    """True if a non-completed top-agent recovery task exists for this project/phase."""
    prefix = f"TOP-REC-{(phase or '').upper()}"
    return db.query(Task.id).filter(
        Task.project_id == project_id,
        Task.task_key.like(f"{prefix}%"),
        Task.status.in_(("backlog", "assigned", "in_progress", "under_review", "testing")),
    ).first() is not None


def _cleanup_stale_agents() -> None:
    """Runtime safety net: reset agents marked working with no running execution."""
    with db_session() as db:
        running_agent_ids = {
            r[0] for r in db.query(TaskExecution.agent_id)
            .filter(TaskExecution.status == "running", TaskExecution.agent_id.isnot(None)).all()
        }
        running_agent_ids |= set(_busy_agents)
        stuck = db.query(Agent).filter(Agent.status == "working").all()
        changed = False
        for a in stuck:
            if a.id not in running_agent_ids:
                a.status = "idle"
                a.current_task_id = None
                a.last_action = (a.last_action or "") + " [auto-recovered: no running execution]"
                changed = True
        if changed:
            db.commit()


# ---------------------------------------------------------------------------
# stage driver
# ---------------------------------------------------------------------------

def _stage_driver() -> None:
    with db_session() as db:
        live = list(LIVE_STATUSES) + list(LEGACY_STATUS_MAP)
        projects = db.query(Project).filter(Project.status.in_(live)).all()
        for project in projects:
            if project.paused_at:
                continue
            try:
                _detect_phase_completion(db, project)
            except Exception as e:  # noqa: BLE001
                log.exception("stage driver error for %s: %s", project.id, e)
        db.commit()


def _normalise_project_status(db: Session, project: Project) -> str:
    """Retire legacy awaiting-approval statuses in place (no gate remains)."""
    status = project.status or ""
    mapped = LEGACY_STATUS_MAP.get(status)
    if mapped and project.status != mapped:
        project.status = mapped
        project.phase_started_at = now_ms()
        db.commit()
        emit(
            db, "project.status.normalised",
            f"Project status {status} -> {mapped} (human approval gate removed)",
            project_id=project.id, commit=True,
        )
        return mapped
    return status


def _detect_phase_completion(db: Session, project: Project) -> None:
    """Detect phase completion only. Never start or create the next phase.

    Tasks are created exactly once, by the user-initiated manual phase start
    (``start_phase`` in ``projects/router.py``). If this driver sees a live
    status with no tasks, it leaves the project untouched so project
    creation, repository connection and documentation discovery can never
    start development. When every task of the active phase is complete, the
    driver records ``stage.complete`` once and stops; the user must press
    "complete" and then explicitly start the next phase.
    """
    status = _normalise_project_status(db, project)
    stage = STAGE_BY_KEY.get(status)
    if not stage:
        return

    tasks = stage_tasks(db, project.id, stage.key)
    if not tasks:
        # No manually started phase => no executable work. Do not create tasks.
        return

    if not _stage_complete(db, project, stage):
        return

    # Acceptance criteria passed: record completion exactly once and wait
    # for the user's explicit phase completion / next-phase start.
    emit(db, "stage.complete",
         f"Stage {stage.key} complete for project {project.id}",
         project_id=project.id,
         payload={"stage": stage.key, "tasks": len(tasks),
                  "next_action": "awaiting_user_phase_completion"},
         commit=False)


def _stage_complete(db: Session, project: Project, stage) -> bool:
    tasks = stage_tasks(db, project.id, stage.key)
    if not tasks:
        return False
    if any(t.status != "completed" for t in tasks):
        return False
    if db.query(AgentQuestion).filter_by(project_id=project.id, status="open").count():
        return False
    # Deliverable gate: every completed task needs a verified deliverable.
    for t in tasks:
        dlv = db.query(TaskDeliverable).filter_by(task_id=t.id).first()
        if dlv is None or any("MISSING:" in (f or "") for f in (dlv.files_changed or [])):
            return False
    return True


def _completion_blockers(db: Session, project: Project) -> list[str]:
    """Final completion gate: every phase, test, review and doc must be done."""
    blockers: list[str] = []
    for stage in STAGES:
        tasks = stage_tasks(db, project.id, stage.key)
        if not tasks:
            blockers.append(f"stage '{stage.key}' has no tasks")
            continue
        for task in tasks:
            if task.status != "completed":
                blockers.append(f"{task.task_key} is {task.status}")
    if db.query(AgentQuestion).filter_by(project_id=project.id, status="open").count():
        blockers.append("open questions remain")
    if _critical_findings(project) and not _security_risk_accepted(db, project):
        blockers.append("critical security findings unresolved")
    # Organisation-wide standard: no project completes without a documented
    # requirements specification.
    from pathlib import Path
    ws = Path(project.workspace_path) if project.workspace_path else None
    if ws is not None and (ws / "requirements").is_dir():
        req_files = [p for p in (ws / "requirements").rglob("*.md")
                     if p.is_file()]
        if not req_files:
            blockers.append("requirements specification missing (requirements/*.md)")
    # Requirement coverage gate (configurable threshold + documented waiver).
    # Threshold is controlled by env REQUIREMENT_COVERAGE_THRESHOLD (0-1,
    # default 0.8). A waiver is recorded as an accepted Decision with
    # kind='requirement_coverage_waiver' for the project.
    reqs = db.query(Requirement).filter_by(project_id=project.id).all()
    if reqs and not _requirement_coverage_waived(db, project):
        completed_tasks = [t for st in STAGES for t in stage_tasks(db, project.id, st.key)
                           if t.status == "completed"]
        if completed_tasks:
            import os as _os
            try:
                threshold = float(_os.environ.get("REQUIREMENT_COVERAGE_THRESHOLD", "0.8"))
            except (TypeError, ValueError):
                threshold = 0.8
            threshold = max(0.0, min(1.0, threshold))
            covered_req_ids = {c.requirement_id for c in db.query(RequirementCoverage).filter_by(
                project_id=project.id).filter(RequirementCoverage.status.in_(("covered", "verified"))).all()}
            needed = int(len(reqs) * threshold + 0.9999) if threshold > 0 else 0
            if len(covered_req_ids) < needed:
                uncovered = [r.req_key for r in reqs if r.id not in covered_req_ids]
                blockers.append(
                    "requirement coverage below threshold "
                    f"({len(covered_req_ids)}/{len(reqs)}, need {needed}): "
                    f"{', '.join(uncovered)}"
                )
    # Every phase needs valid machine-readable completion evidence.
    from ..evidence import has_valid_evidence

    for index, stage in enumerate(STAGES, start=1):
        if not has_valid_evidence(db, project.id, index):
            blockers.append(f"phase {index} ('{stage.key}') has no valid completion evidence")
    # Organisation-wide standard: no project completes without a verified
    # Docker Compose deployment package and a project access guide.
    from ..deployment.service import deployment_blockers

    blockers.extend(f"deployment: {item}" for item in deployment_blockers(project, db))
    return blockers


def _security_risk_accepted(db: Session, project: Project) -> bool:
    return (
        db.query(Decision)
        .filter_by(project_id=project.id, kind="security", status="accepted")
        .first()
        is not None
    )


def _requirement_coverage_waived(db: Session, project: Project) -> bool:
    """A documented waiver exempts the coverage gate.

    Recorded as an accepted Decision (kind='requirement_coverage_waiver')
    for the project, or a waiver file at requirements/coverage-waiver.md.
    """
    if db.query(Decision).filter_by(
            project_id=project.id, kind="requirement_coverage_waiver", status="accepted").first() is not None:
        return True
    from pathlib import Path
    ws = Path(project.workspace_path) if project.workspace_path else None
    if ws is not None and (ws / "requirements" / "coverage-waiver.md").is_file():
        return True
    return False


def _record_security_risk_decision(db: Session, project: Project) -> None:
    if _security_risk_accepted(db, project):
        return
    try:
        proposal = create_proposal(
            db,
            title=f"Residual security risk acceptance: {project.name}",
            body=(
                "Automated remediation reached its retry limit. The CTO records a "
                "residual-risk decision so delivery can proceed under policy."
            ),
            kind="security",
            project_id=project.id,
            actor_type="agent",
            actor_id="cto",
        )
        resolve_decision(
            db,
            proposal.id,
            decided_by="cto",
            actor_type="agent",
            selected_decision=(
                "Accept residual security risk with documented compensating controls and "
                "a scheduled follow-up hardening task."
            ),
            rationale=(
                "Bounded autonomous remediation completed without clearing all critical "
                "findings. The CTO records the residual risk and requires compensating "
                "controls rather than blocking delivery indefinitely."
            ),
            alternatives=["Block the project indefinitely", "Silently ignore findings"],
            risk_assessment={"level": "high", "residual": True},
            instructions=(
                "Document compensating controls in security/security-report.md and add a "
                "follow-up hardening task."
            ),
            authority_level="ai_executive",
        )
        notify_major(
            db,
            event_key=f"security.residual:{project.id}",
            category="security",
            title=f"Residual security risk accepted: {project.name}"[:200],
            body="Automated remediation exhausted; the CTO recorded a residual-risk decision.",
            project_id=project.id,
            href="/decisions",
            commit=True,
        )
    except Exception as e:  # noqa: BLE001
        log.warning("could not record residual security decision for %s: %s", project.id, e)


def _critical_findings(project: Project) -> bool:
    ws = project.workspace_path
    if not ws:
        return False
    from pathlib import Path

    for name in ("security/security-report.md", "security/code-review.md"):
        path = Path(ws) / name
        if not path.exists():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for line in text.splitlines():
            low = line.lower()
            if "critical" not in low:
                continue
            if any(neg in low for neg in ("no critical", "0 critical", "none", "not critical")):
                continue
            return True
    return False


def _complete_project(db: Session, project: Project) -> bool:
    """The only code path that may mark a project as completed.

    The completion gate runs here, inside the writer, so no caller can skip it.
    Returns True when the project is completed.
    """
    if project.status == "completed":
        return True
    blockers = _completion_blockers(db, project)
    if blockers:
        log.info("project %s not complete yet: %s", project.id, "; ".join(blockers[:5]))
        return False
    project.status = "completed"
    project.progress_pct = 100
    project.phase_started_at = now_ms()
    emit(db, "project.completed", f"Project {project.name} completed", project_id=project.id,
         commit=False)
    audit(db, "project.completed", entity_type="project", entity_id=project.id, commit=False)
    notify_major(
        db,
        event_key=f"project.completed:{project.id}",
        category="project",
        title=f"Project completed: {project.name}"[:200],
        body="All phases, tests, security and release checks passed.",
        project_id=project.id,
        href=f"/projects/{project.id}",
        commit=False,
    )
    db.commit()
    return True


# NOTE: there is deliberately no stage-advance helper. The next major phase
# is created only when the user calls POST /api/projects/{id}/phases/{n}/start.
    emit(db, "stage.advanced", f"Stage {from_key} -> {next_key} ({len(created)} tasks)",
         project_id=project.id, payload={"from": from_key, "to": next_key}, commit=False)
    from_label = STAGE_BY_KEY[from_key].label if from_key in STAGE_BY_KEY else from_key
    next_label = STAGE_BY_KEY[next_key].label
    notify_major(
        db,
        event_key=f"project.phase:{project.id}:{from_key}",
        category="project",
        title=f"Phase complete: {from_label}"[:200],
        body=f"Project {project.name} advanced to {next_label}.",
        project_id=project.id,
        href=f"/projects/{project.id}",
        commit=False,
    )
    db.commit()


def _set_status(db: Session, project: Project, status: str) -> None:
    if project.status != status:
        project.status = status
        project.phase_started_at = now_ms()
    db.commit()


# ---------------------------------------------------------------------------
# dispatcher
# ---------------------------------------------------------------------------

def _sync_agent_runs(db: Session) -> None:
    """Make the in-memory counters at least as large as the durable truth.

    After a restart the dicts are empty while rows still say active. Reading the
    counts from the database stops a fresh process from over-dispatching.
    """
    try:
        durable = active_agent_counts(db)
    except Exception as exc:  # noqa: BLE001 - never stop dispatch for a read error
        log.warning("cannot read active execution counts: %s", exc)
        return
    for agent_id, count in durable.items():
        if _agent_runs.get(agent_id, 0) < count:
            _agent_runs[agent_id] = count
            _busy_agents.add(agent_id)
    for agent_id in list(_agent_runs):
        if _agent_runs[agent_id] <= 0:
            _agent_runs.pop(agent_id, None)
            _busy_agents.discard(agent_id)


def _dispatch() -> None:
    global _rr_cursor
    if _oc is None or _emergency_active:
        return
    if _lease_required and not _lease_held:
        return
    settings = get_settings()
    with db_session() as db:
        from ..governance.state import is_emergency_stopped

        if is_emergency_stopped(db):
            return
        _sync_agent_runs(db)
        # Global safety ceiling, counted in running executions (not agents).
        capacity = settings.max_concurrent_executions - sum(_agent_runs.values())
        if capacity <= 0:
            return

        projects = (db.query(Project)
                    .filter(Project.status.in_(list(LIVE_STATUSES)))
                    .filter(Project.paused_at.is_(None)).all())
        # Completed projects stay completed. Their post-deployment tickets run
        # an incremental workflow, so they are eligible for dispatch while they
        # have at least one active ticket.
        active_ticket_projects = active_ticket_project_ids(db)
        if active_ticket_projects:
            completed = (db.query(Project)
                         .filter(Project.status == "completed")
                         .filter(Project.id.in_(active_ticket_projects))
                         .filter(Project.paused_at.is_(None)).all())
            known = {p.id for p in projects}
            projects.extend(p for p in completed if p.id not in known)
        if not projects:
            return

        agents = db.query(Agent).filter(Agent.status != "retired").all()
        by_id = {a.id: a for a in agents}
        by_key = {a.agent_key: a for a in agents if a.agent_key}

        # One queue per project, highest priority first. Round-robin below
        # gives every active project a fair share of the free capacity.
        queues: list[list] = []
        for project in projects:
            ids = [
                t.id for t in sorted(ready_tasks(db, project.id), key=_task_sort_key)
                if t.id not in _scheduled_tasks
            ]
            if ids:
                queues.append([project.id, ids])
        if not queues:
            return

        start = _rr_cursor % len(queues)
        ordered = queues[start:] + queues[:start]
        _rr_cursor = (start + 1) % max(1, len(queues))

        scheduled = 0
        while scheduled < capacity:
            progressed = False
            for queue in ordered:
                if scheduled >= capacity:
                    break
                project_id, task_ids = queue
                for task_id in list(task_ids):
                    task = db.query(Task).filter_by(id=task_id).first()
                    if task is None or task.status not in ("backlog", "assigned"):
                        task_ids.remove(task_id)
                        continue
                    if _scope_conflict(db, project_id, task, by_id):
                        continue
                    agent, stolen = _select_agent(task, by_id, by_key)
                    if agent is None:
                        continue
                    from ..governance.budgets import evaluate_budgets

                    try:
                        budget = evaluate_budgets(
                            db, project_id=project_id, phase=task.phase,
                            agent_key=agent.agent_key, task_id=task.id,
                        )
                    except Exception as exc:  # noqa: BLE001 - never stop dispatch for a bad setting
                        log.warning("budget check failed: %s", exc)
                        budget = {"status": "ok", "warnings": [], "breaches": []}
                    if budget["status"] != "ok":
                        log.warning(
                            "budget_%s task=%s project=%s agent=%s phase=%s",
                            budget["status"], task.id, project_id, agent.agent_key, task.phase,
                        )
                    if budget["status"] == "warning":
                        emit(db, "budget.warning", f"{task.task_key}: budget warning",
                             project_id=project_id, agent_id=agent.id, task_id=task.id,
                             payload={"warnings": budget["warnings"]}, commit=True)
                    if budget["status"] == "stop":
                        task.status = "blocked"
                        task.blocked_reason = "budget stop: " + ", ".join(
                            f"{b['scope']}.{b['limit']} {b['current']}/{b['maximum']}"
                            for b in budget["breaches"][:4]
                        )
                        db.commit()
                        emit(db, "budget.stop", f"{task.task_key}: stopped by budget",
                             project_id=project_id, agent_id=agent.id, task_id=task.id,
                             payload={"breaches": budget["breaches"]}, commit=True)
                        continue
                    task_ids.remove(task_id)
                    _scheduled_tasks.add(task_id)
                    _mark_started(agent.id)
                    scheduled += 1
                    progressed = True
                    if stolen:
                        emit(
                            db, "task.work_stolen",
                            f"{task.task_key}: {agent.name} took the task while its "
                            f"owner was at capacity",
                            project_id=project_id, agent_id=agent.id, task_id=task.id,
                            payload={"assigned_agent_id": task.assigned_agent_id},
                            commit=True,
                        )
                    _spawn(_run_one(task.id, project_id, agent.id))
                    break
            if not progressed:
                break


def _spawn(coro) -> None:
    global _tasks_spawned
    _tasks_spawned += 1
    t = asyncio.get_running_loop().create_task(coro, name=f"exec-{_tasks_spawned}")
    t.add_done_callback(lambda fut: _swallow(fut))


def _swallow(fut: asyncio.Task) -> None:
    if fut.cancelled():
        log.warning("execution task was cancelled")
        return
    exc = fut.exception()
    if exc:
        log.error("execution task error: %s", exc)


def _scope_for_agent(agent: Agent | None) -> list[str]:
    if agent is None:
        return []
    spec = agent_def(agent.agent_key)
    return list(spec.write_scope) if spec else []


def _scope_conflict(db: Session, project_id: str, task: Task,
                    by_id: dict[str, Agent]) -> bool:
    """True when another running agent may write the same folders.

    Two agents with overlapping write scopes never run at the same time in one
    project. The same agent may run its own tasks in parallel; per-file claims
    guard those.
    """
    owner = by_id.get(task.assigned_agent_id) if task.assigned_agent_id else None
    scope = _scope_for_agent(owner)
    if not scope:
        return False
    running = (db.query(Task)
               .filter(Task.project_id == project_id,
                       Task.status.in_(("in_progress", "assigned")))
               .all())
    running_ids = {t.id for t in running} | set(_scheduled_tasks)
    if not running_ids:
        return False
    for other_id in running_ids:
        if other_id == task.id:
            continue
        other = db.query(Task).filter_by(id=other_id).first()
        if other is None or other.project_id != project_id:
            continue
        other_agent = by_id.get(other.assigned_agent_id) if other.assigned_agent_id else None
        if other_agent is None or (owner is not None and other_agent.id == owner.id):
            continue
        if scopes_overlap(scope, _scope_for_agent(other_agent)):
            return True
    return False


def _agent_limit(agent: Agent) -> int:
    """Maximum concurrent executions for one agent (seeded per agent)."""
    try:
        return max(1, int(agent.max_parallel_tasks or 1))
    except (TypeError, ValueError):
        return 1


def _agent_slots(agent: Agent) -> int:
    return _agent_limit(agent) - _agent_runs.get(agent.id, 0)


def _mark_started(agent_id: str) -> None:
    _agent_runs[agent_id] = _agent_runs.get(agent_id, 0) + 1
    _busy_agents.add(agent_id)


def _mark_finished(agent_id: str) -> None:
    remaining = _agent_runs.get(agent_id, 0) - 1
    if remaining > 0:
        _agent_runs[agent_id] = remaining
    else:
        _agent_runs.pop(agent_id, None)
        _busy_agents.discard(agent_id)


def _select_agent(task: Task, by_id: dict[str, Agent],
                  by_key: dict[str, Agent]) -> tuple[Optional[Agent], bool]:
    """Pick an agent with free capacity for this task.

    The assigned owner wins while it has a slot; otherwise an eligible
    same-discipline agent takes the task (work stealing). Returns
    (None, False) when every eligible agent is saturated.
    """
    owner = by_id.get(task.assigned_agent_id) if task.assigned_agent_id else None
    if (owner is not None and is_active_agent_key(owner.agent_key)
            and owner.status != "retired" and _agent_slots(owner) > 0):
        return owner, False

    candidates: list[str] = []
    fallback = default_agent_for_type(task.type)
    if fallback:
        candidates.append(fallback)
    candidates.extend(TYPE_ELIGIBLE_AGENTS.get(task.type, ()))

    seen: set[str] = set()
    for key in candidates:
        if key in seen:
            continue
        seen.add(key)
        agent = by_key.get(key)
        if agent is None or not is_active_agent_key(agent.agent_key):
            continue
        if owner is not None and agent.id == owner.id:
            continue
        if _agent_slots(agent) > 0:
            return agent, owner is not None
    return None, False


def _task_sort_key(task: Task) -> tuple[int, int, str]:
    return (PRIORITY_RANK.get((task.priority or "medium").lower(), 2),
            task.created_at or 0, task.task_key)


# ---------------------------------------------------------------------------
# execution
# ---------------------------------------------------------------------------

async def _run_one(task_id: str, project_id: str, agent_id: str) -> None:
    try:
        await _execute(task_id, project_id, agent_id)
    except asyncio.CancelledError:
        if _stop.is_set():
            raise
        log.warning("execution cancelled for task %s (treating as failure)", task_id)
        _fail_db(task_id, agent_id, "execution cancelled unexpectedly")
    except Exception as e:  # noqa: BLE001
        log.exception("execute failed for task %s: %s", task_id, e)
        _fail_db(task_id, agent_id, f"orchestrator error: {e}")
    finally:
        if task_id not in _watchdog_released_tasks:
            _mark_finished(agent_id)
        else:
            _watchdog_released_tasks.discard(task_id)
        _scheduled_tasks.discard(task_id)


async def _execute(task_id: str, project_id: str, agent_id: str) -> None:
    oc = _oc
    if oc is None:
        return
    with db_session() as db:
        from ..governance.state import is_emergency_stopped

        if is_emergency_stopped(db):
            log.warning("not starting %s: emergency stop active", task_id)
            return
        task = db.query(Task).filter_by(id=task_id).first()
        project = db.query(Project).filter_by(id=project_id).first()
        agent = db.query(Agent).filter_by(id=agent_id).first()
        if not task or not project or not agent:
            return
        from ..observability import set_context

        set_context(project_id=project.id, task_id=task.id, agent_id=agent.id)
        directory = project.workspace_path
        if not directory:
            directory = "."
        agent_key = agent.agent_key
        from ..org.catalog import MODEL_BY_TASK_TYPE, MODEL_TIERS

        routed_tier = MODEL_BY_TASK_TYPE.get(task.type)
        routed_model = MODEL_TIERS.get(routed_tier) if routed_tier else None
        # An explicit non-tier model set by the user wins. Otherwise route by
        # task type, then fall back to the agent tier model.
        admin_model = agent.model_id if agent.model_id not in MODEL_TIERS.values() else None
        model_id = (task.model_override or admin_model or routed_model or agent.model_id
                    or DEFAULT_MODEL_TIERS["worker"])
        if model_id.startswith("opencode/"):
            provider, _, name = model_id.partition("/")
        else:
            provider, name = "opencode", model_id
        packet = build_task_packet(db, task, project, agent)
        grants = grants_for_task(task)
        snapshot = snapshot_workspace(directory)
        agent.status = "working"
        agent.current_task_id = task.id
        agent.current_project_id = project.id
        agent.last_action = f"started {task.task_key}: {task.title[:120]}"
        agent.last_activity_at = now_ms()
        db.commit()
        emit(db, "task.assigned", f"{agent.name} assigned {task.task_key}",
             project_id=project.id, agent_id=agent.id, task_id=task.id, commit=True)

    # Claim first, create the session second. The execution row is committed
    # before any session exists, so a crash cannot leave an untracked session
    # and a second worker cannot claim the same task.
    session_id: Optional[str] = None
    exe_id: Optional[str] = None
    with db_session() as db:
        task = db.query(Task).filter_by(id=task_id).first()
        project = db.query(Project).filter_by(id=project_id).first()
        if task is None:
            return
        # Queue wait ends at claim. Retry cooldowns and dependency release are
        # both recorded, so backoff is not counted as queue latency.
        eligible_at = max(task.ready_at or 0, task.next_attempt_at or 0) \
            or task.created_at or now_ms()
        claimed_at = now_ms()
        queue_wait_ms = max(0, claimed_at - eligible_at)
        try:
            exe = claim_execution(db, task, agent_id, None, instance_id=_instance_id)
        except RuntimeError as exc:
            log.info("dispatch lost the claim for %s: %s", task.task_key, exc)
            return
        exe.queue_wait_ms = queue_wait_ms
        exe.model_used = model_id
        # Capture Git/repository + branch context for this execution (additive).
        if project is not None:
            exe.repository_id = project.github_repo_name or project.github_repo_url
            exe.branch_name = project.github_working_branch or project.github_default_branch
            exe.workspace_path = project.workspace_path
        exe_id = exe.id
        from ..observability import set_context

        set_context(execution_id=exe_id)
        # The ownership epoch this process claimed. Capture it once and never
        # reload it, so a later takeover shows up as a mismatch.
        owner_epoch = exe.ownership_epoch or 0
        db.commit()

    # Step 3 of the write path: persist the pre-session checkpoint before any
    # session exists. A checkpoint failure never blocks a dispatch; the
    # execution row simply holds no usable checkpoint.
    try:
        from .checkpoints import save_checkpoint

        with db_session() as ckdb:
            exe_row = ckdb.query(TaskExecution).filter_by(id=exe_id).first()
            task_row = ckdb.query(Task).filter_by(id=task_id).first()
            project_row = ckdb.query(Project).filter_by(id=project_id).first()
            agent_row = ckdb.query(Agent).filter_by(id=agent_id).first()
            if exe_row is not None and task_row is not None and project_row is not None:
                save_checkpoint(
                    ckdb, execution=exe_row, task=task_row, project=project_row,
                    agent=agent_row, workspace=directory, snapshot=snapshot,
                    owner_instance_id=_instance_id, owner_epoch=owner_epoch,
                    kind="pre_session", grants=grants,
                )
    except Exception as exc:  # noqa: BLE001 - never block the dispatch
        log.warning("pre-session checkpoint skipped for %s: %s", task_id, exc)

    try:
        session = await oc.create_session(
            title=f"{project.slug}:{task.task_key}", directory=directory,
            agent=agent_key, model={"id": name, "providerID": provider},
        )
        session_id = session["id"]
        from ..observability import set_context

        set_context(session_id=session_id)
    except Exception as e:  # noqa: BLE001
        _fail_db(task_id, agent_id, f"could not create OpenCode session: {e}")
        return

    with db_session() as db:
        exe = db.query(TaskExecution).filter_by(id=exe_id).first()
        if exe is None:
            log.error("execution row %s vanished before the prompt", exe_id)
            return
        moved = transition(
            db, exe, "running",
            reason_code="session_created", actor="scheduler",
            detail={"session_id": session_id, "attempt": exe.attempt},
            project_id=project_id,
            commit=False,
        )
        if not moved:
            # Another actor owns this execution now: never prompt it again, and
            # never persist a session id for an attempt we do not own.
            db.rollback()
            log.warning("execution %s is no longer ours; stopping session %s",
                        exe_id, session_id)
            try:
                await oc.interrupt(session_id)
            except Exception:  # noqa: BLE001
                pass
            return
        # The running transition applied, so this session belongs to us.
        db.query(TaskExecution).filter(TaskExecution.id == exe_id).update(
            {"session_id": session_id}, synchronize_session=False,
        )
        db.commit()

    # register waiter BEFORE dispatching the prompt
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    _waiters[session_id] = fut
    _sessions[session_id] = {"task_id": task_id, "project_id": project_id,
                             "agent_id": agent_id, "exe_id": exe_id,
                             "workspace": directory, "grants": grants,
                             "started": time.time()}
    _file_snapshots[session_id] = snapshot

    with db_session() as db:
        agent = db.query(Agent).filter_by(id=agent_id).first()
        agent.session_id = session_id
        task = db.query(Task).filter_by(id=task_id).first()
        task.status = "in_progress"
        db.commit()
        emit(db, "execution.started",
             f"{agent.name} started {task.task_key} (session {session_id})",
             project_id=project_id, agent_id=agent_id, task_id=task_id,
             session_id=session_id, commit=True)

    try:
        await oc.prompt(session_id, packet)
        await asyncio.wait_for(asyncio.shield(fut), timeout=PROMPT_TIMEOUT_S)
        failure = None
    except asyncio.TimeoutError:
        try:
            await oc.interrupt(session_id)
        except Exception:  # noqa: BLE001
            pass
        failure = "execution timed out"
    except Exception as e:  # noqa: BLE001
        failure = f"session execution failed: {e}"
    finally:
        _waiters.pop(session_id, None)
        _sessions.pop(session_id, None)
        try:
            with db_session() as db:
                release_claims(db, session_id=session_id, reason="finished")
                db.commit()
        except Exception as exc:  # noqa: BLE001
            log.warning("claim release failed for session %s: %s", session_id, exc)

    post_snapshot = snapshot_workspace(directory)
    final_text = await _final_text(oc, session_id)
    report = parse_task_report(final_text)
    latency_ms = max(0, now_ms() - claimed_at)

    # Independent check: the workspace must match the write policy, not the
    # agent's report. Unauthorised changes are restored or quarantined.
    violations: list[dict] = []
    try:
        with db_session() as db:
            exe_row = db.query(TaskExecution).filter_by(id=exe_id).first()
            violations = verify_and_recover(
                db, execution=exe_row, project_id=project_id, task_id=task_id,
                agent_key=agent_key, grants=grants, workspace=directory,
                before=_file_snapshots.get(session_id), session_id=session_id,
                after=post_snapshot,
            )
            db.commit()
            for rec in violations:
                if rec.get("status") == "allowed":
                    continue
                emit(db, "permission.violation",
                     f"{agent_key} wrote outside its scope: {rec['path']} ({rec['status']})",
                     project_id=project_id, agent_id=agent_id, task_id=task_id,
                     session_id=session_id, payload=rec, commit=True)
    except Exception as exc:  # noqa: BLE001 - never lose the report over the guard
        log.warning("workspace guard failed for session %s: %s", session_id, exc)
    finally:
        _file_snapshots.pop(session_id, None)

    blocked_changes = [v for v in violations if v.get("status") != "allowed"]
    if blocked_changes:
        failure = ("permission violation: " + ", ".join(
            f"{v['path']} ({v['status']})" for v in blocked_changes[:5]))

    with db_session() as db:
        task = db.query(Task).filter_by(id=task_id).first()
        agent = db.query(Agent).filter_by(id=agent_id).first()
        exe = db.query(TaskExecution).filter_by(id=exe_id).first()
        expected_epoch = owner_epoch
        if exe is None or not _owns_execution(db, exe, expected_epoch):
            # Recovery or another process owns this attempt now. The outcome of
            # a stale worker must not overwrite the task or the execution.
            log.warning("execution %s is no longer owned by %s; outcome dropped",
                        exe_id, _instance_id)
            return
        exe.error = None
        exe.result_summary = (report.summary or final_text)[:2000]
        exe.session_id = session_id
        exe.latency_ms = latency_ms

        if failure is None and report.present and report.status == "DONE":
            _complete(db, task, agent, exe, report, session_id)
        elif failure is None and report.present and report.status == STATUS_NEEDS_CLARIFICATION:
            _needs_clarification(db, task, agent, exe, report, session_id)
        elif failure is None and report.present and report.status == STATUS_BLOCKED:
            _blocked(db, task, agent, exe, report, session_id)
        else:
            reason = failure or ("no structured === TASK REPORT === in final message"
                                 if not report.present else f"report status {report.status}")
            _fail(db, task, agent, exe, reason, session_id)

        # The execution may now be terminal; only ownership (not liveness) matters
        # for restoring the agent and recording progress.
        _row = db.query(TaskExecution).filter_by(id=exe_id).first()
        if (_row is None
                or (_row.instance_id is not None
                    and (_row.instance_id != _instance_id
                         or _row.ownership_epoch != expected_epoch))):
            db.rollback()
            return
        # restore agent state only when this was the agent's last running task
        if _agent_runs.get(agent_id, 0) <= 1:
            agent.status = "idle"
            agent.current_task_id = None
        agent.last_activity_at = now_ms()
        project = db.query(Project).filter_by(id=task.project_id).first()
        if project is not None:
            recompute_progress(db, project)
        db.commit()

    # Post-task checkpoint: the workspace as the finished attempt left it.
    try:
        from .checkpoints import save_checkpoint

        with db_session() as ckdb:
            exe_row = ckdb.query(TaskExecution).filter_by(id=exe_id).first()
            task_row = ckdb.query(Task).filter_by(id=task_id).first()
            project_row = ckdb.query(Project).filter_by(id=project_id).first()
            agent_row = ckdb.query(Agent).filter_by(id=agent_id).first()
            if exe_row is not None and task_row is not None and project_row is not None:
                save_checkpoint(
                    ckdb, execution=exe_row, task=task_row, project=project_row,
                    agent=agent_row, workspace=directory, snapshot=post_snapshot,
                    owner_instance_id=_instance_id, owner_epoch=owner_epoch,
                    kind="post_task", grants=grants, session_id=session_id,
                    last_operation={"kind": "task_report",
                                    "summary": (report.summary or "")[:400],
                                    "at": now_ms()},
                    guard={"violations": len(blocked_changes)},
                )
    except Exception as exc:  # noqa: BLE001
        log.warning("post-task checkpoint skipped for %s: %s", task_id, exc)


async def _final_text(oc: OpenCodeClient, session_id: str) -> str:
    for attempt in range(3):
        try:
            r = await oc._request("GET", f"/api/session/{session_id}/message")  # noqa: SLF001
            msgs = r.json().get("data", [])
            for m in msgs:  # newest first
                if m.get("type") != "assistant":
                    continue
                for item in m.get("content") or []:
                    if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
                        return item["text"]
                if isinstance(m.get("text"), str) and m["text"].strip():
                    return m["text"]
            # nothing yet -> brief wait, then retry
        except Exception as e:  # noqa: BLE001
            log.warning("fetch messages failed: %s", e)
        await asyncio.sleep(1.5)
    return ""


# ---------------------------------------------------------------------------
# outcomes
# ---------------------------------------------------------------------------

def _link_requirement_coverage(db: Session, task: Task, report, deliverable) -> None:
    """Mark tracked requirements a completed task claims to have covered."""
    for key in (getattr(report, "requirements_covered", None) or []):
        key = str(key).strip()
        if not key or key.lower() in ("none", "n/a", "-"):
            continue
        req = db.query(Requirement).filter_by(project_id=task.project_id, req_key=key).first()
        if req is None:
            continue
        cov = db.query(RequirementCoverage).filter_by(
            project_id=task.project_id, requirement_id=req.id).first()
        if cov is None:
            cov = RequirementCoverage(project_id=task.project_id, requirement_id=req.id)
            db.add(cov)
        cov.task_id = task.id
        cov.deliverable_id = deliverable.id
        cov.status = "covered"
        files = [f for f in (list(getattr(report, "files_changed", None) or []) or list(deliverable.files_changed or [])) if f]
        base = (report.verification or report.summary or "").strip()
        suffix = (" | files: " + ", ".join(files[:10])) if files else ""
        cov.evidence = (base[:500] + suffix)[:800]
        req.status = "covered"


def _complete(db: Session, task: Task, agent: Agent, exe: TaskExecution,
              report: TaskReport, session_id: str) -> None:
    expected_epoch = exe.ownership_epoch
    if not _owns_execution(db, exe, expected_epoch):
        log.warning("refusing stale completion for execution %s (task %s)",
                    exe.id, task.id)
        return
    project = db.query(Project).filter_by(id=task.project_id).first()
    _, missing = _verify_files(project, report.files_changed)
    verification_text = (report.verification or "").strip()

    # Verification gate: a DONE report claiming files must have them on disk
    # and report real verification output; otherwise block + retry.
    if missing or (report.files_changed and not verification_text):
        reasons = []
        if missing:
            reasons.append("missing deliverables: " + ", ".join(missing))
        if report.files_changed and not verification_text:
            reasons.append("no verification output reported")
        reason = "; ".join(reasons) or "deliverables not verified"
        if not _owns_execution(db, exe, expected_epoch):
            return
        moved = True
        if not is_terminal(exe.state):
            moved = transition(
                db, exe, "failed",
                reason_code="validation_failed", actor="system",
                detail={"reason": reason[:400]},
                task_status=None, project_id=task.project_id,
                commit=False,
                owner_instance_id=(None if exe.instance_id is None else _instance_id),
                owner_epoch=(None if exe.instance_id is None else expected_epoch),
            )
        if not moved:
            db.rollback()
            return
        task.status = "blocked"
        task.blocked_reason = reason[:500]
        task.next_attempt_at = None
        exe.error = reason[:500]
        exe.finished_at = now_ms()
        agent.last_action = f"blocked on {task.task_key}: {reason[:120]}"
        emit(db, "task.blocked",
             f"{agent.name} blocked on {task.task_key}: {reason[:200]}",
             project_id=task.project_id, agent_id=agent.id, task_id=task.id,
             session_id=session_id, commit=False)
        # Record open questions if any were emitted.
        if report.open_questions:
            _record_questions(db, task, agent, report.open_questions, session_id)
        return

    summary = (report.summary or "done").strip()
    complete_owner_instance = None if exe.instance_id is None else _instance_id
    complete_owner_epoch = None if exe.instance_id is None else expected_epoch
    if not complete_execution(db, exe, summary,
                             owner_instance_id=complete_owner_instance,
                             owner_epoch=complete_owner_epoch):
        log.warning("refusing stale completion for execution %s (task %s)",
                    exe.id, task.id)
        return
    agent.completed_task_count = (agent.completed_task_count or 0) + 1
    agent.last_action = f"completed {task.task_key}"
    agent.next_action = "awaiting next assignment"
    exe_facts = db.query(TaskExecution).filter_by(id=exe.id).first()
    log.info(
        "execution_completed",
        extra={
            "project_id": task.project_id,
            "task_id": task.id,
            "execution_id": exe.id,
            "session_id": session_id,
            "agent_id": agent.id,
            "model": exe_facts.model_used if exe_facts else None,
            "tokens_in": exe_facts.tokens_in if exe_facts else None,
            "tokens_out": exe_facts.tokens_out if exe_facts else None,
            "duration_ms": exe_facts.latency_ms if exe_facts else None,
            "cost_usd": exe_facts.cost_usd if exe_facts else None,
            "retry": exe_facts.attempt if exe_facts else None,
        },
    )

    d = TaskDeliverable(
        id=new_id("dlv"), task_id=task.id, project_id=task.project_id,
        kind=_deliverable_kind(task), title=f"{task.task_key}: {task.title}",
        path=(report.files_changed[0] if report.files_changed else None),
        summary=summary, files_changed=report.files_changed + ([f"MISSING: {m}" for m in missing] if missing else []),
        tests_executed=[report.verification] if report.verification else [],
        test_results=report.verification or None,
        known_limitations="; ".join(report.known_limitations),
    )
    db.add(d)
    _link_requirement_coverage(db, task, report, d)
    db.add(Communication(
        id=new_id("com"), project_id=task.project_id, from_agent_id=agent.id,
        to_agent_id=agent.reporting_manager_agent_id, task_id=task.id, channel="handoff",
        message=f"{task.task_key} completed: {summary[:400]}",
        attachments=report.files_changed,
    ))
    emit(db, "execution.succeeded", f"{agent.name} completed {task.task_key}",
         project_id=task.project_id, agent_id=agent.id, task_id=task.id,
         session_id=session_id, payload={"summary": summary[:500]}, commit=False)

    # honor OPEN QUESTIONS emitted even on DONE
    if report.open_questions:
        _record_questions(db, task, agent, report.open_questions, session_id)

    # Post-deployment tickets advance independently of the project workflow.
    try:
        on_task_completed(db, task)
    except Exception as exc:  # noqa: BLE001 — ticket bookkeeping must not fail the task
        log.warning("post-deployment ticket hook failed for %s: %s", task.task_key, exc)


def _needs_clarification(db: Session, task: Task, agent: Agent, exe: TaskExecution,
                         report: TaskReport, session_id: str) -> None:
    expected_epoch = exe.ownership_epoch
    if not _owns_execution(db, exe, expected_epoch):
        log.warning("refusing stale clarification for execution %s (task %s)",
                    exe.id, task.id)
        return
    moved = True
    if not is_terminal(exe.state):
        moved = transition(
            db, exe, "completed",
            reason_code="needs_clarification", actor="agent",
            task_status="blocked", project_id=task.project_id,
            commit=False,
            owner_instance_id=(None if exe.instance_id is None else _instance_id),
            owner_epoch=(None if exe.instance_id is None else expected_epoch),
        )
    if not moved:
        db.rollback()
        return
    task.status = "blocked"
    task.blocked_reason = "waiting on autonomous clarification"
    task.next_attempt_at = None
    exe.finished_at = now_ms()
    agent.last_action = f"asked a question on {task.task_key}"
    questions = report.open_questions or [report.summary or "Unspecified clarification needed"]
    _record_questions(db, task, agent, questions, session_id)
    emit(db, "execution.succeeded", f"{agent.name} needs clarification on {task.task_key}",
         project_id=task.project_id, agent_id=agent.id, task_id=task.id, session_id=session_id,
         commit=False)


def _blocked(db: Session, task: Task, agent: Agent, exe: TaskExecution,
             report: TaskReport, session_id: str) -> None:
    expected_epoch = exe.ownership_epoch
    if not _owns_execution(db, exe, expected_epoch):
        log.warning("refusing stale blocked for execution %s (task %s)",
                    exe.id, task.id)
        return
    reason = report.summary or (report.known_limitations[0] if report.known_limitations else "blocked")
    moved = True
    if not is_terminal(exe.state):
        # The agent executed fine; the task is blocked by content.
        moved = transition(
            db, exe, "completed",
            reason_code="reported_blocked", actor="agent",
            task_status="blocked", project_id=task.project_id,
            commit=False,
            owner_instance_id=(None if exe.instance_id is None else _instance_id),
            owner_epoch=(None if exe.instance_id is None else expected_epoch),
        )
    if not moved:
        db.rollback()
        return
    task.status = "blocked"
    task.blocked_reason = reason[:500]
    task.next_attempt_at = None
    exe.finished_at = now_ms()
    agent.last_action = f"blocked on {task.task_key}"
    emit(db, "task.blocked", f"{agent.name} blocked on {task.task_key}: {reason[:200]}",
         project_id=task.project_id, agent_id=agent.id, task_id=task.id, session_id=session_id,
         commit=False)


def _classify_error(reason: str) -> str:
    """Classify a failure so the retry policy can be provider-aware."""
    r = (reason or "").lower()
    if any(n in r for n in RATE_LIMIT_NEEDLES):
        return "rate_limit"
    if any(n in r for n in TRANSIENT_NEEDLES):
        return "transient"
    return "permanent"


def _jittered(seconds: float) -> float:
    """Broadcast a retry over time so parallel agents do not collide."""
    return seconds * random.uniform(0.8, 1.2)


def _tag_count(text: Optional[str], tag: str) -> int:
    match = re.search(rf"\[{re.escape(tag)}:(\d+)\]", text or "")
    return int(match.group(1)) if match else 0


def _set_tag(text: Optional[str], tag: str, value: int) -> str:
    cleaned = re.sub(rf"\[{re.escape(tag)}:\d+\]", "", text or "").strip()
    return f"{cleaned} [{tag}:{value}]"


def _fallback_model(current: Optional[str]) -> Optional[str]:
    """Next model in the configured fallback chain (stateless, cycles)."""
    chain = list(get_settings().model_fallbacks)
    if not chain:
        return None
    if current in chain:
        nxt = chain[(chain.index(current) + 1) % len(chain)]
    else:
        nxt = chain[0]
    return nxt if nxt != current else None


def _owns_execution(db: Session, exe: TaskExecution,
                    expected_epoch: Optional[int] = None) -> bool:
    """True while this process still owns a live attempt of ``exe``.

    Reads the row fresh, so an in-memory copy cannot vouch for itself. Both
    the instance identity and the ownership epoch must match: a takeover that
    keeps the same instance id but bumps the epoch is still a loss for the
    stale worker. A row with no instance id is legacy and has no live owner,
    so it is never treated as owned by a normal worker.
    """
    row = (db.query(TaskExecution.state, TaskExecution.instance_id,
                    TaskExecution.ownership_epoch)
           .filter(TaskExecution.id == exe.id).first())
    if row is None or is_terminal(row.state):
        return False
    if row.instance_id is None:
        # Legacy row from an older version: no owner recorded, so it remains
        # mutable (recovery adopts it separately). This does not weaken the
        # check for normal production rows, which always carry an instance id.
        return True
    if row.instance_id != _instance_id:
        return False
    if expected_epoch is None:
        expected_epoch = getattr(exe, "ownership_epoch", None)
    if expected_epoch is None:
        return True
    return row.ownership_epoch == expected_epoch


def _fail(db: Session, task: Task, agent: Agent, exe: TaskExecution, reason: str,
          session_id: str) -> None:
    expected_epoch = exe.ownership_epoch
    if not _owns_execution(db, exe, expected_epoch):
        # A stale worker must not fail a task another process now owns.
        log.warning("refusing stale failure for execution %s (task %s)",
                    exe.id, task.id)
        return
    kind = _classify_error(reason)
    # Legacy (null-instance) rows carry no owner; do not impose an instance
    # filter on their transition.
    fail_owner_instance = None if exe.instance_id is None else _instance_id
    fail_owner_epoch = None if exe.instance_id is None else expected_epoch
    applied = fail_execution(db, exe, reason, retry=False,
                            owner_instance_id=fail_owner_instance,
                            owner_epoch=fail_owner_epoch)
    if not applied:
        log.warning("refusing stale failure for execution %s (task %s)",
                    exe.id, task.id)
        return
    _row2 = db.query(TaskExecution).filter_by(id=exe.id).first()
    if (_row2 is None
            or (_row2.instance_id is not None
                and (_row2.instance_id != _instance_id
                     or _row2.ownership_epoch != expected_epoch))):
        log.warning("ownership lost during failure for execution %s (task %s)",
                    exe.id, task.id)
        db.rollback()
        return
    log.warning(
        "execution_failed",
        extra={
            "project_id": task.project_id,
            "task_id": task.id,
            "execution_id": exe.id,
            "session_id": session_id,
            "agent_id": agent.id,
            "model": exe.model_used,
            "tokens_in": exe.tokens_in,
            "tokens_out": exe.tokens_out,
            "duration_ms": exe.latency_ms,
            "cost_usd": exe.cost_usd,
            "retry": exe.attempt,
            "error_type": kind,
        },
    )
    agent.last_action = f"failed {task.task_key}: {reason[:150]}"
    task.status = "failed"
    task.next_attempt_at = None
    task.blocked_reason = reason[:500]

    # A failure enters recovery immediately. Rate limits still advance the
    # configured model fallback so the recovery review can retry a different
    # provider model.
    if kind == "rate_limit":
        fallback = _fallback_model(
            exe.model_used or task.model_override or agent.model_id
        )
        if fallback:
            task.model_override = fallback
    emit(
        db,
        "task.failed",
        f"{task.task_key} failed: {reason[:200]}",
        project_id=task.project_id,
        agent_id=agent.id,
        task_id=task.id,
        session_id=session_id,
        payload={"kind": kind, "model": task.model_override},
        commit=False,
    )


def _fail_db(task_id: str, agent_id: str, reason: str) -> None:
    try:
        with db_session() as db:
            task = db.query(Task).filter_by(id=task_id).first()
            agent = db.query(Agent).filter_by(id=agent_id).first()
            settings = get_settings()
            rows = (db.query(TaskExecution)
                    .filter(TaskExecution.task_id == task_id).all())
            mine = [row for row in rows
                    if row.instance_id == _instance_id]
            if rows and not mine:
                # Another process owns every attempt of this task now.
                log.warning("stale worker %s: task %s has a new owner",
                            _instance_id, task_id)
                return
            # Close any execution row this attempt left open, with a reason.
            for row in mine:
                if row.state is not None and is_terminal(row.state):
                    continue
                close_orphan(
                    db, row,
                    reason_code="execution_error",
                    actor="orchestrator",
                    detail={"error": reason[:400]},
                )
            if task:
                task.attempt_count = (task.attempt_count or 0) + 1
                kind = _classify_error(reason)
                if kind in ("rate_limit", "transient"):
                    tag = "auto-ratelimit" if kind == "rate_limit" else "auto-transient"
                    limit = (settings.max_rate_limit_retries if kind == "rate_limit" else 2)
                    attempts = _tag_count(task.blocked_reason, tag)
                    if attempts < limit:
                        base = (settings.rate_limit_delay_s if kind == "rate_limit"
                                else settings.retry_base_delay_s)
                        cap = (settings.rate_limit_max_delay_s if kind == "rate_limit"
                               else settings.retry_max_delay_s)
                        delay = _jittered(min(base * (2 ** attempts), cap))
                        task.status = "backlog"
                        task.ready_at = now_ms()
                        task.next_attempt_at = now_ms() + int(delay * 1000)
                        task.blocked_reason = _set_tag(task.blocked_reason, tag, attempts + 1)
                        if kind == "rate_limit":
                            fallback = _fallback_model(
                                task.model_override or (agent.model_id if agent else None)
                            )
                            if fallback:
                                task.model_override = fallback
                    else:
                        task.status = "failed"
                        task.next_attempt_at = None
                        task.blocked_reason = reason[:500]
                elif task.attempt_count >= (task.max_attempts or 3):
                    task.status = "failed"
                    task.next_attempt_at = None
                    task.blocked_reason = reason[:500]
                else:
                    delay = _jittered(settings.retry_base_delay_s)
                    task.status = "backlog"
                    task.ready_at = now_ms()
                    task.next_attempt_at = now_ms() + int(delay * 1000)
                emit(db, "task.retry", f"{task.task_key}: {reason[:200]}",
                     project_id=task.project_id, agent_id=agent_id, task_id=task_id, commit=False)
            if agent and _agent_runs.get(agent_id, 0) <= 1:
                agent.status = "idle"
                agent.current_task_id = None
                agent.last_action = f"error: {reason[:150]}"
            db.commit()
    except Exception as e:  # noqa: BLE001
        log.error("_fail_db error: %s", e)


def _record_questions(db: Session, task: Task, agent: Agent, questions: list[str],
                      session_id: str) -> None:
    """Record open questions for the central autonomous resolver.

    No Approval row is created: the human approval queue has been removed.
    The next scheduler tick resolves each question, records a decision with
    rationale and unblocks the task.
    """
    for q in questions:
        text = q.strip()
        if len(text) < 5:
            continue
        qid = new_id("qst")
        db.add(AgentQuestion(
            id=qid, project_id=task.project_id, agent_id=agent.id, task_id=task.id,
            question=text[:1000], context=task.task_key, status="open",
        ))
        emit(db, "question.asked", f"{agent.name} raised a question: {text[:200]}",
             project_id=task.project_id, agent_id=agent.id, task_id=task.id,
             session_id=session_id, payload={"question_id": qid}, commit=False)


def _verify_files(project: Optional[Project], files: list[str]) -> tuple[list[str], list[str]]:
    """Return (present, missing). Paths are workspace-relative; tolerant of absolute."""
    if not project or not project.workspace_path:
        return files, []
    from pathlib import Path
    ws = Path(project.workspace_path).resolve()
    present, missing = [], []
    for f in files:
        f = f.strip().strip("`'\"")
        if not f or f.lower() in ("none", "n/a", "-"):
            continue
        try:
            p = Path(f)
            if not p.is_absolute():
                p = (ws / f).resolve()
            else:
                p = p.resolve()
            if not str(p).startswith(str(ws)):
                missing.append(f)
            elif p.exists():
                present.append(f)
            else:
                missing.append(f)
        except (OSError, ValueError):
            missing.append(f)
    return present, missing


def _deliverable_kind(task: Task) -> str:
    return {
        "requirement": "prd", "architecture": "architecture", "testing": "test_report",
        "security": "security_report", "documentation": "readme", "release": "delivery",
        "devops": "deployment", "development": "other",
    }.get(task.type, "other")


# ---------------------------------------------------------------------------
# OpenCode event consumer
# ---------------------------------------------------------------------------

async def _event_consumer() -> None:
    backoff = 1.0
    while not _stop.is_set():
        oc = _oc
        if oc is None or (_lease_required and not _lease_held):
            # A standby process must never answer a permission request.
            await asyncio.sleep(5)
            continue
        try:
            async for evt in oc.event_stream():
                backoff = 1.0
                try:
                    _handle_oc_event(evt)
                except Exception as e:  # noqa: BLE001
                    log.warning("event handle error: %s", e)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("event stream dropped (%s); reconnecting in %.1fs", e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)


def _extract_usage(data: dict[str, Any]) -> tuple[Optional[int], Optional[int], Optional[float]]:
    """Best-effort token/cost extraction across OpenCode usage payload shapes.

    Handles these payload shapes (OpenCode v2.x):
    - data.usage.inputTokens / input_tokens / promptTokens / prompt_tokens etc.
    - data.tokens.input / tokens.output (with optional data.cost / usage.cost)
    - data.cost / totalCost / total_cost / costUsd / cost_usd
    """
    # Normalise to a single dict that may hold tokens and cost.
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else data

    def pick(source: dict[str, Any], *keys: str) -> Optional[float]:
        for key in keys:
            value = source.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                return value
            if isinstance(value, dict):
                for nested in ("total", "input", "output"):
                    inner = value.get(nested)
                    if isinstance(inner, (int, float)) and not isinstance(inner, bool):
                        return inner
        return None

    tokens_obj = usage.get("tokens") if isinstance(usage.get("tokens"), dict) else None

    if tokens_obj is not None:
        tokens_in = pick(tokens_obj, "input", "inputTokens", "input_tokens",
                         "promptTokens", "prompt_tokens", "tokensIn", "tokens_in")
        tokens_out = pick(tokens_obj, "output", "outputTokens", "output_tokens",
                          "completionTokens", "completion_tokens", "tokensOut", "tokens_out")
    else:
        tokens_in = pick(usage, "inputTokens", "input_tokens", "promptTokens",
                         "prompt_tokens", "tokensIn", "tokens_in")
        tokens_out = pick(usage, "outputTokens", "output_tokens", "completionTokens",
                          "completion_tokens", "tokensOut", "tokens_out")

    cost = pick(usage, "cost", "totalCost", "total_cost", "costUsd", "cost_usd")
    if cost is None and tokens_obj is not None:
        cost = pick(tokens_obj, "cost", "totalCost", "total_cost", "costUsd", "cost_usd")
    # Cost may sit at the top level of `data` even when tokens live under a
    # `usage` wrapper; fall back to the original payload for it.
    if cost is None:
        cost = pick(data, "cost", "totalCost", "total_cost", "costUsd", "cost_usd")

    return (
        int(tokens_in) if tokens_in is not None else None,
        int(tokens_out) if tokens_out is not None else None,
        float(cost) if cost is not None else None,
    )


def _handle_oc_event(evt: dict[str, Any]) -> None:
    etype = evt.get("type", "")
    data = evt.get("data") or {}
    session_id = data.get("sessionID") or evt.get("sessionID")
    ctx = _sessions.get(session_id) if session_id else None

    if etype == "permission.asked" and session_id:
        _handle_permission_event(data, session_id, ctx)

    # ``interrupted`` is the terminal event when a permission is rejected or a
    # tool fails. Without this branch the task would hang until the prompt
    # timeout, so it is treated as a failure.
    if etype in ("session.execution.succeeded", "session.execution.failed",
                 "session.execution.interrupted"):
        fut = _waiters.get(session_id or "")
        if fut and not fut.done():
            if etype == "session.execution.succeeded":
                fut.set_result(None)
            else:
                # Prefer the actual error from the event data; fall back to
                # contextual hints only when OpenCode did not include an explicit
                # error message. This preserves the real failure reason (e.g. shell
                # command failure) instead of always defaulting to the generic
                # "execution interrupted" message.
                err = data.get("error") or data.get("message")
                if not err:
                    reasons: list[str] = []
                    if etype.endswith("interrupted"):
                        reasons.append("execution interrupted")
                    if data.get("exitCode") is not None:
                        reasons.append(f"exitCode={data["exitCode"]}")
                    if data.get("status") == "crashed":
                        reasons.append("process crashed")
                    if ctx and ctx.get("agent_id"):
                        reasons.append(f"agent={ctx["agent_id"]}")
                    err = " | ".join(reasons) or "execution interrupted"
                fut.set_exception(RuntimeError(str(err)[:500]))

    if not ctx:
        return
    try:
        with db_session() as db:
            exe = db.query(TaskExecution).filter_by(id=ctx["exe_id"]).first()
            if exe and exe.status == "running":
                exe.heartbeat_at = now_ms()
                if etype == "session.usage.updated":
                    tokens_in, tokens_out, cost = _extract_usage(data)
                    if tokens_in is not None:
                        exe.tokens_in = tokens_in
                    if tokens_out is not None:
                        exe.tokens_out = tokens_out
                    if cost is not None:
                        exe.cost_usd = cost
                renew_claims(db, session_id)
                agent = db.query(Agent).filter_by(id=ctx["agent_id"]).first()
                if agent is not None and etype == "session.tool.called":
                    tool = data.get("tool") or data.get("name") or "tool"
                    _set_action_throttled(db, agent, f"executing tool: {tool}")
                db.commit()
    except Exception as e:  # noqa: BLE001
        log.debug("event db update failed: %s", e)


async def _reply_permission(session_id: str, request_id: str, reply: str) -> None:
    """Send one decision. A failed reply never leaves the session hanging.

    The reply is retried once. If it still fails, the session is interrupted so
    the task fails fast instead of waiting for the 30-minute prompt timeout.
    """
    oc = _oc
    if oc is None:
        return
    for attempt in (1, 2):
        try:
            await oc.permission_reply(session_id, request_id, reply)
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("permission reply failed for %s (attempt %s): %s",
                        session_id, attempt, exc)
            if attempt == 1:
                await asyncio.sleep(0.5)
    log.error("permission reply could not be delivered for %s; interrupting session",
              session_id)
    try:
        await oc.interrupt(session_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("interrupt after failed permission reply failed: %s", exc)


def _handle_permission_event(data: dict[str, Any], session_id: str,
                             ctx: dict[str, Any] | None) -> None:
    """Decide one permission request. Default deny. Never trust the agent."""
    action, resource, request_id = parse_permission_request(data)
    if not request_id:
        return
    if not ctx:
        _spawn(_reply_permission(session_id, request_id, "reject"))
        return
    try:
        with db_session() as db:
            agent = db.query(Agent).filter_by(id=ctx["agent_id"]).first()
            agent_key = agent.agent_key if agent is not None else ""
            workspace = ctx.get("workspace")
            grants = ctx.get("grants") or []
            decision = decide(agent_key, action, resource, grants, workspace)
            if decision.allowed and action.lower() in ("edit", "write", "patch", "multiedit", "create"):
                rel = normalise_resource(resource, workspace)
                if rel is None:
                    decision = PermissionDecision(
                        False, "path is outside the project workspace", "path-sandbox")
                else:
                    ok, why = claim_path(
                        db, project_id=ctx["project_id"], task_id=ctx["task_id"],
                        agent_id=ctx["agent_id"], session_id=session_id, path=rel)
                    if not ok:
                        decision = PermissionDecision(False, why, "file-claim")
            record_decision(db, session_id=session_id, task_id=ctx["task_id"],
                            agent_key=agent_key, action=action, resource=resource,
                            decision=decision)
            renew_claims(db, session_id)
            db.commit()
    except Exception as exc:  # noqa: BLE001 - an error must deny, not allow
        log.warning("permission decision failed for %s: %s", session_id, exc)
        _spawn(_reply_permission(session_id, request_id, "reject"))
        return
    _spawn(_reply_permission(session_id, request_id,
                            "once" if decision.allowed else "reject"))


def _set_action_throttled(db: Session, agent: Agent, action: str) -> None:
    now = time.time()
    last = _last_action_written.get(agent.id, 0.0)
    if now - last < 2.0:
        return
    _last_action_written[agent.id] = now
    agent.last_action = action[:300]
    agent.last_activity_at = now_ms()
