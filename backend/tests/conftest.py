"""Test fixtures.

Environment variables must be set BEFORE any `app.*` import, because the
settings object and SQLAlchemy engine are created at import time.
"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

_TMP = pathlib.Path(tempfile.mkdtemp(prefix="orch-test-"))
os.environ["ORCH_DB_PATH"] = str(_TMP / "orchestrator.db")
os.environ["WORKSPACE_ROOT"] = str(_TMP / "workspace")
os.environ["ORCH_DISPATCH_ENABLED"] = "0"   # never spawn real agent sessions in tests
os.environ["ORCH_LOG_LEVEL"] = "WARNING"
os.environ["ORCH_CEO_EMAIL"] = "ceo@test.local"
os.environ["ORCH_CEO_PASSWORD"] = "test-ceo-password-123"
os.environ["ORCH_SECRET_KEY_PATH"] = str(_TMP / "secrets.key")
os.environ["ORCH_BACKUP_DIR"] = str(_TMP / "backups")
os.environ["ORCH_BOOTSTRAP_PASSWORD_FILE"] = str(_TMP / "bootstrap-ceo-password.txt")
os.environ["ORCH_COOKIE_SECURE"] = "0"

CEO_EMAIL = os.environ["ORCH_CEO_EMAIL"]
CEO_PASSWORD = os.environ["ORCH_CEO_PASSWORD"]

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def tmp_root() -> pathlib.Path:
    return _TMP


@pytest.fixture(scope="session")
def app() -> Any:
    from app.main import create_app

    application = create_app()
    return application


def login(client: TestClient, email: str = CEO_EMAIL, password: str = CEO_PASSWORD) -> Any:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp


@pytest.fixture(scope="session")
def client(app: Any) -> Any:
    with TestClient(app) as test_client:
        login(test_client)
        yield test_client


@pytest.fixture()
def anon(app: Any, client: Any) -> Any:
    """Unauthenticated client with an isolated cookie jar; app is already started."""
    return TestClient(app)


@pytest.fixture()
def db() -> Generator[Session, None, None]:
    """Isolated database per test using nested transaction isolation.
    
    Each test starts a nested transaction that is rolled back after the test completes,
    preventing concurrent write conflicts with SQLite.
    """
    from app.db import init_db, db_session, engine, Base, get_settings
    import app.db
    
    # Begin a nested transaction
    connection = engine.connect()
    nested_tx = connection.begin_nested()
    
    # Session scoped to this connection
    session_local = sessionmaker(bind=connection, autoflush=False, expire_on_commit=False, future=True)
    session = session_local()
    
    # Begin a full transaction
    session.begin()
    
    try:
        init_db()
        yield session
        # Rollback the transaction to clean up
        session.rollback()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        nested_tx.rollback()
        connection.close()
