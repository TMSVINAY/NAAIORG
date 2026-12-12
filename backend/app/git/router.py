from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth.deps import require_ceo, require_ceo_or_auditor, require_authenticated
from ..db import get_db
from ..github.service import (
    GitHubError,
    ensure_repo_checkout,
    get_repo_activity,
    list_branches,
    switch_branch,
    fetch_branches,
    create_branch,
    working_tree_status,
    latest_commit,
    current_branch,
    resolve_git_token,
)
from ..governance.secrets import _encrypt, _decrypt
from ..models import Project, GitCredential, GitHubActivity, now_ms, new_id
from ..orchestrator.stages import STAGES

router = APIRouter(prefix="/api/git", tags=["git"])


# ---------- Git credentials ----------

class GitCredentialIn(BaseModel):
    name: Optional[str] = None
    provider: Optional[str] = None
    auth_method: Optional[str] = None
    username: Optional[str] = None
    repository_url: Optional[str] = None
    token: Optional[str] = None
    ssh_key: Optional[str] = None
    git_name: Optional[str] = None
    git_email: Optional[str] = None
    project_ids: Optional[list[str]] = None
    is_default: Optional[bool] = None


def _cred_meta(row: GitCredential) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "provider": row.provider,
        "auth_method": row.auth_method,
        "username": row.username,
        "repository_url": row.repository_url,
        "git_name": row.git_name,
        "git_email": row.git_email,
        "project_ids": row.project_ids or [],
        "is_default": bool(row.is_default),
        "connection_status": row.connection_status,
        "last_tested_at": row.last_tested_at,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "has_token": bool(row.token_ciphertext),
        "has_ssh_key": bool(row.ssh_key_ciphertext),
    }


@router.get("/credentials")
def list_credentials(db: Session = Depends(get_db), principal=Depends(require_ceo_or_auditor)):
    rows = db.query(GitCredential).filter(GitCredential.revoked_at.is_(None)).order_by(GitCredential.created_at.desc()).all()
    return [_cred_meta(r) for r in rows]


@router.post("/credentials", status_code=201)
def create_credential(payload: GitCredentialIn, db: Session = Depends(get_db), principal=Depends(require_ceo)):
    if not payload.name or not payload.name.strip():
        raise HTTPException(400, "name is required")
    row = GitCredential(
        id=new_id("gcr"),
        name=payload.name.strip(),
        provider=payload.provider or "github",
        auth_method=payload.auth_method or "https_token",
        username=payload.username,
        repository_url=payload.repository_url,
        token_ciphertext=_encrypt(payload.token) if payload.token else None,
        ssh_key_ciphertext=_encrypt(payload.ssh_key) if payload.ssh_key else None,
        git_name=payload.git_name,
        git_email=payload.git_email,
        project_ids=payload.project_ids or [],
        is_default=bool(payload.is_default),
        created_by=principal.email or principal.id,
    )
    if payload.is_default:
        db.query(GitCredential).update({GitCredential.is_default: False})
    db.add(row)
    db.commit()
    db.refresh(row)
    return _cred_meta(row)


@router.patch("/credentials/{cred_id}")
def update_credential(cred_id: str, payload: GitCredentialIn, db: Session = Depends(get_db), principal=Depends(require_ceo)):
    row = db.query(GitCredential).filter_by(id=cred_id).first()
    if not row:
        raise HTTPException(404, "credential not found")
    if payload.name is not None:
        if not payload.name.strip():
            raise HTTPException(400, "name cannot be empty")
        row.name = payload.name.strip()
    if payload.provider is not None:
        row.provider = payload.provider or row.provider
    if payload.auth_method is not None:
        row.auth_method = payload.auth_method or row.auth_method
    if payload.username is not None:
        row.username = payload.username
    if payload.repository_url is not None:
        row.repository_url = payload.repository_url
    if payload.token:
        row.token_ciphertext = _encrypt(payload.token)
    if payload.ssh_key:
        row.ssh_key_ciphertext = _encrypt(payload.ssh_key)
    if payload.git_name is not None:
        row.git_name = payload.git_name
    if payload.git_email is not None:
        row.git_email = payload.git_email
    if payload.project_ids is not None:
        row.project_ids = payload.project_ids
    if payload.is_default is not None:
        if payload.is_default:
            db.query(GitCredential).update({GitCredential.is_default: False})
        row.is_default = bool(payload.is_default)
    db.commit()
    db.refresh(row)
    return _cred_meta(row)


@router.delete("/credentials/{cred_id}")
def delete_credential(cred_id: str, db: Session = Depends(get_db), principal=Depends(require_ceo)):
    row = db.query(GitCredential).filter_by(id=cred_id).first()
    if not row:
        raise HTTPException(404, "credential not found")
    row.revoked_at = now_ms()
    db.commit()
    return {"deleted": True, "id": cred_id}


@router.post("/credentials/{cred_id}/test")
def test_credential(cred_id: str, db: Session = Depends(get_db), principal=Depends(require_ceo)):
    row = db.query(GitCredential).filter_by(id=cred_id).first()
    if not row:
        raise HTTPException(404, "credential not found")
    # Test using token against repository if provided
    token = None
    try:
        if row.token_ciphertext:
            token = _decrypt(row.token_ciphertext)
    except Exception:
        token = None
    status = "unknown"
    detail = None
    try:
        if row.repository_url:
            from ..github.service import verify_repository, parse_repo_url
            # temporarily set env token? verify_repository uses get_github_token (env/secrets). 
            # We'll call a direct check via httpx using token.
            import httpx
            ref = parse_repo_url(row.repository_url)
            headers = {"Accept": "application/vnd.github+json", "User-Agent": "opencode-automate"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            with httpx.Client(timeout=15.0) as c:
                r = c.get(f"https://api.github.com/repos/{ref.owner}/{ref.name}", headers=headers)
            if r.status_code == 200:
                status = "verified"
            elif r.status_code == 401:
                status = "auth_failed"
            elif r.status_code == 404:
                status = "not_found_or_no_access"
            else:
                status = f"error_{r.status_code}"
        else:
            status = "no_repository_url"
    except Exception as e:
        status = "error"
        detail = str(e)[:200]
    row.connection_status = status
    row.last_tested_at = now_ms()
    db.commit()
    return {"status": status, "detail": detail}


# ---------- Project branch management ----------

def _project_repo_dir(db: Session, project_id: str) -> Path:
    p = db.query(Project).filter_by(id=project_id).first()
    if not p:
        raise HTTPException(404, "project not found")
    if not p.workspace_path:
        raise HTTPException(400, "project has no workspace")
    repo_dir = Path(p.workspace_path) / "repo"
    token = resolve_git_token(db, p)
    if not (repo_dir / ".git").exists():
        # try ensure checkout if repo url present
        if p.github_repo_url:
            try:
                ensure_repo_checkout(Path(p.workspace_path), p.github_repo_url, p.github_default_branch, token=token)
            except GitHubError as e:
                raise HTTPException(400, str(e))
        else:
            raise HTTPException(400, "no git repository connected")
    return repo_dir, p, token


@router.get("/projects/{project_id}/branches")
def get_branches(project_id: str, db: Session = Depends(get_db), principal=Depends(require_authenticated)):
    repo_dir, p, token = _project_repo_dir(db, project_id)
    data = list_branches(repo_dir, token=token)
    data["repository_url"] = p.github_repo_url
    data["repository_name"] = p.github_repo_name
    data["project_working_branch"] = p.github_working_branch
    return data


@router.post("/projects/{project_id}/branches/fetch")
def fetch_project_branches(project_id: str, db: Session = Depends(get_db), principal=Depends(require_authenticated)):
    repo_dir, p, token = _project_repo_dir(db, project_id)
    try:
        data = fetch_branches(repo_dir, token=token)
    except GitHubError as e:
        raise HTTPException(400, str(e))
    return data


@router.post("/projects/{project_id}/branches/switch")
def switch_project_branch(project_id: str, payload: dict, db: Session = Depends(get_db), principal=Depends(require_ceo)):
    branch = (payload or {}).get("branch")
    if not branch:
        raise HTTPException(400, "branch required")
    repo_dir, p, token = _project_repo_dir(db, project_id)
    _guard_not_active_phase(db, p)
    # A force flag never overwrites uncommitted user changes.
    st = working_tree_status(repo_dir, token=token)
    if not st["clean"]:
        raise HTTPException(409, "uncommitted changes present; commit or discard them yourself before switching branches")
    try:
        res = switch_branch(repo_dir, branch, create=False, token=token)
    except GitHubError as e:
        raise HTTPException(400, str(e))
    p.github_working_branch = res.get("branch") or branch
    db.commit()
    return res


@router.post("/projects/{project_id}/branches/create")
def create_project_branch(project_id: str, payload: dict, db: Session = Depends(get_db), principal=Depends(require_ceo)):
    branch = (payload or {}).get("branch")
    base = (payload or {}).get("base")
    if not branch:
        raise HTTPException(400, "branch required")
    repo_dir, p, token = _project_repo_dir(db, project_id)
    _guard_not_active_phase(db, p)
    st = working_tree_status(repo_dir, token=token)
    if not st["clean"]:
        raise HTTPException(409, "uncommitted changes present; commit or discard them yourself before creating a branch")
    try:
        res = create_branch(repo_dir, branch, base=base, token=token)
    except GitHubError as e:
        raise HTTPException(400, str(e))
    p.github_working_branch = branch
    db.commit()
    return res


def _guard_not_active_phase(db: Session, project: Project) -> None:
    """Block branch moves while a manually started phase pins the checkout."""
    started = (db.query(GitHubActivity)
               .filter_by(project_id=project.id, event_type="phase.started", event_status="ok")
               .order_by(GitHubActivity.created_at.desc()).first())
    if started is None:
        return
    completed = (db.query(GitHubActivity)
                 .filter_by(project_id=project.id, event_type="phase.completed", event_status="ok")
                 .order_by(GitHubActivity.created_at.desc()).first())
    if completed is None or started.created_at > completed.created_at:
        raise HTTPException(409, "A phase is active; its pinned snapshot cannot be moved. "
                                 "Complete the phase before switching or creating branches.")


@router.get("/projects/{project_id}/status")
def project_git_status(project_id: str, db: Session = Depends(get_db), principal=Depends(require_authenticated)):
    repo_dir, p, token = _project_repo_dir(db, project_id)
    st = working_tree_status(repo_dir, token=token)
    commit = latest_commit(repo_dir, token=token)
    return {
        "repository_url": p.github_repo_url,
        "provider": "github",
        "current_branch": current_branch(repo_dir),
        "default_branch": p.github_default_branch,
        "working_branch": p.github_working_branch,
        "connection_status": p.github_connection_status,
        "latest_commit": commit,
        "status": st,
    }
