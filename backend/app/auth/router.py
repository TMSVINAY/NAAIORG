"""Authentication API: login/logout, identity, users and agent tokens."""

from __future__ import annotations

import time
import threading
from collections import OrderedDict
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..audit.service import audit
from ..config import get_settings
from ..db import get_db
from ..models import AgentCredential, User, USER_ROLES
from .deps import get_principal, require_ceo
from .security import verify_password
from .service import (
    authenticate,
    create_session,
    create_user,
    get_agent_by_key,
    issue_agent_token,
    normalize_email,
    revoke_agent_token,
    revoke_active_sessions,
    revoke_all_sessions,
    revoke_session,
    set_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Simple in-process login throttling. Adequate for a single-node local console;
# a distributed deployment should move this to Redis/DB.
_FAILURES: OrderedDict[str, list[float]] = OrderedDict()
_FAILURES_LOCK = threading.Lock()
_WINDOW_S = 300.0
_MAX_FAILURES = 5
_MAX_ENTRIES = 10_000


def _locked(email: str) -> bool:
    now = time.time()
    with _FAILURES_LOCK:
        recent = [t for t in _FAILURES.get(email, []) if now - t < _WINDOW_S]
        if recent:
            _FAILURES[email] = recent
            _FAILURES.move_to_end(email)
        else:
            _FAILURES.pop(email, None)
        return len(recent) >= _MAX_FAILURES


def _record_failure(email: str) -> bool:
    """Atomically check and record one failure; return True when now locked."""
    now = time.time()
    with _FAILURES_LOCK:
        recent = [t for t in _FAILURES.get(email, []) if now - t < _WINDOW_S]
        if len(recent) >= _MAX_FAILURES:
            _FAILURES[email] = recent
            _FAILURES.move_to_end(email)
            return True
        recent.append(now)
        _FAILURES[email] = recent
        _FAILURES.move_to_end(email)
        while len(_FAILURES) > _MAX_ENTRIES:
            _FAILURES.popitem(last=False)
        return False


def _clear_failures(email: str) -> None:
    with _FAILURES_LOCK:
        _FAILURES.pop(email, None)


class LoginRequest(BaseModel):
    email: str
    password: str


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class RevokeSessionsRequest(BaseModel):
    email: Optional[str] = None
    include_current: bool = False


class UserCreateRequest(BaseModel):
    email: str
    password: str
    role: str = "auditor"
    display_name: str = ""


class AgentTokenRequest(BaseModel):
    label: str = ""


def _user_public(user: User) -> dict:
    return {
        "kind": "user",
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": bool(user.is_active),
        "last_login_at": user.last_login_at,
    }


@router.post("/login")
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    settings = get_settings()
    email = normalize_email(payload.email)
    if _locked(email):
        raise HTTPException(status_code=429, detail="too many failed logins; try again later")
    user = authenticate(db, email, payload.password)
    if user is None:
        locked = _record_failure(email)
        audit(
            db,
            "auth.login_failed",
            actor_type="anonymous",
            actor_id=email,
            entity_type="user",
            entity_id=email,
            request_id=request.headers.get("x-request-id"),
            commit=True,
        )
        if locked:
            raise HTTPException(status_code=429, detail="too many failed logins; try again later")
        raise HTTPException(status_code=401, detail="invalid email or password")
    _clear_failures(email)
    raw, session = create_session(
        db,
        user,
        ttl_s=settings.session_ttl_s,
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    audit(
        db,
        "auth.login",
        actor_type="human",
        actor_id=user.email,
        entity_type="user",
        entity_id=user.id,
        request_id=request.headers.get("x-request-id"),
        commit=True,
    )
    body = {
        "user": _user_public(user),
        "expires_at": session.expires_at,
        "can": {"mutate": user.role == "ceo"},
    }
    response = JSONResponse(body)
    response.set_cookie(
        key=settings.cookie_name,
        value=raw,
        max_age=settings.session_ttl_s,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,  # type: ignore[arg-type]
        path="/",
    )
    return response


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    settings = get_settings()
    principal = get_principal(request)
    cookie_raw = request.cookies.get(settings.cookie_name)
    if cookie_raw:
        from .service import resolve_session

        found = resolve_session(db, cookie_raw, touch=False)
        if found:
            _user, session = found
            revoke_session(db, session)
    if principal is not None:
        actor_type, actor_id = principal.actor()
        audit(
            db,
            "auth.logout",
            actor_type=actor_type,
            actor_id=actor_id,
            entity_type="user" if principal.is_user else "agent",
            entity_id=principal.id,
            commit=True,
        )
    response = JSONResponse({"ok": True})
    response.delete_cookie(settings.cookie_name, path="/")
    return response


@router.get("/me")
def me(request: Request) -> dict:
    principal = get_principal(request)
    if principal is None:
        raise HTTPException(status_code=401, detail="authentication required")
    return {
        **principal.public(),
        "can": {"mutate": principal.is_ceo, "read_governance": principal.is_ceo or principal.is_auditor},
    }


@router.post("/sessions/revoke-all")
def revoke_sessions(payload: RevokeSessionsRequest, request: Request, db: Session = Depends(get_db)):
    """CEO global session revocation. Keeps the current session unless asked."""
    principal = require_ceo(request)
    revoked = revoke_active_sessions(
        db,
        email=payload.email,
        except_id=None if payload.include_current else principal.session_id,
    )
    audit(
        db,
        "auth.sessions_revoked",
        actor_type="human",
        actor_id=principal.email or principal.id,
        entity_type="user" if payload.email else "system",
        entity_id=payload.email or "all",
        after={"sessions_revoked": revoked, "include_current": payload.include_current},
        commit=True,
    )
    return {"ok": True, "sessions_revoked": revoked}


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    principal = get_principal(request)
    if principal is None or not principal.is_user:
        raise HTTPException(status_code=401, detail="user session required")
    user = db.query(User).filter_by(id=principal.id).first()
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    if not verify_password(payload.old_password, user.password_hash):
        raise HTTPException(status_code=400, detail="old password is incorrect")
    try:
        set_password(db, user, payload.new_password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    revoked = revoke_all_sessions(db, user.id, except_id=principal.session_id)
    audit(
        db,
        "auth.password_changed",
        actor_type="human",
        actor_id=user.email,
        entity_type="user",
        entity_id=user.id,
        after={"sessions_revoked": revoked},
        commit=True,
    )
    return {"ok": True, "sessions_revoked": revoked}


# ---------------------------------------------------------------------------
# User administration (CEO only)
# ---------------------------------------------------------------------------


@router.get("/users")
def list_users(request: Request, db: Session = Depends(get_db)):
    require_ceo(request)
    return [_user_public(u) for u in db.query(User).order_by(User.created_at).all()]


@router.post("/users")
def add_user(payload: UserCreateRequest, request: Request, db: Session = Depends(get_db)):
    principal = require_ceo(request)
    if payload.role not in USER_ROLES:
        raise HTTPException(status_code=400, detail=f"role must be one of {USER_ROLES}")
    try:
        user = create_user(
            db,
            email=payload.email,
            password=payload.password,
            role=payload.role,
            display_name=payload.display_name,
        )
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    audit(
        db,
        "auth.user_created",
        actor_type="human",
        actor_id=principal.email or principal.id,
        entity_type="user",
        entity_id=user.id,
        after={"email": user.email, "role": user.role},
        commit=True,
    )
    return _user_public(user)


# ---------------------------------------------------------------------------
# Agent identity tokens
# ---------------------------------------------------------------------------


def _credential_public(row: AgentCredential, agent_key: Optional[str] = None) -> dict:
    return {
        "id": row.id,
        "agent_id": row.agent_id,
        "agent_key": agent_key,
        "label": row.label,
        "token_prefix": row.token_hash[:12],
        "created_at": row.created_at,
        "created_by": row.created_by,
        "last_used_at": row.last_used_at,
        "revoked_at": row.revoked_at,
    }


@router.get("/agents/credentials")
def list_agent_credentials(request: Request, db: Session = Depends(get_db)):
    require_ceo(request)
    rows = db.query(AgentCredential).order_by(AgentCredential.created_at.desc()).all()
    from ..models import Agent

    keys = {a.id: a.agent_key for a in db.query(Agent).all()}
    return [_credential_public(r, keys.get(r.agent_id)) for r in rows]


@router.post("/agents/{agent_key}/token")
def create_agent_token(
    agent_key: str,
    payload: AgentTokenRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    principal = require_ceo(request)
    agent = get_agent_by_key(db, agent_key)
    if agent is None:
        raise HTTPException(status_code=404, detail="agent not found")
    raw, row = issue_agent_token(
        db,
        agent,
        created_by=principal.email or principal.id,
        label=payload.label,
    )
    audit(
        db,
        "auth.agent_token_issued",
        actor_type="human",
        actor_id=principal.email or principal.id,
        entity_type="agent",
        entity_id=agent.id,
        after={"agent_key": agent.agent_key, "prefix": raw[:12]},
        commit=True,
    )
    return {
        "agent_key": agent.agent_key,
        "agent_id": agent.id,
        "token": raw,
        "token_prefix": raw[:12],
        "created_at": row.created_at,
        "note": "This token is shown once. Store it in the agent runtime, never in source control.",
    }


@router.delete("/agents/{agent_key}/token")
def delete_agent_token(agent_key: str, request: Request, db: Session = Depends(get_db)):
    principal = require_ceo(request)
    agent = get_agent_by_key(db, agent_key)
    if agent is None:
        raise HTTPException(status_code=404, detail="agent not found")
    revoked = revoke_agent_token(db, agent)
    audit(
        db,
        "auth.agent_token_revoked",
        actor_type="human",
        actor_id=principal.email or principal.id,
        entity_type="agent",
        entity_id=agent.id,
        after={"agent_key": agent.agent_key, "revoked": revoked},
        commit=True,
    )
    return {"ok": True, "revoked": revoked}
