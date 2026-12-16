"""User accounts, sessions and agent credentials."""

from __future__ import annotations

import logging
import os
import secrets
from typing import Optional

from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Agent, AgentCredential, AuthSession, User, new_id, now_ms
from .security import (
    hash_password,
    hash_token,
    new_agent_token,
    new_session_token,
    verify_password,
)

log = logging.getLogger("orchestrator.auth")

# Hash a throwaway value once so unknown-account logins cost the same scrypt
# work as real ones (mitigates user enumeration through timing).
_DUMMY_PASSWORD_HASH = hash_password("not-a-real-password")


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def get_user_by_email(db: Session, email: str) -> Optional[User]:
    return db.query(User).filter(User.email == normalize_email(email)).first()


def get_user(db: Session, user_id: str) -> Optional[User]:
    return db.query(User).filter_by(id=user_id).first()


def create_user(
    db: Session,
    *,
    email: str,
    password: str,
    role: str = "ceo",
    display_name: str = "",
) -> User:
    from ..models import USER_ROLES

    email = normalize_email(email)
    if role not in USER_ROLES:
        raise ValueError(f"role must be one of {USER_ROLES}")
    if get_user_by_email(db, email) is not None:
        raise ValueError(f"user already exists: {email}")
    user = User(
        id=new_id("usr"),
        email=email,
        display_name=display_name or email.split("@")[0],
        password_hash=hash_password(password),
        role=role,
        is_active=1,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def set_password(db: Session, user: User, password: str) -> None:
    user.password_hash = hash_password(password)
    user.updated_at = now_ms()
    db.commit()


def authenticate(db: Session, email: str, password: str) -> Optional[User]:
    user = get_user_by_email(db, email)
    if user is None or not user.is_active:
        # Keep the timing cost similar for unknown accounts.
        verify_password(password, _DUMMY_PASSWORD_HASH)
        return None
    if not verify_password(password, user.password_hash):
        return None
    user.last_login_at = now_ms()
    db.commit()
    return user


def _write_bootstrap_password(path, password: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "Initial CEO password (delete this file after saving the password):\n"
        f"{password}\n",
        encoding="utf-8",
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def seed_ceo(db: Session, settings: Settings) -> dict:
    """Create the initial CEO once. Never overwrites an existing password."""
    email = normalize_email(settings.ceo_email)
    existing = get_user_by_email(db, email)
    if existing is not None:
        if existing.role != "ceo":
            log.warning(
                "bootstrap CEO email %s belongs to role %s; leaving it unchanged",
                email,
                existing.role,
            )
        return {"created": False, "email": email, "password_file": None}

    password = settings.ceo_password or secrets.token_urlsafe(24)
    user = User(
        id=new_id("usr"),
        email=email,
        display_name="Chief Executive Officer",
        password_hash=hash_password(password),
        role="ceo",
        is_active=1,
    )
    db.add(user)
    db.commit()

    password_file = None
    if not settings.ceo_password:
        _write_bootstrap_password(settings.bootstrap_password_file, password)
        password_file = str(settings.bootstrap_password_file)
        log.warning(
            "bootstrap CEO created (%s). Initial password written to %s — change it on first login.",
            email,
            password_file,
        )
    else:
        log.info("bootstrap CEO created from ORCH_CEO_PASSWORD env")
    return {"created": True, "email": email, "password_file": password_file}


def create_session(
    db: Session,
    user: User,
    *,
    ttl_s: int,
    ip: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> tuple[str, AuthSession]:
    raw = new_session_token()
    now = now_ms()
    row = AuthSession(
        id=new_id("ses"),
        user_id=user.id,
        token_hash=hash_token(raw),
        created_at=now,
        last_seen_at=now,
        expires_at=now + ttl_s * 1000,
        ip=(ip or "")[:80] or None,
        user_agent=(user_agent or "")[:300] or None,
    )
    db.add(row)
    db.commit()
    return raw, row


def resolve_session(
    db: Session, raw_token: str, *, touch: bool = True
) -> Optional[tuple[User, AuthSession]]:
    if not raw_token:
        return None
    row = db.query(AuthSession).filter_by(token_hash=hash_token(raw_token)).first()
    if row is None or row.revoked_at is not None:
        return None
    now = now_ms()
    if row.expires_at <= now:
        return None
    user = get_user(db, row.user_id)
    if user is None or not user.is_active:
        return None
    if touch and (row.last_seen_at is None or now - row.last_seen_at > 300_000):
        row.last_seen_at = now
        db.commit()
    return user, row


def revoke_session(db: Session, session_row: AuthSession) -> None:
    if session_row.revoked_at is None:
        session_row.revoked_at = now_ms()
        db.commit()


def revoke_all_sessions(db: Session, user_id: str, *, except_id: str | None = None) -> int:
    q = db.query(AuthSession).filter(
        AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None)
    )
    if except_id:
        q = q.filter(AuthSession.id != except_id)
    now = now_ms()
    count = 0
    for row in q.all():
        row.revoked_at = now
        count += 1
    if count:
        db.commit()
    return count


def revoke_active_sessions(
    db: Session, *, email: Optional[str] = None, except_id: Optional[str] = None
) -> int:
    """Revoke active sessions for one user or for every user."""
    query = db.query(AuthSession).filter(AuthSession.revoked_at.is_(None))
    if email is not None:
        user = get_user_by_email(db, email)
        if user is None:
            return 0
        query = query.filter(AuthSession.user_id == user.id)
    if except_id:
        query = query.filter(AuthSession.id != except_id)
    now = now_ms()
    count = 0
    for row in query.all():
        row.revoked_at = now
        count += 1
    if count:
        db.commit()
    return count


def get_agent_by_key(db: Session, agent_key: str) -> Optional[Agent]:
    return db.query(Agent).filter_by(agent_key=agent_key).first()


def issue_agent_token(
    db: Session, agent: Agent, *, created_by: str, label: str = ""
) -> tuple[str, AgentCredential]:
    """Rotate an agent's credential; the previous token stops working."""
    now = now_ms()
    row = db.query(AgentCredential).filter_by(agent_id=agent.id).first()
    raw = new_agent_token()
    if row is None:
        row = AgentCredential(
            id=new_id("cred"),
            agent_id=agent.id,
            token_hash=hash_token(raw),
            label=label[:120],
            created_at=now,
            created_by=created_by,
            last_used_at=None,
            revoked_at=None,
        )
        db.add(row)
    else:
        row.token_hash = hash_token(raw)
        row.label = label[:120]
        row.created_at = now
        row.created_by = created_by
        row.last_used_at = None
        row.revoked_at = None
    db.commit()
    db.refresh(row)
    return raw, row


def revoke_agent_token(db: Session, agent: Agent) -> bool:
    row = db.query(AgentCredential).filter_by(agent_id=agent.id).first()
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = now_ms()
    db.commit()
    return True


def resolve_agent_token(
    db: Session, raw_token: str, *, touch: bool = True
) -> Optional[tuple[Agent, AgentCredential]]:
    if not raw_token:
        return None
    row = db.query(AgentCredential).filter_by(token_hash=hash_token(raw_token)).first()
    if row is None or row.revoked_at is not None:
        return None
    agent = db.query(Agent).filter_by(id=row.agent_id).first()
    if agent is None:
        return None
    if touch:
        now = now_ms()
        if row.last_used_at is None or now - row.last_used_at > 300_000:
            row.last_used_at = now
            db.commit()
    return agent, row
