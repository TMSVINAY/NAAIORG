"""Mutating route authorization matrix: anonymous, auditor, agent and CEO."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

# Every category requested by the route-security audit. Dummy ids are used so a
# CEO call reaches the handler and returns a normal 4xx business response, not
# an authentication failure.
MUTATING_ROUTES = [
    ("projects", "POST", "/api/projects", {}),
    ("tasks", "PATCH", "/api/tasks/missing", {"status": "backlog"}),
    ("authentication", "POST", "/api/auth/users", {}),
    ("authentication_revoke_all", "POST", "/api/auth/sessions/revoke-all", {"include_current": "not-a-bool"}),
    ("governance_settings", "PATCH", "/api/governance/settings/unknown", {"value": {}}),
    ("governance_emergency_stop", "POST", "/api/governance/emergency-stop", {}),
    ("governance_budgets", "PUT", "/api/governance/budgets", {"value": {"warn_ratio": 2}}),
    ("secrets", "POST", "/api/governance/secrets", {}),
    ("secrets_delete", "DELETE", "/api/governance/secrets/missing", None),
    ("secret_reveal", "POST", "/api/governance/secrets/missing/reveal", {}),
    ("backup_restore", "POST", "/api/governance/backups/missing/restore", {"confirm": "RESTORE"}),
    ("backup_drill", "POST", "/api/governance/backups/missing/drill", {}),
    ("git_credentials", "POST", "/api/git/credentials", {}),
    ("git_credentials_update", "PATCH", "/api/git/credentials/missing", {}),
    ("git_credentials_delete", "DELETE", "/api/git/credentials/missing", None),
    ("git_operations", "POST", "/api/git/projects/missing/branches/fetch", {}),
    ("git_branch_switch", "POST", "/api/git/projects/missing/branches/switch", {"branch": "main"}),
    ("deployment", "POST", "/api/projects/missing/deployment/action", {"action": "start"}),
    ("agent_management", "PATCH", "/api/org/agents/missing", {"status": "idle"}),
    ("project_deletion", "DELETE", "/api/projects/missing", None),
    ("phase_start", "POST", "/api/projects/missing/phases/1/start", {}),
    ("phase_complete", "POST", "/api/projects/missing/phases/1/complete", {}),
    ("tickets", "POST", "/api/tickets/missing/status", {"status": "closed"}),
    ("notifications", "POST", "/api/notifications", {}),
    ("evidence", "POST", "/api/projects/missing/evidence", {"phase_number": 1, "payload": {}}),
]


def test_mutating_route_authorization_matrix(client, anon, app):
    suffix = uuid.uuid4().hex[:8]
    auditor_email = f"matrix-auditor-{suffix}@test.local"
    auditor_password = "matrix-password-123"
    assert client.post("/api/auth/users", json={
        "email": auditor_email, "password": auditor_password, "role": "auditor",
    }).status_code == 200
    auditor = TestClient(app)
    assert auditor.post("/api/auth/login", json={
        "email": auditor_email, "password": auditor_password,
    }).status_code == 200

    token_response = client.post(
        "/api/auth/agents/chief-ai-officer/token", json={"label": f"matrix-{suffix}"}
    )
    assert token_response.status_code == 200, token_response.text
    headers = {"Authorization": f"Bearer {token_response.json()['token']}"}
    agent = TestClient(app)

    failures = []
    try:
        for name, method, path, payload in MUTATING_ROUTES:
            kwargs = {"json": payload} if payload is not None else {}
            anon_resp = anon.request(method, path, **kwargs)
            auditor_resp = auditor.request(method, path, **kwargs)
            agent_resp = agent.request(method, path, headers=headers, **kwargs)
            ceo_resp = client.request(method, path, **kwargs)
            if anon_resp.status_code != 401:
                failures.append(f"{name} anonymous: {anon_resp.status_code}, expected 401")
            if auditor_resp.status_code != 403:
                failures.append(f"{name} auditor: {auditor_resp.status_code}, expected 403")
            if agent_resp.status_code != 403:
                failures.append(f"{name} agent: {agent_resp.status_code}, expected 403")
            if ceo_resp.status_code in (401, 403):
                failures.append(f"{name} CEO: {ceo_resp.status_code}, expected authorized response")
        assert not failures, "\n".join(failures)
    finally:
        client.delete("/api/auth/agents/chief-ai-officer/token")
        auditor.post("/api/auth/logout")


def test_auditor_reads_governance_but_cannot_mutate(client, app):
    suffix = uuid.uuid4().hex[:8]
    email = f"read-auditor-{suffix}@test.local"
    password = "read-password-123"
    assert client.post("/api/auth/users", json={
        "email": email, "password": password, "role": "auditor",
    }).status_code == 200
    auditor = TestClient(app)
    try:
        assert auditor.post("/api/auth/login", json={"email": email, "password": password}).status_code == 200
        for path in ("/api/governance/state", "/api/governance/audit", "/api/governance/budgets"):
            resp = auditor.get(path)
            assert resp.status_code == 200, (path, resp.status_code, resp.text)
        assert auditor.post("/api/auth/sessions/revoke-all", json={}).status_code == 403
    finally:
        auditor.post("/api/auth/logout")
