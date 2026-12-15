"""Mandatory Docker Compose deployment standard tests."""

from __future__ import annotations

import uuid

import pytest

from app.deployment import service
from app.models import Project


def _project(tmp_path) -> Project:
    return Project(
        id=f"prj_{uuid.uuid4().hex[:12]}", name="Deploy", slug=f"deploy-{uuid.uuid4().hex[:8]}",
        status="release_review", workspace_path=str(tmp_path),
    )


def _package(root):
    (root / "docker-compose.yml").write_text(
        "services:\n  app:\n    image: alpine\n    ports:\n      - '8080:80'\n", encoding="utf-8")
    (root / "Dockerfile").write_text("FROM alpine\n", encoding="utf-8")
    (root / ".env.example").write_text("APP_PORT=8080\n", encoding="utf-8")
    (root / "login.txt").write_text("Frontend URL: http://localhost:8080\n", encoding="utf-8")
    (root / "README.md").write_text("# Project\n", encoding="utf-8")
    (root / ".gitignore").write_text(".env\n", encoding="utf-8")
    (root / "deployment").mkdir(exist_ok=True)
    (root / "deployment" / "verification.md").write_text("Verdict: PASS\n", encoding="utf-8")


def test_readiness_requires_full_deployment_package(tmp_path):
    project = _project(tmp_path)
    missing = service.deployment_blockers(project)
    assert any("docker-compose" in item for item in missing)
    _package(tmp_path)
    assert service.deployment_blockers(project) == []


def test_verification_document_counts_as_evidence(tmp_path):
    _package(tmp_path)
    (tmp_path / "deployment" / "verification.md").unlink()
    project = _project(tmp_path)
    assert any("Deployment verified" in item for item in service.deployment_blockers(project))
    (tmp_path / "deployment" / "verification.md").write_text("Verdict: PASS\n", encoding="utf-8")
    assert service.deployment_blockers(project) == []


def test_secret_files_are_never_readable(tmp_path):
    _package(tmp_path)
    (tmp_path / ".env").write_text("SECRET=value\n", encoding="utf-8")
    (tmp_path / "deployment" / "server.key").write_text("private\n", encoding="utf-8")
    project = _project(tmp_path)
    with pytest.raises(PermissionError):
        service.read_deployment_file(project, ".env")
    with pytest.raises(PermissionError):
        service.read_deployment_file(project, "deployment/server.key")
    with pytest.raises(PermissionError):
        service.read_deployment_file(project, "../outside.txt")


def test_allow_listed_files_are_readable(tmp_path):
    _package(tmp_path)
    project = _project(tmp_path)
    result = service.read_deployment_file(project, "docker-compose.yml")
    assert "services:" in result["content"]
    login = service.read_deployment_file(project, "login.txt")
    assert "Frontend URL" in login["content"]


def test_symlink_cannot_escape_project_workspace(tmp_path):
    project_root = tmp_path / "project"
    sibling_root = tmp_path / "project2"
    project_root.mkdir()
    sibling_root.mkdir()
    (sibling_root / "login.txt").write_text("sibling secret\n", encoding="utf-8")
    try:
        (project_root / "login.txt").symlink_to(sibling_root / "login.txt")
    except OSError:
        pytest.skip("symlink creation is not available")
    project = Project(
        id=f"prj_{uuid.uuid4().hex[:12]}",
        name="Deploy",
        slug=f"deploy-{uuid.uuid4().hex[:8]}",
        status="release_review",
        workspace_path=str(project_root),
    )
    with pytest.raises(PermissionError):
        service.read_deployment_file(project, "login.txt")


def test_inspect_reports_files_and_checklist(tmp_path):
    _package(tmp_path)
    project = _project(tmp_path)
    body = service.inspect(project, db=None)  # type: ignore[arg-type]
    assert body["workspace_exists"] is True
    assert body["compose_file"] == "docker-compose.yml"
    assert any(f["path"] == "login.txt" and f["required"] for f in body["files"])
    assert all(item["ok"] for item in body["checklist"])
