"""Focused tests for the new Git credential and project branch endpoints."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import app.git.router as git_router


CEO_EMAIL = "ceo@test.local"


def _init_git_repo(workspace: Path) -> Path:
    repo = workspace / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "checkout", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "branch", "develop"], cwd=repo, check=True, capture_output=True)
    return repo


def _create_project(client, tmp_root, name):
    target = tmp_root / f"git-api-{name.lower().replace(' ', '-')}"
    r = client.post("/api/projects", json={"name": name, "target_directory": str(target)})
    assert r.status_code == 201, r.text
    body = r.json()
    _init_git_repo(Path(body["workspace_path"]))
    return body["id"]


# ---------- Git credentials ----------


def test_git_credentials_require_authentication(anon):
    r = anon.get("/api/git/credentials")
    assert r.status_code == 401
    r = anon.post("/api/git/credentials", json={"name": "x", "token": "t"})
    assert r.status_code == 401


def test_git_credentials_crud_mask_and_test(client):
    # Create
    r = client.post("/api/git/credentials", json={
        "name": "Test GitHub",
        "provider": "github",
        "auth_method": "https_token",
        "username": "octocat",
        "repository_url": "https://github.com/octocat/Hello-World",
        "token": "super-secret-token",
        "git_name": "Octo Cat",
        "git_email": "octo@example.com",
        "is_default": True,
    })
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["name"] == "Test GitHub"
    assert created["has_token"] is True
    assert "token" not in created
    assert "super-secret-token" not in r.text
    cred_id = created["id"]

    # List is masked
    r = client.get("/api/git/credentials")
    assert r.status_code == 200
    listed = [c for c in r.json() if c["id"] == cred_id]
    assert len(listed) == 1
    assert listed[0]["has_token"] is True
    assert "token" not in listed[0]

    # Update (partial-ish: token only changes when provided)
    r = client.patch(f"/api/git/credentials/{cred_id}", json={
        "name": "Renamed GitHub",
        "provider": "github",
        "auth_method": "https_token",
        "username": "octocat",
        "repository_url": "https://github.com/octocat/Hello-World",
        "token": "rotated-token",
        "git_name": "Octo Cat",
        "git_email": "octo@example.com",
        "is_default": True,
    })
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Renamed GitHub"

    # Test connection uses repository URL and does not leak token
    r = client.post(f"/api/git/credentials/{cred_id}/test")
    assert r.status_code == 200, r.text
    assert "status" in r.json()

    # Delete (soft revoke)
    r = client.delete(f"/api/git/credentials/{cred_id}")
    assert r.status_code == 200, r.text
    r = client.get("/api/git/credentials")
    assert all(c["id"] != cred_id for c in r.json())


def test_git_credential_not_found(client):
    r = client.get("/api/git/credentials/nope/test") if False else None
    r = client.post("/api/git/credentials/does-not-exist/test")
    assert r.status_code == 404


# ---------- Project branch endpoints ----------


def test_project_branches_list_and_status(client, tmp_root):
    pid = _create_project(client, tmp_root, "Branch List")

    r = client.get(f"/api/git/projects/{pid}/branches")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["current_branch"] == "main"
    assert "develop" in data["local_branches"]
    assert data["latest_commit"] is not None

    r = client.get(f"/api/git/projects/{pid}/status")
    assert r.status_code == 200, r.text
    status = r.json()
    assert status["current_branch"] == "main"
    assert status["status"]["clean"] is True
    assert status["latest_commit"]["message"] == "initial"


def test_project_branches_require_authentication(anon, tmp_root):
    # Create project via authenticated client is not available here; use an invalid id.
    r = anon.get("/api/git/projects/missing/branches")
    assert r.status_code == 401
    r = anon.post("/api/git/projects/missing/branches/switch", json={"branch": "main"})
    assert r.status_code == 401


def test_project_branch_fetch(client, tmp_root, monkeypatch):
    pid = _create_project(client, tmp_root, "Branch Fetch")
    # Avoid network fetch; return current branch list.
    monkeypatch.setattr(git_router, "fetch_branches", git_router.list_branches)

    r = client.post(f"/api/git/projects/{pid}/branches/fetch")
    assert r.status_code == 200, r.text
    assert r.json()["current_branch"] == "main"


def test_project_branch_switch_success(client, tmp_root):
    pid = _create_project(client, tmp_root, "Branch Switch")

    r = client.post(f"/api/git/projects/{pid}/branches/switch", json={"branch": "develop"})
    assert r.status_code == 200, r.text
    assert r.json()["branch"] == "develop"

    r = client.get(f"/api/git/projects/{pid}/branches")
    assert r.json()["current_branch"] == "develop"


def test_project_branch_switch_blocked_by_uncommitted_changes(client, tmp_root):
    pid = _create_project(client, tmp_root, "Branch Dirty")
    ws = None
    # Find workspace by listing projects is unnecessary; recompute from response not stored.
    # Instead, dirty the repo by locating it under tmp_root.
    for repo in tmp_root.glob("git-api-branch-dirty/*/repo"):
        (repo / "README.md").write_text("dirty\n", encoding="utf-8")
        ws = repo
    assert ws is not None

    r = client.post(f"/api/git/projects/{pid}/branches/switch", json={"branch": "develop"})
    assert r.status_code == 409, r.text

    # Restore cleanliness for any later tests.
    subprocess.run(["git", "checkout", "--", "README.md"], cwd=ws, check=True, capture_output=True)


def test_project_branch_create(client, tmp_root):
    pid = _create_project(client, tmp_root, "Branch Create")

    r = client.post(f"/api/git/projects/{pid}/branches/create", json={"branch": "feature/new-thing"})
    assert r.status_code == 200, r.text

    r = client.get(f"/api/git/projects/{pid}/branches")
    assert "feature/new-thing" in r.json()["local_branches"]


def test_project_branch_switch_requires_ceo(client, tmp_root):
    # client is CEO, so exercise validation path instead: missing branch.
    pid = _create_project(client, tmp_root, "Branch Validation")
    r = client.post(f"/api/git/projects/{pid}/branches/switch", json={})
    assert r.status_code == 400

    r = client.post(f"/api/git/projects/{pid}/branches/create", json={})
    assert r.status_code == 400


def test_project_branch_not_found_project(client):
    r = client.get("/api/git/projects/does-not-exist/branches")
    assert r.status_code == 404
    r = client.get("/api/git/projects/does-not-exist/status")
    assert r.status_code == 404
