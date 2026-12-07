"""SQLAlchemy engine/session setup (SQLite, WAL, FK on)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import event
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


def _connect_args(path: Path) -> dict:
    return {"check_same_thread": False, "timeout": 30}


def _make_engine(db_path: Path) -> Engine:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    engine = create_engine(url, connect_args=_connect_args(db_path), future=True)

    @event.listens_for(engine, "connect")
    def _set_pragmas(dbapi_connection, _record):  # pragma: no cover - driver hook
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.close()

    return engine


_settings = get_settings()
engine = _make_engine(_settings.db_path)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_db():
    """FastAPI dependency."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def db_session() -> Session:
    """Plain context-manager-friendly session for services/background tasks."""
    return SessionLocal()


def _ensure_phase0_columns() -> None:
    """Additive SQLite upgrade for databases created before Phase 0.

    Alembic owns fresh installs; this keeps the currently-running local
    database usable without a destructive rebuild.
    """
    with engine.begin() as conn:
        columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(audit_log)").fetchall()
        }
        if columns:
            for name, ddl in (
                ("seq", "ALTER TABLE audit_log ADD COLUMN seq INTEGER"),
                ("prev_hash", "ALTER TABLE audit_log ADD COLUMN prev_hash VARCHAR(64)"),
                ("hash", "ALTER TABLE audit_log ADD COLUMN hash VARCHAR(64)"),
            ):
                if name not in columns:
                    conn.exec_driver_sql(ddl)
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_audit_seq ON audit_log (seq)"
        )
        # Duplicate-execution guard: at most one 'running' execution per task.
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_running_exec "
            "ON task_executions(task_id) WHERE status = 'running'"
        )


def _ensure_phase1_columns() -> None:
    """Additive safety path for local DBs started before Phase 1.

    Alembic remains the source of truth. This only prevents a legacy local DB
    from failing at startup before its revision has been upgraded.
    """
    with engine.begin() as conn:
        columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(agents)").fetchall()}
        for name, ddl in (
            ("authority_level", "ALTER TABLE agents ADD COLUMN authority_level VARCHAR(40)"),
            ("decision_rights", "ALTER TABLE agents ADD COLUMN decision_rights JSON"),
            ("escalation_path", "ALTER TABLE agents ADD COLUMN escalation_path JSON"),
            ("kpis", "ALTER TABLE agents ADD COLUMN kpis JSON"),
            ("knowledge_scopes", "ALTER TABLE agents ADD COLUMN knowledge_scopes JSON"),
            ("integration_scopes", "ALTER TABLE agents ADD COLUMN integration_scopes JSON"),
            ("cost_center", "ALTER TABLE agents ADD COLUMN cost_center VARCHAR(80)"),
            ("max_parallel_tasks", "ALTER TABLE agents ADD COLUMN max_parallel_tasks INTEGER"),
            ("review_required_for", "ALTER TABLE agents ADD COLUMN review_required_for JSON"),
            ("executive_role", "ALTER TABLE agents ADD COLUMN executive_role VARCHAR(80)"),
        ):
            if name not in columns:
                conn.exec_driver_sql(ddl)


def _ensure_phase2_columns() -> None:
    """Additive safety path for GitHub intake + phase extraction fields."""
    with engine.begin() as conn:
        project_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(projects)").fetchall()}
        for name, ddl in (
            ("github_repo_url", "ALTER TABLE projects ADD COLUMN github_repo_url TEXT"),
            ("github_repo_owner", "ALTER TABLE projects ADD COLUMN github_repo_owner VARCHAR(120)"),
            ("github_repo_name", "ALTER TABLE projects ADD COLUMN github_repo_name VARCHAR(200)"),
            ("github_default_branch", "ALTER TABLE projects ADD COLUMN github_default_branch VARCHAR(120)"),
            ("github_working_branch", "ALTER TABLE projects ADD COLUMN github_working_branch VARCHAR(120)"),
            ("github_connection_status", "ALTER TABLE projects ADD COLUMN github_connection_status VARCHAR(40)"),
            ("github_last_sync_at", "ALTER TABLE projects ADD COLUMN github_last_sync_at INTEGER"),
            ("requirement_processing_status", "ALTER TABLE projects ADD COLUMN requirement_processing_status VARCHAR(40)"),
            ("requirement_summary", "ALTER TABLE projects ADD COLUMN requirement_summary TEXT"),
        ):
            if project_cols and name not in project_cols:
                conn.exec_driver_sql(ddl)

        doc_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(project_documents)").fetchall()}
        for name, ddl in (
            ("original_filename", "ALTER TABLE project_documents ADD COLUMN original_filename VARCHAR(300)"),
            ("file_type", "ALTER TABLE project_documents ADD COLUMN file_type VARCHAR(40)"),
            ("extracted_text_path", "ALTER TABLE project_documents ADD COLUMN extracted_text_path TEXT"),
            ("processing_status", "ALTER TABLE project_documents ADD COLUMN processing_status VARCHAR(40)"),
        ):
            if doc_cols and name not in doc_cols:
                conn.exec_driver_sql(ddl)


def _ensure_sprint1_columns() -> None:
    """Additive upgrade for dispatch scheduling + execution metrics.

    Alembic owns fresh installs; this keeps a running local database usable
    without a destructive rebuild.
    """
    with engine.begin() as conn:
        task_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(tasks)").fetchall()}
        for name, ddl in (
            ("next_attempt_at", "ALTER TABLE tasks ADD COLUMN next_attempt_at INTEGER"),
            ("model_override", "ALTER TABLE tasks ADD COLUMN model_override VARCHAR(120)"),
            ("ready_at", "ALTER TABLE tasks ADD COLUMN ready_at INTEGER"),
        ):
            if task_cols and name not in task_cols:
                conn.exec_driver_sql(ddl)

        exe_cols = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(task_executions)").fetchall()
        }
        for name, ddl in (
            ("model_used", "ALTER TABLE task_executions ADD COLUMN model_used VARCHAR(120)"),
            ("queue_wait_ms", "ALTER TABLE task_executions ADD COLUMN queue_wait_ms INTEGER"),
            ("latency_ms", "ALTER TABLE task_executions ADD COLUMN latency_ms INTEGER"),
            ("tokens_in", "ALTER TABLE task_executions ADD COLUMN tokens_in INTEGER"),
            ("tokens_out", "ALTER TABLE task_executions ADD COLUMN tokens_out INTEGER"),
            ("cost_usd", "ALTER TABLE task_executions ADD COLUMN cost_usd FLOAT"),
        ):
            if exe_cols and name not in exe_cols:
                conn.exec_driver_sql(ddl)


def _normalise_autonomous_state() -> None:
    """Retire human approval gates without deleting historical records.

    * legacy awaiting-approval project statuses map onto the live stage
    * any leftover pending human approval is closed as cancelled history
    """
    with engine.begin() as conn:
        try:
            conn.exec_driver_sql(
                "UPDATE projects SET status='analysis' "
                "WHERE status='awaiting_analysis_approval'"
            )
            conn.exec_driver_sql(
                "UPDATE projects SET status='architecture' "
                "WHERE status='awaiting_architecture_approval'"
            )
        except Exception:  # noqa: BLE001 — table may not exist in a fresh DB yet
            pass
        try:
            conn.exec_driver_sql(
                "UPDATE approvals SET status='cancelled', "
                "decision=COALESCE(decision, 'cancelled'), "
                "decision_comment=COALESCE(decision_comment, "
                "'Human approval workflow removed; decided autonomously via the "
                "AI Executive Decision Centre.') "
                "WHERE status='pending'"
            )
        except Exception:  # noqa: BLE001
            pass


def _ensure_git_columns() -> None:
    """Additive upgrade for git credentials + execution context."""
    from .models import Base
    Base.metadata.create_all(bind=engine, tables=[__import__("app.models", fromlist=["GitCredential"]).GitCredential.__table__])
    with engine.begin() as conn:
        exe_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(task_executions)").fetchall()}
        for name, ddl in (
            ("repository_id", "ALTER TABLE task_executions ADD COLUMN repository_id VARCHAR(40)"),
            ("branch_name", "ALTER TABLE task_executions ADD COLUMN branch_name VARCHAR(120)"),
            ("workspace_path", "ALTER TABLE task_executions ADD COLUMN workspace_path TEXT"),
        ):
            if exe_cols and name not in exe_cols:
                conn.exec_driver_sql(ddl)


def _ensure_stall_columns() -> None:
    """Additive upgrade for persisted stall-recovery state."""
    with engine.begin() as conn:
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(projects)").fetchall()}
        if "stall_first_seen_at" not in cols:
            conn.exec_driver_sql("ALTER TABLE projects ADD COLUMN stall_first_seen_at INTEGER")


def _ensure_post_deployment_columns() -> None:
    """Additive upgrade for post-deployment ticketing scope."""
    with engine.begin() as conn:
        project_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(projects)").fetchall()}
        if project_cols and "organisation_id" not in project_cols:
            conn.exec_driver_sql("ALTER TABLE projects ADD COLUMN organisation_id VARCHAR(40)")


def init_db() -> None:
    from . import models  # noqa: F401  (register tables)

    Base.metadata.create_all(bind=engine)
    _ensure_phase0_columns()
    _ensure_phase1_columns()
    _ensure_phase2_columns()
    _ensure_sprint1_columns()
    _ensure_git_columns()
    _ensure_stall_columns()
    _ensure_post_deployment_columns()
    _normalise_autonomous_state()
