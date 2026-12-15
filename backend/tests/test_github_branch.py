"""Branch selection during GitHub verification and project creation."""

from __future__ import annotations

import httpx
import pytest

from app.github import service


def _fake_github(monkeypatch):
    def fake_request(method, path, token, **kwargs):
        if path == "/repos/owner/name":
            return httpx.Response(200, json={
                "default_branch": "main",
                "full_name": "owner/name",
                "private": False,
                "html_url": "https://github.com/owner/name",
                "clone_url": "https://github.com/owner/name.git",
            })
        if path.startswith("/repos/owner/name/branches?"):
            return httpx.Response(200, json=[{"name": "main"}, {"name": "develop"}])
        if path == "/repos/owner/name/branches/develop":
            return httpx.Response(200, json={"commit": {"sha": "sha-develop"}})
        if path == "/repos/owner/name/branches/main":
            return httpx.Response(200, json={"commit": {"sha": "sha-main"}})
        if path.startswith("/repos/owner/name/git/trees/sha-develop"):
            return httpx.Response(200, json={
                "tree": [
                    {"path": "pyproject.toml", "type": "blob"},
                    {"path": "app/core.py", "type": "blob"},
                ],
                "truncated": False,
            })
        if path.startswith("/repos/owner/name/git/trees/sha-main"):
            return httpx.Response(200, json={
                "tree": [{"path": "README.md", "type": "blob"}],
                "truncated": False,
            })
        return httpx.Response(404, json={"message": "not found"})

    monkeypatch.setattr(service, "_request", fake_request)
    monkeypatch.setattr(service, "get_github_token", lambda: None)


def test_verify_repository_selects_branch(monkeypatch):
    _fake_github(monkeypatch)
    meta = service.verify_repository("https://github.com/owner/name", branch="develop")
    assert meta["default_branch"] == "main"
    assert meta["selected_branch"] == "develop"
    assert meta["branch"] == "develop"
    assert meta["branches"] == ["main", "develop"]
    assert "python" in meta["detected_signals"]["frameworks"]
    assert meta["file_count"] == 2


def test_verify_repository_defaults_to_default_branch(monkeypatch):
    _fake_github(monkeypatch)
    meta = service.verify_repository("https://github.com/owner/name")
    assert meta["selected_branch"] == "main"
    assert meta["file_count"] == 1


def test_verify_repository_unknown_branch(monkeypatch):
    _fake_github(monkeypatch)
    with pytest.raises(service.GitHubError):
        service.verify_repository("https://github.com/owner/name", branch="does-not-exist")


def test_verify_repository_passes_project_token_to_branch_lookup(monkeypatch):
    seen = {}

    def fake_request(method, path, token, **kwargs):
        if path == "/repos/owner/name":
            return httpx.Response(200, json={"default_branch": "main"})
        if path == "/repos/owner/name/branches/main":
            return httpx.Response(200, json={"commit": {"sha": "sha-main"}})
        if path.startswith("/repos/owner/name/git/trees/sha-main"):
            return httpx.Response(200, json={"tree": [], "truncated": False})
        if path.startswith("/repos/owner/name/contents?ref=main"):
            return httpx.Response(200, json=[
                {"path": "README.md", "type": "file"},
            ])
        raise AssertionError(path)

    def fake_branches(repo_url, limit=300, token=None):
        seen["token"] = token
        return ["main"]

    monkeypatch.setattr(service, "_request", fake_request)
    monkeypatch.setattr(service, "list_repository_branches", fake_branches)
    service.verify_repository(
        "https://github.com/owner/name",
        token="project-specific-token",
    )
    assert seen["token"] == "project-specific-token"


def test_verify_endpoint_passes_branch(client, monkeypatch):
    import app.intake.router as intake_router

    seen = {}

    def fake_verify(url, branch=None, token=None):
        seen["url"] = url
        seen["branch"] = branch
        return {"repository_url": url, "default_branch": "main", "selected_branch": branch or "main",
                "branches": ["main", "develop"], "access_status": "verified"}

    monkeypatch.setattr(intake_router, "verify_repository", fake_verify)
    r = client.post("/api/github/verify", json={
        "repository_url": "https://github.com/owner/name", "branch": "develop"})
    assert r.status_code == 200, r.text
    assert seen["branch"] == "develop"
    assert r.json()["repository"]["selected_branch"] == "develop"


def test_create_project_persists_selected_branch(client, tmp_root, monkeypatch):
    import app.projects.router as router

    calls = {}

    def fake_verify(url, branch=None, token=None):
        calls["verify"] = (url, branch)
        return {
            "repository_url": "https://github.com/owner/name",
            "repository_owner": "owner",
            "repository_name": "name",
            "default_branch": "main",
            "selected_branch": branch or "main",
            "full_name": "owner/name",
            "visibility": "public",
        }

    def fake_checkout(workspace, url, default_branch=None, token=None):
        calls["checkout"] = (str(workspace), url, default_branch)
        return workspace / "repo"

    monkeypatch.setattr(router, "verify_repository", fake_verify)
    monkeypatch.setattr(router, "ensure_repo_checkout", fake_checkout)

    r = client.post("/api/projects", json={
        "name": "Branch Select Project",
        "target_directory": str(tmp_root / "branch-target"),
        "github_repo_url": "https://github.com/owner/name",
        "github_verified": True,
        "github_branch": "develop",
    })
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["github_working_branch"] == "develop"
    assert body["github_default_branch"] == "main"
    assert calls["verify"] == ("https://github.com/owner/name", "develop")
    assert calls["checkout"][2] == "develop"
