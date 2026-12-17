"""Request correlation, structured logging and cancellation-safe context."""

from __future__ import annotations

import contextvars
import json
import logging
import time
import uuid
from typing import Any, MutableMapping

from starlette.types import ASGIApp, Message, Receive, Scope, Send

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)
trace_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("trace_id", default=None)
project_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("project_id", default=None)
task_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("task_id", default=None)
execution_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("execution_id", default=None)
session_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("session_id", default=None)
agent_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("agent_id", default=None)

_CONTEXT_FIELDS = {
    "request_id": request_id_var,
    "trace_id": trace_id_var,
    "project_id": project_id_var,
    "task_id": task_id_var,
    "execution_id": execution_id_var,
    "session_id": session_id_var,
    "agent_id": agent_id_var,
}


def current_context() -> dict[str, str | None]:
    return {name: var.get() for name, var in _CONTEXT_FIELDS.items()}


def get_request_id() -> str | None:
    return request_id_var.get()


def set_context(**values: Any) -> None:
    for name, value in values.items():
        var = _CONTEXT_FIELDS.get(name)
        if var is not None and value is not None:
            var.set(str(value))


class ContextFilter(logging.Filter):
    """Attach correlation ids to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        for name, value in current_context().items():
            if not hasattr(record, name):
                setattr(record, name, value)
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for name in _CONTEXT_FIELDS:
            value = getattr(record, name, None)
            if value is not None:
                payload[name] = value
        for key, value in record.__dict__.items():
            if key in payload or key.startswith("_") or key in {
                "name", "msg", "args", "levelname", "levelno", "pathname",
                "filename", "module", "exc_info", "exc_text", "stack_info",
                "lineno", "funcName", "created", "msecs", "relativeCreated",
                "thread", "threadName", "processName", "process", "taskName",
                "message", "asctime",
            }:
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, separators=(",", ":"))


def configure_logging(level: str, log_format: str) -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler()
    handler.addFilter(ContextFilter())
    if log_format.lower() == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s request_id=%(request_id)s "
            "trace_id=%(trace_id)s: %(message)s"
        ))
        handler.addFilter(ContextFilter())
    root.handlers = [handler]


class ObservabilityMiddleware:
    """Add request and trace ids, headers, and one structured access log."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        request_id = headers.get("x-request-id") or f"req_{uuid.uuid4().hex[:20]}"
        trace_id = headers.get("x-trace-id") or headers.get("traceparent") or f"trc_{uuid.uuid4().hex[:20]}"
        req_token = request_id_var.set(request_id)
        trace_token = trace_id_var.set(trace_id)
        scope.setdefault("state", {})["request_id"] = request_id
        scope.setdefault("state", {})["trace_id"] = trace_id
        started = time.perf_counter()
        status_code = 500

        async def _send(message: Message) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
                raw_headers = list(message.get("headers", []))
                raw_headers.append((b"x-request-id", request_id.encode("latin-1")))
                raw_headers.append((b"x-trace-id", trace_id.encode("latin-1")))
                message["headers"] = raw_headers
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            logging.getLogger("orchestrator.http").info(
                "http_request",
                extra={
                    "method": scope.get("method"),
                    "path": scope.get("path"),
                    "status": status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                    "request_id": request_id,
                    "trace_id": trace_id,
                },
            )
            request_id_var.reset(req_token)
            trace_id_var.reset(trace_token)


def health_indicators() -> dict[str, Any]:
    """Return only facts backed by stored data or local integration checks."""
    import os
    from pathlib import Path
    from sqlalchemy import func, text

    from .config import get_settings
    from .db import db_session
    from .models import BackupRun, GitHubActivity, OrchestratorLease, TaskExecution

    settings = get_settings()
    out: dict[str, Any] = {
        "database": {"status": "unknown", "path": str(settings.db_path)},
        "workspace": {"status": "unknown", "path": str(settings.workspace_root)},
        "opencode": {
            "status": "configured" if Path(settings.oc_service_config).exists() else "not_configured",
            "source": "config_file",
            "service_url": settings.oc_service_url,
        },
        "github": {"status": "stored", "recent_events": 0, "last_sync_at": None},
        "scheduler": {"status": "unknown", "lease_holder": None, "lease_expires_at": None},
        "backups": {"count": 0, "last_backup_at": None},
        "executions": {"active": 0},
    }
    try:
        out["database"]["status"] = "ok"
        out["workspace"]["status"] = (
            "ok" if settings.workspace_root.is_dir() and os.access(settings.workspace_root, os.W_OK)
            else ("missing" if not settings.workspace_root.exists() else "not_writable")
        )
    except OSError:
        pass
    try:
        with db_session() as db:
            db.execute(text("SELECT 1"))
            out["database"]["status"] = "ok"
            out["github"]["recent_events"] = int(db.query(func.count(GitHubActivity.id)).scalar() or 0)
            latest_gh = db.query(GitHubActivity).order_by(GitHubActivity.created_at.desc()).first()
            out["github"]["last_sync_at"] = latest_gh.created_at if latest_gh else None
            lease = db.get(OrchestratorLease, "dispatcher")
            if lease is not None:
                from .models import now_ms

                out["scheduler"] = {
                    "status": "active" if lease.status == "active" and lease.expires_at >= now_ms() else "expired_or_released",
                    "lease_holder": lease.instance_id,
                    "lease_expires_at": lease.expires_at,
                }
            else:
                out["scheduler"]["status"] = "no_lease"
            latest_backup = db.query(BackupRun).order_by(BackupRun.created_at.desc()).first()
            out["backups"] = {
                "count": int(db.query(func.count(BackupRun.id)).scalar() or 0),
                "last_backup_at": latest_backup.created_at if latest_backup else None,
            }
            out["executions"]["active"] = int(
                db.query(func.count(TaskExecution.id)).filter(
                    TaskExecution.state.in_(("dispatching", "running", "waiting"))
                ).scalar() or 0
            )
    except Exception as exc:  # noqa: BLE001
        out["database"]["status"] = "error"
        out["database"]["error"] = str(exc)[:200]
    return out
