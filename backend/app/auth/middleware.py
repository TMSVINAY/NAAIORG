"""Deny-by-default HTTP authentication / RBAC gate.

Rules (Phase 0):
* ``/api/health``, ``/api/meta`` and the auth entry points are public.
* Every other ``/api/*`` request needs a valid session cookie or agent token.
* Only the human CEO may mutate state. Auditors and agent identities are
  read-only over HTTP; agents act through the orchestrator service.
* Cookie-authenticated mutations are rejected when a browser ``Origin`` is not
  in the configured allow-list (CSRF defence in depth alongside SameSite=Lax).
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from ..config import get_settings
from ..db import db_session
from .deps import Principal
from .service import resolve_agent_token, resolve_session

log = logging.getLogger("orchestrator.auth.middleware")

PUBLIC_PATHS = {
    "/health",
    "/api/health",
    "/api/health/details",
    "/api/meta",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# Authenticated non-CEO users may still rotate their own password.
SELF_SERVICE_MUTATIONS = {"/api/auth/change-password"}


def _headers(scope: Scope) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw_name, raw_value in scope.get("headers", []):
        try:
            out[raw_name.decode("latin-1").lower()] = raw_value.decode("latin-1")
        except Exception:  # noqa: BLE001
            continue
    return out


def _cookie_value(cookie_header: str, name: str) -> Optional[str]:
    for part in cookie_header.split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key == name:
            return value
    return None


def _resolve_principal(scope: Scope) -> Optional[Principal]:
    headers = _headers(scope)
    raw_token = ""
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        raw_token = auth[7:].strip()
    if not raw_token:
        raw_token = headers.get("x-agent-token", "").strip()
    cookie_token = _cookie_value(headers.get("cookie", ""), get_settings().cookie_name)

    try:
        with db_session() as db:
            if raw_token:
                if raw_token.startswith("agt_"):
                    found = resolve_agent_token(db, raw_token)
                    if found:
                        agent, _cred = found
                        return Principal(
                            kind="agent",
                            id=agent.id,
                            role="agent",
                            auth_method="agent_token",
                            display_name=agent.name,
                            agent_id=agent.id,
                            agent_key=agent.agent_key,
                        )
                else:
                    found = resolve_session(db, raw_token)
                    if found:
                        user, session = found
                        return Principal(
                            kind="user",
                            id=user.id,
                            role=user.role,
                            auth_method="session",
                            email=user.email,
                            display_name=user.display_name,
                            session_id=session.id,
                        )
            if cookie_token:
                found = resolve_session(db, cookie_token)
                if found:
                    user, session = found
                    return Principal(
                        kind="user",
                        id=user.id,
                        role=user.role,
                        auth_method="session",
                        email=user.email,
                        display_name=user.display_name,
                        session_id=session.id,
                    )
    except Exception as e:  # noqa: BLE001 — auth must fail closed, not crash the API
        log.warning("principal resolution failed: %s", e)
    return None


async def _send_json(scope: Scope, receive: Receive, send: Send, status: int, detail: str) -> None:
    response = JSONResponse({"detail": detail}, status_code=status)
    await response(scope, receive, send)


class AuthGateMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path") or "")
        method = str(scope.get("method") or "GET").upper()
        if not path.startswith("/api"):
            await self.app(scope, receive, send)
            return

        principal = _resolve_principal(scope)
        state: dict[str, Any] = scope.setdefault("state", {})
        state["principal"] = principal

        if method == "OPTIONS" or path in PUBLIC_PATHS:
            await self.app(scope, receive, send)
            return

        if principal is None:
            await _send_json(scope, receive, send, 401, "authentication required")
            return

        if (
            method not in SAFE_METHODS
            and path not in SELF_SERVICE_MUTATIONS
            and not principal.is_ceo
        ):
            await _send_json(scope, receive, send, 403, "CEO role required for state changes")
            return

        if method not in SAFE_METHODS:
            origin = _headers(scope).get("origin", "")
            if origin and origin not in get_settings().allowed_origins:
                await _send_json(scope, receive, send, 403, "origin not allowed")
                return

        await self.app(scope, receive, send)
