"""Application factory and API entry point."""

from __future__ import annotations

import logging
import os
import signal
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .auth.middleware import AuthGateMiddleware
from .compat.router import router as compat_router
from .auth.router import router as auth_router
from .auth.service import seed_ceo
from .audit.service import backfill_audit_chain
from .config import REPO_ROOT, get_settings
from .db import db_session, init_db
from .governance.authority import seed_authority_rules
from .governance.authority_router import router as authority_router
from .governance.router import router as governance_router
from .decisions.router import router as decisions_router
from .metrics.router import router as metrics_router
from .notifications.router import router as notifications_router
from .org.router import router as org_router
from .opencode.events import router as bridge_router
from .projects.router import router as projects_router
from .deployment.router import router as deployment_router
from .git.router import router as git_router
from .tasks.router import router as tasks_router
from .approvals.router import router as approvals_router
from .intake.router import router as intake_router
from .questions import router as questions_router
from .activity_router import router as activity_router
from .tickets.router import router as tickets_router
from .tickets.service import backfill_project_organisations, ensure_default_organisation
from .org.seed import seed_organization
from .orchestrator import start_orchestrator, stop_orchestrator
from .orchestrator.pubsub import bus

settings = get_settings()

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("orchestrator")


def _install_shutdown_hook() -> list[tuple[int, Any]]:
    """Close open streams on a stop signal before uvicorn waits on them.

    Uvicorn waits for active responses before it runs the lifespan shutdown.
    The signal hook runs first and wakes every stream, so shutdown stays fast.
    """
    if threading.current_thread() is not threading.main_thread():
        return []
    saved: list[tuple[int, Any]] = []
    signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        signals.append(signal.SIGBREAK)

    def _handler(signum: int, frame: Any, previous: Any) -> None:
        bus.close()
        if callable(previous):
            previous(signum, frame)
        else:
            signal.signal(signum, previous)
            signal.raise_signal(signum)

    for sig in signals:
        try:
            previous = signal.getsignal(sig)
            signal.signal(sig, lambda s, f, p=previous: _handler(s, f, p))
            saved.append((sig, previous))
        except (OSError, RuntimeError, ValueError):
            continue
    return saved


def _restore_shutdown_hook(saved: list[tuple[int, Any]]) -> None:
    for sig, previous in saved:
        try:
            signal.signal(sig, previous)
        except (OSError, RuntimeError, ValueError):
            continue


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with db_session() as db:
        result = seed_organization(db)
        authority = seed_authority_rules(db)
        backfill = backfill_audit_chain(db)
        bootstrap = seed_ceo(db, settings)
        organisation = ensure_default_organisation(db)
        post_deployment_backfill = backfill_project_organisations(db)
    log.info("organization seeded: %s", result)
    log.info("authority matrix ready: %s", authority)
    log.info("audit chain ready: %s", backfill)
    log.info("post-deployment organisation ready: %s (%d projects linked)",
             organisation.slug, post_deployment_backfill)
    log.info("CEO bootstrap: %s", {"created": bootstrap["created"], "email": bootstrap["email"]})
    bus.open()
    saved_signals = _install_shutdown_hook()
    await start_orchestrator()
    try:
        yield
    finally:
        # Close open browser streams first so graceful shutdown is quick.
        bus.close()
        _restore_shutdown_hook(saved_signals)
        await stop_orchestrator()


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI Software Development Organization",
        version="1.0.0",
        description="Orchestrator for a multi-agent AI software development organization built on OpenCode.",
        lifespan=lifespan,
    )
    # Authentication runs inside CORS so error responses still carry CORS
    # headers. CORS must list explicit origins when cookies are enabled.
    app.add_middleware(AuthGateMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(compat_router)
    app.include_router(auth_router)
    app.include_router(governance_router)
    app.include_router(authority_router)
    app.include_router(decisions_router)
    app.include_router(metrics_router)
    app.include_router(notifications_router)
    app.include_router(org_router)
    app.include_router(bridge_router)
    app.include_router(projects_router)
    app.include_router(deployment_router)
    app.include_router(git_router)
    app.include_router(tasks_router)
    app.include_router(approvals_router)
    app.include_router(intake_router)
    app.include_router(questions_router)
    app.include_router(activity_router)
    app.include_router(tickets_router)

    @app.get("/health")
    @app.get("/api/health")
    def health() -> dict:
        return {
            "status": "ok",
            "repo_root": str(REPO_ROOT),
            "workspace": str(settings.workspace_root),
            "database": str(settings.db_path),
        }

    @app.get("/api/meta")
    def meta() -> dict:
        """Non-sensitive environment facts for the dashboard settings screen."""
        return {
            "opencode_service_url": settings.oc_service_url,
            "opencode_service_configured": Path(settings.oc_service_config).exists(),
            "workspace_root": str(settings.workspace_root),
            "database_path": str(settings.db_path),
            "log_level": settings.log_level,
            "env": {
                "MAX_TASK_RETRIES": os.environ.get("MAX_TASK_RETRIES"),
                "MAX_CONCURRENT_EXECUTIONS": os.environ.get("MAX_CONCURRENT_EXECUTIONS"),
                "PERMISSION_ASK_TIMEOUT_S": os.environ.get("PERMISSION_ASK_TIMEOUT_S"),
                "ORCH_DISPATCH_ENABLED": os.environ.get("ORCH_DISPATCH_ENABLED"),
            },
        }

    return app


app = create_app()
