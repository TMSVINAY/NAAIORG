"""FastAPI dependencies for the authenticated principal and RBAC."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from fastapi import HTTPException, Request


@dataclass(frozen=True)
class Principal:
    kind: str                    # "user" | "agent"
    id: str
    role: str                    # "ceo" | "auditor" | "agent"
    auth_method: str             # "session" | "agent_token"
    email: Optional[str] = None
    display_name: Optional[str] = None
    agent_id: Optional[str] = None
    agent_key: Optional[str] = None
    session_id: Optional[str] = None

    @property
    def is_user(self) -> bool:
        return self.kind == "user"

    @property
    def is_ceo(self) -> bool:
        return self.kind == "user" and self.role == "ceo"

    @property
    def is_auditor(self) -> bool:
        return self.kind == "user" and self.role == "auditor"

    def actor(self) -> tuple[str, str]:
        """(actor_type, actor_id) for the audit log."""
        if self.kind == "user":
            return "human", self.email or self.id
        return "agent", self.agent_key or self.id

    def public(self) -> dict:
        return {
            "kind": self.kind,
            "id": self.id,
            "role": self.role,
            "auth_method": self.auth_method,
            "email": self.email,
            "display_name": self.display_name,
            "agent_id": self.agent_id,
            "agent_key": self.agent_key,
        }


def get_principal(request: Request) -> Optional[Principal]:
    return getattr(request.state, "principal", None)


def require_authenticated(request: Request) -> Principal:
    principal = get_principal(request)
    if principal is None:
        raise HTTPException(status_code=401, detail="authentication required")
    return principal


def require_ceo(request: Request) -> Principal:
    principal = require_authenticated(request)
    if not principal.is_ceo:
        raise HTTPException(status_code=403, detail="CEO role required")
    return principal


def require_ceo_or_auditor(request: Request) -> Principal:
    principal = require_authenticated(request)
    if not (principal.is_ceo or principal.is_auditor):
        raise HTTPException(status_code=403, detail="CEO or auditor role required")
    return principal


def require_read_principal(request: Request) -> Principal:
    """Read endpoints are available to any authenticated principal."""
    return require_authenticated(request)
