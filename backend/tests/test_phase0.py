"""Phase 0 tests: auth/RBAC, audit chain, secrets, backups, emergency stop."""

from __future__ import annotations

import os
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app.auth import router as auth_router
from app.audit.service import audit, verify_audit_chain
from app.db import db_session
from app.governance.authority import decision_for
from app.governance import secrets as secret_service
from app.models import Approval, AuditLog, Secret

CEO_EMAIL = os.environ["ORCH_CEO_EMAIL"]
CEO_PASSWORD = os.environ["ORCH_CEO_PASSWORD"]


@pytest.fixture()
def anon(app, client):
    """Fresh, unauthenticated client; `client` guarantees app startup."""
    return TestClient(app)


def _login(c: TestClient, email: str, password: str):
    return c.post("/api/auth/login", json={"email": email, "password": password})


# ---------------------------------------------------------------------------
# Authentication and RBAC
# ---------------------------------------------------------------------------


def test_public_endpoints_and_deny_by_default(anon):
    assert anon.get("/api/health").status_code == 200
    assert anon.get("/api/meta").status_code == 200
    assert anon.get("/api/org/dashboard").status_code == 401
    assert anon.post("/api/projects", json={"name": "Nope"}).status_code == 401
    assert anon.get("/api/governance/state").status_code == 401


def test_login_me_logout_and_cookie_flags(anon):
    resp = _login(anon, CEO_EMAIL, CEO_PASSWORD)
    assert resp.status_code == 200, resp.text
    cookie = resp.headers.get("set-cookie", "").lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    body = resp.json()
    assert body["user"]["email"] == CEO_EMAIL
    assert body["user"]["role"] == "ceo"
    assert body["can"]["mutate"] is True

    me = anon.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["kind"] == "user"
    assert me.json()["email"] == CEO_EMAIL

    out = anon.post("/api/auth/logout")
    assert out.status_code == 200
    assert anon.get("/api/auth/me").status_code == 401
    assert anon.get("/api/org/dashboard").status_code == 401


def test_bad_credentials_rejected(anon):
    bad = _login(anon, CEO_EMAIL, "wrong-password-123")
    assert bad.status_code == 401
    unknown = _login(anon, f"nobody-{uuid.uuid4().hex[:8]}@test.local", "wrong-password-123")
    assert unknown.status_code == 401
    # No session was issued.
    assert anon.get("/api/auth/me").status_code == 401


def test_auditor_is_read_only(client, anon):
    email = f"auditor-{uuid.uuid4().hex[:8]}@test.local"
    password = "auditor-password-123"
    r = client.post(
        "/api/auth/users",
        json={"email": email, "password": password, "role": "auditor", "display_name": "Auditor"},
    )
    assert r.status_code == 200, r.text

    assert _login(anon, email, password).status_code == 200
    me = anon.get("/api/auth/me").json()
    assert me["role"] == "auditor"
    assert me["can"]["mutate"] is False

    # Reads are allowed, including governance reads.
    assert anon.get("/api/org/dashboard").status_code == 200
    assert anon.get("/api/governance/audit").status_code == 200
    # Mutations are refused by the central gate.
    assert anon.post("/api/projects", json={"name": "Denied"}).status_code == 403
    assert anon.post("/api/governance/emergency-stop", json={"active": True}).status_code == 403


def test_local_password_recovery_resets_and_revokes(client, anon):
    from app.cli import reset_password

    email = f"recover-{uuid.uuid4().hex[:8]}@test.local"
    created = client.post(
        "/api/auth/users",
        json={"email": email, "password": "original-password-123", "role": "auditor"},
    )
    assert created.status_code == 200, created.text

    # Sign in once so recovery has a live session to revoke.
    assert _login(anon, email, "original-password-123").status_code == 200
    result = reset_password(email, "recovered-password-456")
    assert result["sessions_revoked"] == 1
    assert result["generated"] is False

    # The recovery revokes the previous session and enforces the new password.
    assert anon.get("/api/auth/me").status_code == 401
    assert _login(anon, email, "original-password-123").status_code == 401
    assert _login(anon, email, "recovered-password-456").status_code == 200


def test_agent_token_identity_and_revocation(client, app):
    r = client.post(
        "/api/auth/agents/chief-ai-officer/token", json={"label": "pytest-agent-token"}
    )
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    assert token.startswith("agt_")
    headers = {"Authorization": f"Bearer {token}"}
    agent = TestClient(app)

    me = agent.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["kind"] == "agent"
    assert me.json()["role"] == "agent"
    assert me.json()["agent_key"] == "chief-ai-officer"

    assert agent.get("/api/org/dashboard", headers=headers).status_code == 200
    assert agent.post("/api/projects", headers=headers, json={"name": "Denied"}).status_code == 403

    revoked = client.delete("/api/auth/agents/chief-ai-officer/token")
    assert revoked.status_code == 200
    assert agent.get("/api/auth/me", headers=headers).status_code == 401


# ---------------------------------------------------------------------------
# Critical approvals
# ---------------------------------------------------------------------------


def test_development_subjects_are_ai_executive_and_safety_controls_stay_human(client):
    # Development decisions are owned by the AI executive hierarchy; only the
    # non-routine operational safety controls remain human-reserved.
    with db_session() as db:
        assert decision_for(db, "approval", "production_deploy")["decision_level"] == "ai_executive"
        assert decision_for(db, "approval", "security_exception")["decision_level"] == "ai_executive"
        assert decision_for(db, "operation", "emergency_stop")["decision_level"] == "human_ceo"
        assert decision_for(db, "operation", "backup_restore")["decision_level"] == "human_ceo"

    approval_id = f"apr_{uuid.uuid4().hex[:12]}"
    with db_session() as db:
        db.add(
            Approval(
                id=approval_id,
                kind="production_deploy",
                title="Deploy to production",
                body="Historical record only; no human gate exists.",
                status="pending",
            )
        )
        db.commit()

    decided = client.post(
        f"/api/approvals/{approval_id}/decide",
        json={"decision": "approved", "note": "CEO approved explicitly"},
    )
    assert decided.status_code == 410, decided.text
    # The historical row is preserved unchanged.
    with db_session() as db:
        row = db.query(Approval).filter_by(id=approval_id).first()
        assert row is not None and row.status == "pending"


# ---------------------------------------------------------------------------
# Tamper-evident audit chain
# ---------------------------------------------------------------------------


def test_audit_chain_detects_tampering_then_recovers_when_restored(client):
    with db_session() as db:
        row = audit(
            db,
            "test.audit_chain",
            actor_type="system",
            actor_id="pytest",
            entity_type="test",
            entity_id="audit-chain",
            after={"state": "original"},
        )
        assert row.hash and row.prev_hash
        row_id = row.id

        assert verify_audit_chain(db)["ok"] is True

        row.after = {"state": "tampered"}
        db.commit()
        broken = verify_audit_chain(db)
        assert broken["ok"] is False
        assert broken["reason"] == "record hash mismatch"
        assert broken["bad_id"] == row_id

        row.after = {"state": "original"}
        db.commit()
        assert verify_audit_chain(db)["ok"] is True

    checked = client.get("/api/governance/audit/verify")
    assert checked.status_code == 200
    assert checked.json()["ok"] is True


def test_audit_chain_survives_concurrent_appends(client):
    def append(index):
        with db_session() as db:
            audit(
                db,
                "test.concurrent_audit",
                actor_type="system",
                actor_id="pytest",
                entity_type="test",
                entity_id=str(index),
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(append, range(12)))

    with db_session() as db:
        assert verify_audit_chain(db)["ok"] is True


# ---------------------------------------------------------------------------
# Encrypted secrets
# ---------------------------------------------------------------------------


def test_encrypted_secret_round_trip_and_no_plaintext_at_rest(client):
    name = f"pytest-secret-{uuid.uuid4().hex[:8]}"
    plaintext = "super-secret-value-42"
    created = client.post(
        "/api/governance/secrets",
        json={"name": name, "value": plaintext, "description": "phase0 test"},
    )
    assert created.status_code == 200, created.text
    assert "value" not in created.json()
    assert name in {s["name"] for s in client.get("/api/governance/secrets").json()}

    with db_session() as db:
        row = db.query(Secret).filter_by(name=name).first()
        assert row is not None
        assert plaintext not in row.ciphertext
        assert row.ciphertext.startswith("v1:")

    revealed = client.post(f"/api/governance/secrets/{name}/reveal")
    assert revealed.status_code == 200, revealed.text
    assert revealed.json()["value"] == plaintext

    assert client.delete(f"/api/governance/secrets/{name}").status_code == 200
    assert client.post(f"/api/governance/secrets/{name}/reveal").status_code == 404


def test_secret_key_creation_races_to_one_key(tmp_path):
    path = tmp_path / "secrets.key"
    barrier = Barrier(2)

    def create(key):
        barrier.wait()
        return secret_service._create_key_atomic(path, key)

    keys = (bytes(range(32)), bytes(range(32, 64)))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, keys))

    assert results[0] == results[1]
    assert secret_service._read_key(path) == results[0]


def test_login_failure_cache_is_bounded_and_atomic(monkeypatch):
    monkeypatch.setattr(auth_router, "_MAX_ENTRIES", 2)
    with auth_router._FAILURES_LOCK:
        auth_router._FAILURES.clear()

    email = f"locked-{uuid.uuid4().hex[:8]}@test.local"
    for _ in range(auth_router._MAX_FAILURES):
        assert auth_router._record_failure(email) is False
    assert auth_router._record_failure(email) is True

    for suffix in ("a", "b", "c"):
        assert auth_router._record_failure(f"{suffix}@test.local") is False
    assert len(auth_router._FAILURES) == 2


# ---------------------------------------------------------------------------
# Backups, guarded restore and emergency stop
# ---------------------------------------------------------------------------


def test_backup_verify_and_offline_restore(client, tmp_path):
    # Make sure no earlier test left the stop flag on.
    client.post("/api/governance/emergency-stop", json={"active": False})

    created = client.post("/api/governance/backups", json={"label": "pytest backup"})
    assert created.status_code == 200, created.text
    backup_id = created.json()["id"]

    listed = client.get("/api/governance/backups")
    assert listed.status_code == 200
    entry = next(b for b in listed.json() if b["id"] == backup_id)
    assert entry["verified"] is True

    checked = client.get(f"/api/governance/backups/{backup_id}/verify")
    assert checked.status_code == 200
    assert checked.json()["ok"] is True

    # Live restore is destructive and must be refused unless stopped.
    denied = client.post(
        f"/api/governance/backups/{backup_id}/restore", json={"confirm": "RESTORE"}
    )
    assert denied.status_code == 409

    # Restoring to a separate file is safe and should produce a valid SQLite DB.
    from app.governance.backup import get_backup, restore_backup

    target = tmp_path / "restored.db"
    with db_session() as db:
        run = get_backup(db, backup_id)
        assert run is not None
        result = restore_backup(db, run, actor="pytest", target_path=target)
    assert result["restored"] is True
    assert target.exists()
    with sqlite3.connect(target) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"users", "auth_sessions", "audit_log", "projects"} <= tables


def test_emergency_stop_activate_and_clear(client):
    try:
        activated = client.post(
            "/api/governance/emergency-stop",
            json={"active": True, "reason": "pytest drill"},
        )
        assert activated.status_code == 200, activated.text
        assert activated.json()["emergency_stop"]["active"] is True
        state = client.get("/api/governance/state").json()
        assert state["emergency_stop"]["active"] is True
        assert state["emergency_stop"]["reason"] == "pytest drill"
    finally:
        cleared = client.post(
            "/api/governance/emergency-stop",
            json={"active": False, "reason": "pytest drill complete"},
        )
    assert cleared.status_code == 200
    assert cleared.json()["emergency_stop"]["active"] is False
