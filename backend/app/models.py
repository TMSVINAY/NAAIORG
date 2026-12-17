"""ORM tables for the AI software development organization.

See docs/milestone-1/06-database-design.md for the design rationale.
"""

from __future__ import annotations

import time
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

# ---------------------------------------------------------------------------
# Status vocabularies (kept in one place; mirrored in docs and frontend)
# ---------------------------------------------------------------------------

AGENT_STATUSES = ("idle", "working", "blocked", "error", "offline", "retired")
TASK_STATUSES = (
    "backlog",
    "assigned",
    "in_progress",
    "under_review",
    "testing",
    "blocked",
    "completed",
    "failed",
    "cancelled",
)
PROJECT_STATUSES = (
    "draft",
    "awaiting_requirements",
    "analysis",
    "architecture",
    "development",
    "qa",
    "security",
    "deployment_prep",
    "documentation",
    "release_review",
    "completed",
    "paused",
    "failed",
    "cancelled",
)
APPROVAL_STATUSES = ("pending", "approved", "rejected", "escalated", "cancelled")
APPROVAL_KINDS = (
    "analysis",
    "architecture",
    "scope_change",
    "security_exception",
    "milestone",
    "production_deploy",
    "permission",
    "question",
    # Phase 1 protected subjects are accepted as approval kinds so they can be
    # represented in the same queue and resolved by the authority matrix.
    "approved_requirement_change",
    "financial_commitment",
    "destructive_operation",
)
EXECUTION_STATUSES = ("running", "succeeded", "failed", "interrupted", "rejected_duplicate")

# --- Phase 3 M1: durable execution lifecycle --------------------------------
# `status` stays for backward compatibility and is written in parallel. `state`
# is the durable lifecycle the orchestrator acts on.
EXECUTION_STATES = (
    "pending",
    "queued",
    "dispatching",
    "running",
    "waiting",
    "retrying",
    "completed",
    "failed",
    "cancelled",
)
# Every state except a terminal one. A live row still owns its task.
LIVE_EXECUTION_STATES = ("pending", "queued", "dispatching", "running", "waiting", "retrying")
# One row in these states may exist per task (the duplicate guard).
OCCUPYING_EXECUTION_STATES = ("dispatching", "running", "waiting")
TERMINAL_EXECUTION_STATES = ("completed", "failed", "cancelled")

# Phase 0 RBAC. `ceo` is the only role allowed to mutate state; `auditor` is
# deliberately read-only. Agent identities carry the synthetic `agent` role.
USER_ROLES = ("ceo", "auditor")
PRINCIPAL_ROLES = USER_ROLES + ("agent", "system")

TASK_TYPES = (
    "requirement",
    "architecture",
    "development",
    "testing",
    "security",
    "devops",
    "documentation",
    "release",
    "management",
)

# ---------------------------------------------------------------------------
# Post-deployment review & project feedback ticketing
# ---------------------------------------------------------------------------

TICKET_CATEGORIES = (
    "bug",
    "ui_ux",
    "new_feature",
    "feature_change",
    "performance",
    "security",
    "deployment",
    "documentation",
    "other",
)
TICKET_CATEGORY_LABELS = {
    "bug": "Bug / Functional Issue",
    "ui_ux": "UI/UX Improvement",
    "new_feature": "New Feature Request",
    "feature_change": "Existing Feature Modification",
    "performance": "Performance Issue",
    "security": "Security Issue",
    "deployment": "Deployment Issue",
    "documentation": "Documentation Update",
    "other": "Other",
}
TICKET_PRIORITIES = ("low", "medium", "high", "critical")
TICKET_ENVIRONMENTS = ("development", "staging", "production")
TICKET_STATUSES = (
    "open",
    "analysing",
    "assigned",
    "in_progress",
    "under_testing",
    "ready_for_review",
    "resolved",
    "closed",
    "reopened",
    "rejected",
)
TICKET_ACTIVE_STATUSES = (
    "open",
    "analysing",
    "assigned",
    "in_progress",
    "under_testing",
    "ready_for_review",
    "reopened",
)
REVIEW_STATUSES = ("pending", "in_progress", "reviewed")
MAINTENANCE_STATUSES = ("clear", "issues_open", "changes_in_progress")
ROOT_CAUSE_CATEGORIES = (
    "missed_requirement",
    "implementation_defect",
    "design_problem",
    "testing_gap",
    "unknown",
)

# Statuses a ticket may move to from each current status. The workflow is
# deliberately explicit: no ticket can skip verification and jump to resolved.
TICKET_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("analysing", "rejected"),
    "analysing": ("assigned", "in_progress", "rejected"),
    "assigned": ("in_progress", "rejected"),
    "in_progress": ("under_testing", "ready_for_review", "rejected"),
    "under_testing": ("in_progress", "ready_for_review", "rejected"),
    "ready_for_review": ("in_progress", "resolved", "rejected"),
    "resolved": ("closed", "reopened"),
    "closed": ("reopened",),
    "reopened": ("analysing", "assigned", "in_progress", "rejected"),
    "rejected": ("reopened",),
}

DOC_KINDS = (
    "requirement",
    "prd",
    "frd",
    "user_stories",
    "backlog",
    "architecture",
    "db_design",
    "api_spec",
    "ui_spec",
    "tech_plan",
    "test_strategy",
    "test_report",
    "security_report",
    "deployment",
    "release_notes",
    "delivery",
    "readme",
    "install",
    "config_guide",
    "dev_guide",
    "user_manual",
    "api_docs",
    "deploy_guide",
    "troubleshooting",
    "other",
)


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id(prefix: str) -> str:
    import secrets

    return f"{prefix}_{secrets.token_hex(10)}"


class TimestampMixin:
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms)
    updated_at: Mapped[int] = mapped_column(Integer, default=now_ms, onupdate=now_ms)


# ---------------------------------------------------------------------------
# Organization
# ---------------------------------------------------------------------------


class Department(Base, TimestampMixin):
    __tablename__ = "departments"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("dep"))
    key: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    mission: Mapped[str] = mapped_column(Text, default="")
    responsibilities: Mapped[list] = mapped_column(JSON, default=list)
    manager_agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)


class Agent(Base, TimestampMixin):
    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("agt"))
    # OpenCode agent id, e.g. "backend-developer" -> .opencode/agents/backend-developer.md
    agent_key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    department_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("departments.id", ondelete="SET NULL"), nullable=True
    )
    designation: Mapped[str] = mapped_column(String(120), default="")
    role_description: Mapped[str] = mapped_column(Text, default="")
    responsibilities: Mapped[list] = mapped_column(JSON, default=list)
    prohibited: Mapped[list] = mapped_column(JSON, default=list)
    assigned_tools: Mapped[list] = mapped_column(JSON, default=list)
    permission_rules: Mapped[list] = mapped_column(JSON, default=list)
    reporting_manager_agent_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("agents.id", ondelete="SET NULL"), nullable=True
    )
    level: Mapped[int] = mapped_column(Integer, default=3)
    model_tier: Mapped[str] = mapped_column(String(30), default="worker")
    model_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    steps_limit: Mapped[int] = mapped_column(Integer, default=40)
    write_scope: Mapped[list] = mapped_column(JSON, default=list)

    status: Mapped[str] = mapped_column(String(20), default="idle")
    current_task_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    current_project_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    completed_task_count: Mapped[int] = mapped_column(Integer, default=0)
    deliverables: Mapped[list] = mapped_column(JSON, default=list)
    last_action: Mapped[str] = mapped_column(Text, default="")
    next_action: Mapped[str] = mapped_column(Text, default="")
    last_activity_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # hash of generated markdown; used to detect config drift
    config_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    # --- Phase 1 additive governance metadata -----------------------------
    # These fields are structural only. Existing delivery agents keep their
    # prompts, tools and behaviour unchanged.
    authority_level: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    decision_rights: Mapped[Optional[list]] = mapped_column(JSON, default=list, nullable=True)
    escalation_path: Mapped[Optional[list]] = mapped_column(JSON, default=list, nullable=True)
    kpis: Mapped[Optional[list]] = mapped_column(JSON, default=list, nullable=True)
    knowledge_scopes: Mapped[Optional[dict]] = mapped_column(JSON, default=dict, nullable=True)
    integration_scopes: Mapped[Optional[list]] = mapped_column(JSON, default=list, nullable=True)
    cost_center: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    max_parallel_tasks: Mapped[Optional[int]] = mapped_column(Integer, default=3, nullable=True)
    review_required_for: Mapped[Optional[list]] = mapped_column(JSON, default=list, nullable=True)
    executive_role: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)


class AuthorityRule(Base, TimestampMixin):
    """Machine-readable decision rights; fail-closed for unknown subjects."""

    __tablename__ = "authority_rules"
    __table_args__ = (
        UniqueConstraint("scope", "subject", name="uq_authority_scope_subject"),
        Index("ix_authority_scope_subject", "scope", "subject"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("auth"))
    scope: Mapped[str] = mapped_column(String(40), nullable=False)
    subject: Mapped[str] = mapped_column(String(80), nullable=False)
    decision_level: Mapped[str] = mapped_column(String(30), default="human_ceo", nullable=False)
    allowed_roles: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    requires_reason: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    max_amount: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    protected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


class Project(Base, TimestampMixin):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("prj"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[str] = mapped_column(String(20), default="medium")
    status: Mapped[str] = mapped_column(String(40), default="draft")
    workspace_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    progress_pct: Mapped[int] = mapped_column(Integer, default=0)
    paused_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    stall_first_seen_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    phase_started_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # GitHub integration (additive)
    github_repo_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    github_repo_owner: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    github_repo_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    github_default_branch: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    github_working_branch: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    github_connection_status: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    github_last_sync_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Post-deployment ticketing scope. Existing projects are back-filled to the
    # single seeded organisation on startup.
    organisation_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("organisations.id", ondelete="SET NULL"), nullable=True, index=True
    )


class ProjectDocument(Base, TimestampMixin):
    __tablename__ = "project_documents"
    __table_args__ = (UniqueConstraint("project_id", "path", name="uq_doc_path"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("doc"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(40), default="other")
    title: Mapped[str] = mapped_column(String(300), default="")
    path: Mapped[str] = mapped_column(Text, nullable=False)
    produced_by_agent_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("agents.id", ondelete="SET NULL"), nullable=True
    )
    phase: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    checksum: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    original_filename: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    file_type: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    extracted_text_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    processing_status: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------


class ProjectPhase(Base, TimestampMixin):
    __tablename__ = "project_phases"
    __table_args__ = (
        UniqueConstraint("project_id", "phase_number", name="uq_project_phase_number"),
        Index("ix_project_phase_project", "project_id"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("phs"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    phase_number: Mapped[int] = mapped_column(Integer, default=1)
    phase_key: Mapped[str] = mapped_column(String(60), default="")
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    requirements: Mapped[list] = mapped_column(JSON, default=list)
    acceptance_criteria: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(30), default="planned")
    progress_pct: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    completed_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class GitHubActivity(Base):
    __tablename__ = "github_activity"
    __table_args__ = (Index("ix_github_activity_project", "project_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("gha"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    branch_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    commit_sha: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    pull_request_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    pull_request_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    event_status: Mapped[str] = mapped_column(String(40), default="recorded")
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms)


class Task(Base, TimestampMixin):
    __tablename__ = "tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "task_key", name="uq_task_key"),
        Index("ix_task_status", "status"),
        Index("ix_task_project_status", "project_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("tsk"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    task_key: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    type: Mapped[str] = mapped_column(String(30), default="management")
    department_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("departments.id", ondelete="SET NULL"), nullable=True
    )
    assigned_agent_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("agents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reporting_agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="backlog")
    priority: Mapped[str] = mapped_column(String(20), default="medium")
    definition_of_done: Mapped[str] = mapped_column(Text, default="")
    phase: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    depends_on: Mapped[list] = mapped_column(JSON, default=list)
    blocked_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    started_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    completed_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # --- Sprint 1: dispatch scheduling + model routing -------------------
    # Earliest time this task may be dispatched again (retry backoff).
    next_attempt_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Per-task model override installed by the 429 fallback chain.
    model_override: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    # When the task became eligible to run (creation or dependency release).
    ready_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Extra write scopes granted to this task (for example a recovery task
    # limited to the failing stage's folders). Never unrestricted.
    write_grants: Mapped[list] = mapped_column(JSON, default=list)


class TaskDependency(Base, TimestampMixin):
    __tablename__ = "task_dependencies"
    __table_args__ = (
        UniqueConstraint("task_id", "depends_on_task_id", name="uq_task_dep"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("dep"))
    task_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    depends_on_task_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(30), default="finish_to_start")


class TaskExecution(Base, TimestampMixin):
    """One execution attempt of a task by an agent.

    A partial unique index (see migration in db.init) guarantees at most one
    'running' row per task â€” this is the duplicate-execution guard.
    """

    __tablename__ = "task_executions"
    __table_args__ = (
        Index(
            "uq_running_exec",
            "task_id",
            unique=True,
            sqlite_where=text("status = 'running'"),
        ),
        # Phase 3 M1 duplicate guard on the durable lifecycle state.
        Index(
            "uq_active_exec",
            "task_id",
            unique=True,
            sqlite_where=text(
                "state IN ('dispatching', 'running', 'waiting')"
            ),
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("exe"))
    task_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("agents.id", ondelete="SET NULL"), nullable=True
    )
    session_id: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="running")
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    locked_at: Mapped[int] = mapped_column(Integer, default=now_ms)
    heartbeat_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    finished_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    log_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    result_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # --- Git / workspace context (additive) -----------------------------
    repository_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    branch_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    workspace_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # --- Sprint 1: per-execution efficiency facts -----------------------
    model_used: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    queue_wait_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    tokens_in: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    tokens_out: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # Files this session changed, with the hashes used by the permission
    # check. Status: allowed | restored | quarantined | third_party_modified.
    modified_files: Mapped[list] = mapped_column(JSON, default=list)

    # --- Phase 3 M1: durable lifecycle and ownership ---------------------
    # Fine-grained lifecycle state. NULL only on rows created before the
    # migration; those keep their legacy `status` meaning.
    state: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)
    state_changed_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Which orchestrator process owns this execution right now.
    instance_id: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    # Incremented on every ownership transfer; every later write is a
    # compare-and-set on this value so a stale monitor cannot win.
    ownership_epoch: Mapped[Optional[int]] = mapped_column(Integer, default=0, nullable=True)
    cancel_requested_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    cancel_reason: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    # Checkpoint linkage (§10.2). `checkpoint_state` is none, writing,
    # complete or invalid; only a complete checkpoint may be used on resume.
    checkpoint_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    checkpoint_state: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)


class FileClaim(Base):
    """A live claim on one file path, held by one running execution.

    Two agents may never write the same file at the same time. The claim is
    renewed by the session heartbeat and released on completion, failure,
    cancellation or expiry.
    """

    __tablename__ = "file_claims"
    __table_args__ = (
        Index("ix_file_claim_project_path", "project_id", "path", "released_at"),
        Index("ix_file_claim_task", "task_id"),
        Index("ix_file_claim_session", "session_id"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("clm"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms)
    heartbeat_at: Mapped[int] = mapped_column(Integer, default=now_ms)
    released_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    release_reason: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)


class TaskStateTransition(Base):
    """Append-only record of every execution state change.

    This is the durable history the orchestrator and the operator read after a
    restart: what changed, when, why, and who changed it. Rows are never updated.
    """

    __tablename__ = "task_state_transitions"
    __table_args__ = (
        Index("ix_tst_task", "task_id", "created_at"),
        Index("ix_tst_exec", "execution_id", "created_at"),
        Index("ix_tst_project", "project_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("trn"))
    task_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    execution_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("task_executions.id", ondelete="SET NULL"), nullable=True
    )
    project_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    from_state: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    to_state: Mapped[str] = mapped_column(String(20), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    actor: Mapped[str] = mapped_column(String(80), default="orchestrator", nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms, index=True)


class TaskCheckpoint(Base):
    """One durable checkpoint of one execution.

    The manifest and the file blobs live outside the workspace, under
    ``data/checkpoints/<execution_id>/<seq>/``. The row is written only after
    the manifest exists on disk, so a referenced manifest is never half written.
    A checkpoint records observations; it grants no permission (design §10.1).
    """

    __tablename__ = "task_checkpoints"
    __table_args__ = (
        UniqueConstraint("execution_id", "seq", name="uq_checkpoint_exec_seq"),
        Index("ix_checkpoint_task", "task_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("ckp"))
    task_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    execution_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("task_executions.id", ondelete="SET NULL"), nullable=True
    )
    project_id: Mapped[str] = mapped_column(String(40), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    manifest_path: Mapped[str] = mapped_column(Text, nullable=False)
    file_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    workspace_path: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms, nullable=False)
    invalidated_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    invalid_reason: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)


class OrchestratorLease(Base):
    """Single-row lease that names the one dispatcher process.

    A second process may serve the API, but only the lease holder dispatches and
    consumes the OpenCode event stream. The row expires, so a crashed holder is
    replaced without manual action.
    """

    __tablename__ = "orchestrator_leases"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(60), nullable=False)
    host: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    pid: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[int] = mapped_column(Integer, default=now_ms, nullable=False)
    heartbeat_at: Mapped[int] = mapped_column(Integer, default=now_ms, nullable=False)
    expires_at: Mapped[int] = mapped_column(Integer, default=now_ms, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)


class TaskDeliverable(Base, TimestampMixin):
    __tablename__ = "task_deliverables"

    id: Mapped[str] = mapped_column(
        String(40), primary_key=True, default=lambda: new_id("dlv")
    )
    task_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(40), default="other")
    title: Mapped[str] = mapped_column(String(300), default="")
    path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    files_changed: Mapped[list] = mapped_column(JSON, default=list)
    tests_executed: Mapped[list] = mapped_column(JSON, default=list)
    test_results: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    known_limitations: Mapped[str] = mapped_column(Text, default="")


# ---------------------------------------------------------------------------
# Requirements & coverage (requirement registry)
# ---------------------------------------------------------------------------


class Requirement(Base, TimestampMixin):
    """A single, uniquely identified requirement extracted from intake."""

    __tablename__ = "requirements"
    __table_args__ = (
        UniqueConstraint("project_id", "req_key", name="uq_requirement_key"),
        Index("ix_requirement_project", "project_id"),
        Index("ix_requirement_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("req"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    req_key: Mapped[str] = mapped_column(String(40), nullable=False)  # e.g. REQ-1
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(40), default="functional")
    priority: Mapped[str] = mapped_column(String(20), default="medium")
    acceptance_criteria: Mapped[list] = mapped_column(JSON, default=list)
    source: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    phase_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("project_phases.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), default="pending")


class RequirementCoverage(Base, TimestampMixin):
    """Links a requirement to the task/deliverable that covers it."""

    __tablename__ = "requirement_coverage"
    __table_args__ = (
        Index("ix_reqcov_project", "project_id"),
        Index("ix_reqcov_requirement", "requirement_id"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("rcv"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    requirement_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("requirements.id", ondelete="CASCADE"), nullable=False, index=True
    )
    task_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    deliverable_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("task_deliverables.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), default="pending")
    evidence: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


# ---------------------------------------------------------------------------
# Activity / approvals / communications
# ---------------------------------------------------------------------------


class CompletionEvidence(Base):
    """Versioned machine-readable completion evidence for a phase/project."""

    __tablename__ = "completion_evidence"
    __table_args__ = (
        Index("ix_completion_evidence_project", "project_id", "phase_number"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("evd"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    phase_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    phase_key: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    valid: Mapped[bool] = mapped_column(Boolean, default=False)
    validation_errors: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str] = mapped_column(String(120), default="system")
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms)


class ActivityEvent(Base):
    __tablename__ = "activity_events"
    __table_args__ = (
        Index("ix_activity_project_seq", "project_id", "seq"),
        Index("ix_activity_created", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("act"))
    seq: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    project_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    task_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    department_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    type: Mapped[str] = mapped_column(String(80), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    session_id: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms)


class Approval(Base, TimestampMixin):
    __tablename__ = "approvals"
    __table_args__ = (Index("ix_approval_status", "status"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("apr"))
    project_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(40), default="milestone")
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="")
    requested_by_agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    documents: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    decision: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    decided_by: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    decision_comment: Mapped[str] = mapped_column(Text, default="")
    decided_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    due_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class ApprovalEvent(Base):
    __tablename__ = "approval_events"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("aev"))
    approval_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("approvals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    actor: Mapped[str] = mapped_column(String(80), default="system")
    comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms)


class AgentQuestion(Base, TimestampMixin):
    __tablename__ = "agent_questions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("qst"))
    project_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    task_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open")
    answer: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    answered_by: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    answered_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class Decision(Base, TimestampMixin):
    """Permanent project decision log.

    Append-only in practice: final decisions are never edited in place. A
    different outcome is recorded as a new decision that explicitly
    supersedes the earlier one, so no agent can silently contradict a
    finalised architectural decision (master instruction Â§2, Â§6, Â§7).
    """

    __tablename__ = "decisions"
    __table_args__ = (
        Index("ix_decision_project_seq", "project_id", "seq"),
        Index("ix_decision_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("dec"))
    project_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # Monotonic per project; global sequence is intentionally not used because
    # projects are independent discussion/decision contexts.
    seq: Mapped[int] = mapped_column(Integer, default=1)
    kind: Mapped[str] = mapped_column(String(40), default="technical")
    # Phase 4: decision intelligence fields
    phase: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    confidence: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    impact: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    result: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="")
    requested_by_agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    source_question_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    source_task_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    authority_level: Mapped[str] = mapped_column(String(40), default="ai_executive")
    decision_level: Mapped[str] = mapped_column(String(30), default="ai_executive")
    selected_decision: Mapped[str] = mapped_column(Text, default="")
    rationale: Mapped[str] = mapped_column(Text, default="")
    alternatives: Mapped[list] = mapped_column(JSON, default=list)
    risk_assessment: Mapped[dict] = mapped_column(JSON, default=dict)
    instructions: Mapped[str] = mapped_column(Text, default="")
    supersedes_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    decided_by: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    decided_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class Communication(Base):
    __tablename__ = "communications"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("com"))
    project_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    from_agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    to_agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    task_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    channel: Mapped[str] = mapped_column(String(30), default="handoff")
    message: Mapped[str] = mapped_column(Text, default="")
    attachments: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms)


class Defect(Base, TimestampMixin):
    __tablename__ = "defects"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("def"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    defect_key: Mapped[str] = mapped_column(String(40), default="")
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), default="medium")
    steps_to_reproduce: Mapped[str] = mapped_column(Text, default="")
    expected: Mapped[str] = mapped_column(Text, default="")
    actual: Mapped[str] = mapped_column(Text, default="")
    reported_by_agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    assigned_agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open")
    fix_task_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    closed_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class Organisation(Base, TimestampMixin):
    """Tenant-like scope for projects and post-deployment feedback.

    The current product operates a single AI software organisation, but the
    schema and API keep the organisation explicit so tickets always carry a
    stable link to the organisation that owns the project.
    """

    __tablename__ = "organisations"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("org"))
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="active")


class PostDeploymentReview(Base, TimestampMixin):
    """User-facing review of a delivered project, kept separate from its status."""

    __tablename__ = "post_deployment_reviews"
    __table_args__ = (UniqueConstraint("project_id", name="uq_review_project"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("pdr"))
    organisation_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("organisations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(20), default="pending")
    deployment_status: Mapped[str] = mapped_column(String(30), default="unknown")
    deployment_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    production_version: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    last_deployment_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    completion_date: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    reviewed_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class Ticket(Base, TimestampMixin):
    """A post-deployment bug report or change request tied to one project."""

    __tablename__ = "tickets"
    __table_args__ = (
        UniqueConstraint("ticket_key", name="uq_ticket_key"),
        UniqueConstraint("ticket_number", name="uq_ticket_number"),
        Index("ix_ticket_project_status", "project_id", "status"),
        Index("ix_tickets_organisation_id", "organisation_id"),
        Index("ix_ticket_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("tkt"))
    ticket_key: Mapped[str] = mapped_column(String(40), nullable=False)
    ticket_number: Mapped[int] = mapped_column(Integer, nullable=False)
    organisation_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("organisations.id", ondelete="SET NULL"), nullable=True
    )
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(40), default="bug")
    priority: Mapped[str] = mapped_column(String(20), default="medium")
    environment: Mapped[str] = mapped_column(String(20), default="production")
    steps_to_reproduce: Mapped[str] = mapped_column(Text, default="")
    expected_behaviour: Mapped[str] = mapped_column(Text, default="")
    actual_behaviour: Mapped[str] = mapped_column(Text, default="")
    attachments: Mapped[list] = mapped_column(JSON, default=list)
    reported_by: Mapped[str] = mapped_column(String(160), default="")

    status: Mapped[str] = mapped_column(String(30), default="open")
    is_major: Mapped[bool] = mapped_column(Boolean, default=False)
    assigned_agent_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("agents.id", ondelete="SET NULL"), nullable=True
    )
    development_task_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)

    branch_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    base_branch: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    base_commit: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)

    verification: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    verified_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    resolution: Mapped[str] = mapped_column(Text, default="")
    rejection_reason: Mapped[str] = mapped_column(Text, default="")
    resolved_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    closed_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    reopened_count: Mapped[int] = mapped_column(Integer, default=0)

    root_cause_category: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    root_cause: Mapped[str] = mapped_column(Text, default="")
    learning_applied: Mapped[bool] = mapped_column(Boolean, default=False)

    deployment_version: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)


class TicketEvent(Base):
    """Append-only ticket history: status changes, verification, deployment."""

    __tablename__ = "ticket_events"
    __table_args__ = (Index("ix_ticket_event_ticket", "ticket_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("tev"))
    ticket_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    from_status: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    to_status: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    actor: Mapped[str] = mapped_column(String(160), default="system")
    detail: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms)


class TicketDeployment(Base):
    """Deployment record for one ticket change (never mutates the original)."""

    __tablename__ = "ticket_deployments"
    __table_args__ = (Index("ix_ticket_deploy_ticket", "ticket_id", "deployed_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("tdp"))
    ticket_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[str] = mapped_column(String(120), default="")
    branch_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    commit_sha: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="deployed")
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    deployed_at: Mapped[int] = mapped_column(Integer, default=now_ms)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms)


class Notification(Base, TimestampMixin):
    """Persisted user notification with a stable event key for deduplication."""

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("event_key", name="uq_notification_event"),
        Index("ix_notification_user", "user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("ntf"))
    event_key: Mapped[str] = mapped_column(String(200), nullable=False)
    user_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    category: Mapped[str] = mapped_column(String(40), default="system")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="")
    project_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    task_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    href: Mapped[str] = mapped_column(Text, default="")
    read_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[int] = mapped_column(Integer, default=now_ms)
    updated_by: Mapped[str] = mapped_column(String(80), default="system")


class AuditLog(Base):
    """Append-only audit record.

    `seq`, `prev_hash` and `hash` form a tamper-evident chain. Rows created
    before Phase 0 are back-filled once at startup; existing hashes are never
    silently rewritten (verification reports the first broken link instead).
    """

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_entity", "entity_type", "entity_id"),
        Index("ix_audit_seq", "seq"),
        UniqueConstraint("seq", name="uq_audit_seq"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("aud"))
    seq: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    ts: Mapped[int] = mapped_column(Integer, default=now_ms, index=True)
    actor_type: Mapped[str] = mapped_column(String(20), default="system")
    actor_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    entity_id: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    before: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    after: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    request_id: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    prev_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


# ---------------------------------------------------------------------------
# Phase 0: identity, governance, secrets, backups
# ---------------------------------------------------------------------------


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("usr"))
    email: Mapped[str] = mapped_column(String(200), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(160), default="")
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="ceo")
    is_active: Mapped[int] = mapped_column(Integer, default=1)
    last_login_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("ses"))
    user_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms)
    last_seen_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    expires_at: Mapped[int] = mapped_column(Integer, nullable=False)
    revoked_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    ip: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)


class AgentCredential(Base):
    __tablename__ = "agent_credentials"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("cred"))
    agent_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms)
    created_by: Mapped[str] = mapped_column(String(120), default="system")
    last_used_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    revoked_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class SystemState(Base):
    __tablename__ = "system_state"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[int] = mapped_column(Integer, default=now_ms, onupdate=now_ms)
    updated_by: Mapped[str] = mapped_column(String(120), default="system")


class Secret(Base, TimestampMixin):
    __tablename__ = "secrets"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("sec"))
    name: Mapped[str] = mapped_column(String(160), unique=True, nullable=False, index=True)
    ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    algorithm: Mapped[str] = mapped_column(String(40), default="AES-256-GCM")
    key_version: Mapped[int] = mapped_column(Integer, default=1)
    description: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(120), default="system")
    last_rotated_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class BackupRun(Base):
    __tablename__ = "backup_runs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("bkp"))
    filename: Mapped[str] = mapped_column(String(300), nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    manifest_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(20), default="completed")
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ms, index=True)
    created_by: Mapped[str] = mapped_column(String(120), default="system")
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class GitCredential(Base, TimestampMixin):
    """Encrypted-at-rest Git provider credentials.

    Sensitive values (token, ssh private key) are stored only as ciphertext.
    """

    __tablename__ = "git_credentials"
    __table_args__ = (
        Index("ix_gitcred_default", "is_default"),
        Index("ix_gitcred_provider", "provider"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("gcr"))
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), default="github")
    auth_method: Mapped[str] = mapped_column(String(20), default="https_token")
    username: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    repository_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    token_ciphertext: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ssh_key_ciphertext: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    git_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    git_email: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    project_ids: Mapped[list] = mapped_column(JSON, default=list)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    connection_status: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    last_tested_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="system")
    revoked_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
