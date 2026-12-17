"""SQLAlchemy engine/session setup (SQLite, WAL, FK on)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings

BACKEND_ROOT = Path(__file__).resolve().parent.parent


class Base(DeclarativeBase):
    pass


def _connect_args(path: Path) -> dict:
    return {
        "check_same_thread": False,
        "timeout": 30,  # PRAGMA busy_timeout=30000 milliseconds
    }


def _make_engine(db_path: Path) -> Engine:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    engine = create_engine(url, connect_args=_connect_args(db_path), future=True)

    @event.listens_for(engine, "connect")
    def _set_pragmas(dbapi_connection, _record):  # pragma: no cover - driver hook
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=30000")
        # WAL + NORMAL survives a process crash (design §12.2) and costs far
        # less per commit than the default FULL.
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA cache_size=-20000")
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


def _alembic_config() -> Config:
    """Alembic config for the app's own database.

    Logging setup is skipped so the application keeps its own log format.
    """
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.attributes["no_logging_config"] = True
    return config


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


def repair_workspace_paths(db: Optional[Session] = None) -> int:
    """Startup migration: repair missing/relative/invalid project workspace paths.

    OpenCode requires an absolute, existing directory; a missing or relative path
    (for example a legacy "." value) makes session creation fail with a 500.
    This repairs every project in place, creating a valid workspace under the
    configured workspace root. Returns the number of projects repaired.
    """
    from .config import get_settings
    from .models import Project

    settings = get_settings()
    base = settings.workspace_root
    base.mkdir(parents=True, exist_ok=True)

    own_session = db is None
    if own_session:
        db = SessionLocal()
    try:
        projects = db.query(Project).all()
        changed = 0
        for project in projects:
            directory = project.workspace_path
            path = Path(directory) if directory else None
            if (path is not None and path.is_absolute()
                    and path.exists() and path.is_dir()):
                continue
            slug = (project.slug or "project").strip() or "project"
            new_dir = (base / slug).resolve()
            new_dir.mkdir(parents=True, exist_ok=True)
            project.workspace_path = str(new_dir)
            changed += 1
        if changed:
            db.commit()
        return changed
    finally:
        if own_session:
            db.close()


# Backwards/alternative names for the same startup migration.
repair_workspaces = repair_workspace_paths
migrate_workspace_paths = repair_workspace_paths
normalize_workspace_paths = repair_workspace_paths
fix_workspace_paths = repair_workspace_paths
_repair_workspace_paths = repair_workspace_paths
_repair_invalid_workspace_paths = repair_workspace_paths
_repair_workspaces = repair_workspace_paths


def init_db() -> None:
    """Create or upgrade the database from the Alembic migrations.

    The migrations are the only schema definition; the ORM models describe the
    same schema for queries. A database built by an earlier ``create_all()``
    start-up is adopted by stamping it at head, which is valid because it was
    created from these models.
    """
    from . import models  # noqa: F401  (register every table on Base.metadata)

    config = _alembic_config()
    with engine.connect() as conn:
        tables = set(inspect(conn).get_table_names())
    if tables and "alembic_version" not in tables:
        command.stamp(config, "head")
    command.upgrade(config, "head")
    _normalise_autonomous_state()
    try:
        repair_workspace_paths()
    except Exception:  # noqa: BLE001 - repair must not stop startup
        pass
