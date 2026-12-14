"""Commit-pinned workspace execution with a real local Git repository.

The GitHub URL is rewritten to a local repository through a temporary Git
config, so every clone, checkout and hash below is a real Git operation. No
network access and no global Git setting is touched.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.github import service
from app.models import Agent, GitHubActivity, Project, Task, new_id
from app.orchestrator.prompts import build_task_packet

FAKE_URL = "https://github.com/test/pinned"


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    assert result.returncode == 0, (args, result.stdout, result.stderr)
    return result.stdout.strip()


def _commit(repo: Path, text: str, message: str) -> str:
    (repo / "requirement.txt").write_text(text, encoding="utf-8", newline="\n")
    _git("add", "-A", cwd=repo)
    _git("-c", "user.email=test@example.invalid", "-c", "user.name=Test",
         "commit", "-m", message, cwd=repo)
    return _git("rev-parse", "HEAD", cwd=repo)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture()
def repo_env(tmp_path, monkeypatch):
    origin = tmp_path / "origin.git"
    origin.mkdir()
    _git("init", "-b", "main", cwd=origin)
    sha_a = _commit(origin, "requirement A\n", "A")

    config = tmp_path / "gitconfig"
    config.write_text(
        f'[url "file://{origin.as_posix().replace("origin.git", "origin")}"]\n'
        f"\tinsteadOf = {FAKE_URL}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    return origin, sha_a


def test_pinned_checkout_ignores_branch_advance(repo_env, tmp_path):
    origin, sha_a = repo_env
    ws = tmp_path / "workspace-a"

    repo = service.ensure_repo_checkout(ws, FAKE_URL, "main", commit_sha=sha_a)
    assert repo == ws / "repo"
    assert _git("rev-parse", "HEAD", cwd=repo) == sha_a
    pinned_file = repo / "requirement.txt"
    assert pinned_file.read_text(encoding="utf-8") == "requirement A\n"
    pinned_hash = _sha256(pinned_file)

    # The branch advances to B.
    sha_b = _commit(origin, "requirement B\n", "B")
    assert sha_b != sha_a

    # The active phase still reads the pinned snapshot: same file, same hash.
    assert _git("rev-parse", "HEAD", cwd=repo) == sha_a
    assert pinned_file.read_text(encoding="utf-8") == "requirement A\n"
    assert _sha256(pinned_file) == pinned_hash

    # A later, manually started phase pins the newer commit.
    ws_b = tmp_path / "workspace-b"
    repo_b = service.ensure_repo_checkout(ws_b, FAKE_URL, "main", commit_sha=sha_b)
    assert _git("rev-parse", "HEAD", cwd=repo_b) == sha_b
    assert (repo_b / "requirement.txt").read_text(encoding="utf-8") == "requirement B\n"
    assert _sha256(repo_b / "requirement.txt") != pinned_hash


def test_task_packet_names_the_pinned_commit(repo_env, tmp_path):
    origin, sha_a = repo_env
    ws = tmp_path / "workspace-a"
    repo = service.ensure_repo_checkout(ws, FAKE_URL, "main", commit_sha=sha_a)

    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'pinned.db'}", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    db = factory()

    project = Project(id=new_id("prj"), name="Pinned", slug=new_id("pin"),
                      status="development", workspace_path=str(ws))
    agent = Agent(id=new_id("agt"), agent_key="backend-developer", name="BD")
    db.add_all([project, agent])
    db.commit()
    task = Task(id=new_id("tsk"), project_id=project.id, task_key="DEV-PIN",
                title="pinned work", type="development", phase="development",
                status="backlog", assigned_agent_id=agent.id,
                write_grants=["backend/**"])
    db.add(task)
    db.add(GitHubActivity(project_id=project.id, event_type="phase.started",
                          event_status="ok", branch_name="main", commit_sha=sha_a,
                          details={"phase_number": 1, "phase_key": "analysis",
                                   "commit_sha": sha_a, "branch": "main",
                                   "document_paths": ["requirement.txt"]}))
    db.commit()

    packet = build_task_packet(db, task, project, agent)
    assert f"PINNED COMMIT: {sha_a}" in packet
    assert "Repository HEAD matches the pinned commit" in packet
    assert "requirement.txt" in packet

    # If the workspace is moved to the newer commit, the packet must warn and
    # still name the pinned commit, never the newer one as the requirement.
    sha_b = _commit(origin, "requirement B\n", "B")
    _git("fetch", "origin", cwd=repo)
    _git("checkout", "--detach", sha_b, cwd=repo)
    warning_packet = build_task_packet(db, task, project, agent)
    assert f"PINNED COMMIT: {sha_a}" in warning_packet
    assert "does NOT match" in warning_packet
    assert "pinned snapshot mismatch" in warning_packet
    assert sha_b not in warning_packet
    db.close()
