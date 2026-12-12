"""Requirement intake: directory browsing + GitHub repository sync.

GitHub is the single source of truth for project documentation.
Agents discover requirements, phase documents and UI references directly
from the configured repository at the pinned commit.
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..activity import emit
from ..audit.service import audit
from ..db import get_db
from ..github.discovery import discover_repository_structure, generate_agent_context_packet
from ..github.service import GitHubError, working_tree_status, ensure_repo_checkout, get_repo_activity, verify_repository, resolve_git_token
from ..models import GitHubActivity, Project, Requirement, RequirementCoverage, now_ms
from ..projects.actions import can_pause_project, can_resume_project
from .workspace import allowed_roots, is_within

router = APIRouter(tags=["intake"])


class RepoVerifyRequest(BaseModel):
    repository_url: str
    branch: str | None = None


# ---------------------------------------------------------------------------
# GitHub repository verification
# ---------------------------------------------------------------------------

@router.post("/api/github/verify")
def verify_repo(payload: RepoVerifyRequest, db: Session = Depends(get_db)):
    try:
        meta = verify_repository(payload.repository_url, branch=payload.branch)
    except GitHubError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True, "repository": meta}


@router.post("/api/projects/{project_id}/github/sync")
def sync_project_repo(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if not project.github_repo_url:
        raise HTTPException(400, "Project has no connected GitHub repository.")
    # Snapshot protection: never move the checkout under an active phase.
    active = (db.query(GitHubActivity)
              .filter_by(project_id=project.id, event_type="phase.started", event_status="ok")
              .order_by(GitHubActivity.created_at.desc()).first())
    completed = (db.query(GitHubActivity)
                 .filter_by(project_id=project.id, event_type="phase.completed", event_status="ok")
                 .order_by(GitHubActivity.created_at.desc()).first())
    if active is not None and (completed is None or active.created_at > completed.created_at):
        raise HTTPException(409, "A phase is active; repository synchronization cannot move "
                                 "its pinned snapshot. Complete the phase first.")
    try:
        token = resolve_git_token(db, project)
        branch = project.github_working_branch or project.github_default_branch
        meta = verify_repository(project.github_repo_url, branch=branch, token=token)
        ws = Path(project.workspace_path) if project.workspace_path else None
        if ws:
            ensure_repo_checkout(ws, project.github_repo_url, branch, token=token)
        live = get_repo_activity(project.github_repo_url, token=token)
    except GitHubError as e:
        db.add(GitHubActivity(project_id=project.id, event_type="repository.sync_failed",
                              event_status="error", details={"error": str(e)[:300]}))
        db.commit()
        raise HTTPException(400, str(e)) from e
    project.github_connection_status = "verified"
    project.github_default_branch = meta.get("default_branch") or project.github_default_branch
    project.github_last_sync_at = now_ms()
    db.add(GitHubActivity(project_id=project.id, event_type="repository.synced", event_status="ok",
                          branch_name=project.github_working_branch or project.github_default_branch,
                          commit_sha=meta.get("branch_sha"),
                          details={"commits": len(live.get("commits", [])), "pull_requests": len(live.get("pull_requests", []))}))
    db.commit()
    return {"ok": True, "repository": meta, "activity": live}


# ---------------------------------------------------------------------------
# filesystem browsing (for the directory picker)
# ---------------------------------------------------------------------------

@router.get("/api/fs/dirs")
def list_dirs(path: str | None = None):
    """Directory listing restricted to allowed roots (architecture-v2 A§3/A§4)."""
    roots = [str(r) for r in allowed_roots()]
    if path is None or path.strip() == "":
        return {"roots": roots, "current": None, "parent": None, "dirs": roots}
    p = Path(path.strip()).expanduser()
    try:
        p = p.resolve()
    except OSError as e:
        raise HTTPException(400, f"cannot resolve path: {e}") from e
    if not any(is_within(r, p) for r in allowed_roots()):
        raise HTTPException(403, f"path '{p}' is outside allowed roots")
    if not p.exists() or not p.is_dir():
        raise HTTPException(404, f"directory not found: {p}")
    try:
        dirs = sorted(
            [str(c) for c in p.iterdir() if c.is_dir() and not c.name.startswith(".")],
            key=lambda s: s.lower(),
        )
    except OSError as e:
        raise HTTPException(500, f"cannot list directory: {e}") from e
    parent = str(p.parent) if any(is_within(r, p.parent) for r in allowed_roots()) else None
    return {"roots": roots, "current": str(p), "parent": parent, "dirs": dirs}


# ---------------------------------------------------------------------------
# requirements / coverage (extracted from repository docs during analysis)
# ---------------------------------------------------------------------------

@router.get("/api/projects/{project_id}/requirements")
def list_requirements(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    rows = db.query(Requirement).filter_by(project_id=project_id).order_by(Requirement.req_key).all()
    cov_by_req = {}
    for c in db.query(RequirementCoverage).filter_by(project_id=project_id).all():
        cov_by_req.setdefault(c.requirement_id, []).append(c)
    out = []
    for r in rows:
        covs = cov_by_req.get(r.id, [])
        out.append({
            "id": r.id, "req_key": r.req_key, "title": r.title,
            "description": r.description, "category": r.category,
            "priority": r.priority, "acceptance_criteria": r.acceptance_criteria or [],
            "source": r.source, "status": r.status,
            "coverage": [{
                "id": c.id, "task_id": c.task_id, "deliverable_id": c.deliverable_id,
                "status": c.status, "evidence": c.evidence,
            } for c in covs],
        })
    return {"project_id": project_id, "count": len(out), "requirements": out}


@router.get("/api/projects/{project_id}/requirements/coverage")
def requirement_coverage(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    reqs = db.query(Requirement).filter_by(project_id=project_id).all()
    covs = db.query(RequirementCoverage).filter_by(project_id=project_id).all()
    by_status: dict[str, int] = {}
    for c in covs:
        by_status[c.status] = by_status.get(c.status, 0) + 1
    covered = sum(1 for c in covs if c.status in ("covered", "verified"))
    return {
        "project_id": project_id,
        "total_requirements": len(reqs),
        "total_coverage_links": len(covs),
        "covered": covered,
        "coverage_pct": (round(100 * covered / len(reqs), 1) if reqs else 0.0),
        "by_status": by_status,
    }


# ---------------------------------------------------------------------------
# submit — onboarding only. Verifies the repository, synchronises the safe
# checkout, discovers documentation and records the branch commit SHA.
# It NEVER changes project status and NEVER creates executable tasks:
# development starts only when the user explicitly starts phase 1.
# ---------------------------------------------------------------------------

@router.post("/api/projects/{project_id}/submit")
def submit_requirements(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if project.status not in ("awaiting_requirements", "draft"):
        raise HTTPException(409, f"project already submitted (status={project.status})")
    ws = Path(project.workspace_path) if project.workspace_path else None
    if not ws:
        raise HTTPException(409, "project has no workspace")
    if not project.github_repo_url:
        raise HTTPException(400, "Connect a GitHub repository before submitting.")

    branch = project.github_working_branch or project.github_default_branch
    try:
        token = resolve_git_token(db, project) or resolve_git_token(db)
        meta = verify_repository(project.github_repo_url, branch=branch, token=token)
        ensure_repo_checkout(ws, project.github_repo_url, branch, token=token)
        sha = meta.get("branch_sha")
    except GitHubError as e:
        db.add(GitHubActivity(project_id=project.id, event_type="repository.clone_failed",
                              event_status="error", branch_name=branch,
                              details={"error": str(e)[:300]}))
        db.commit()
        raise HTTPException(400, str(e)) from e

    repo_dir = ws / "repo"
    discovery = discover_repository_structure(repo_dir) if repo_dir.is_dir() else {"error": "repository checkout not found"}
    status_now = working_tree_status(repo_dir) if (repo_dir / ".git").exists() else {"clean": True, "changes": []}
    doc_paths = sorted(
        e["path"] for entries in (discovery.get("files_by_category") or {}).values() for e in entries
        if e.get("category") in ("requirement", "technical-design", "ui-reference", "general")
    )
    db.add(GitHubActivity(project_id=project.id, event_type="repository.onboarded",
                          event_status="ok", branch_name=branch, commit_sha=sha,
                          details={"workspace": str(repo_dir), "branch": branch,
                                   "commit_sha": sha,
                                   "document_paths": doc_paths,
                                   "total_files": discovery.get("total_files", 0),
                                   "working_tree_clean": bool(status_now.get("clean"))}))
    db.commit()
    emit(db, "repository.onboarded",
         f"Repository onboarded for project {project.name} (no phase started)",
         project_id=project.id,
         payload={"tasks_created": 0, "branch": branch, "commit_sha": sha,
                  "status": project.status},
         commit=True)
    audit(db, "repository.onboarded", entity_type="project", entity_id=project.id, commit=True,
          after={"branch": branch, "commit_sha": sha, "documents": len(doc_paths)})
    return {"project_id": project.id, "status": project.status,
            "tasks_created": 0, "branch": branch, "commit_sha": sha,
            "discovery": {"total_files": discovery.get("total_files", 0),
                          "top_level_dirs": discovery.get("top_level_dirs", []),
                          "files_by_category": discovery.get("files_by_category", {})},
            "phase_started": False}


@router.get("/api/projects/{project_id}/ui-references")
def list_ui_references(project_id: str, db: Session = Depends(get_db)):
    """UI reference images discovered in the repository (docs/, root, design/)."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project or not project.workspace_path:
        raise HTTPException(404, "project not found")
    from .ui_references import reference_payload
    return reference_payload(Path(project.workspace_path))


@router.get("/api/projects/{project_id}/agent-context")
def agent_context(project_id: str, phase_number: int = 1, db: Session = Depends(get_db)):
    """Generate a commit-pinned agent context packet for the given phase.

    Inspects the cloned repository and returns relevant files, technical
    design references, UI images and dependency notes for the assigned phase.
    The packet is cached by commit SHA and invalidated when the branch
    advances.
    """
    project = db.query(Project).filter_by(id=project_id).first()
    if not project or not project.workspace_path:
        raise HTTPException(404, "project not found")
    ws = Path(project.workspace_path)
    # The repo checkout lives at workspace/repo
    repo_path = ws / "repo" if (ws / "repo").is_dir() else ws
    # Active-phase snapshot protection: if a phase was manually started, its
    # packet always uses the SHA pinned at start — never the current HEAD.
    pinned = (db.query(GitHubActivity)
              .filter_by(project_id=project.id, event_type="phase.started", event_status="ok")
              .order_by(GitHubActivity.created_at.desc()).first())
    completed = (db.query(GitHubActivity)
                 .filter_by(project_id=project.id, event_type="phase.completed", event_status="ok")
                 .order_by(GitHubActivity.created_at.desc()).first())
    phase_active = pinned is not None and (completed is None or pinned.created_at > completed.created_at)
    if phase_active:
        packet = generate_agent_context_packet(
            repo_path, phase_number, commit_sha=pinned.commit_sha)
    else:
        from ..github.discovery import refresh_context_if_stale
        last_sha = (
            db.query(GitHubActivity.commit_sha)
            .filter_by(project_id=project.id)
            .order_by(GitHubActivity.created_at.desc())
            .limit(1)
            .scalar()
        )
        packet, new_sha = refresh_context_if_stale(repo_path, last_sha, phase_number)
        if packet is None:
            packet = generate_agent_context_packet(repo_path, phase_number, commit_sha=new_sha)
    return {
        "project_id": project.id,
        "phase_number": phase_number,
        "commit_sha": packet.get("commit_sha"),
        "files": {
            "phase_files": [f["path"] for f in packet.get("files", {}).get("phase_files", [])],
            "technical_design": [f["path"] for f in packet.get("files", {}).get("technical_design", [])],
            "ui_references": [f["path"] for f in packet.get("files", {}).get("ui_references", [])],
            "code_scaffolds": [f["path"] for f in packet.get("files", {}).get("code_scaffolds", [])],
        },
        "dependencies": packet.get("dependencies", {}),
        "metadata": packet.get("metadata", {}),
    }


@router.post("/api/projects/{project_id}/ui-references/rescan")
def rescan_ui_references(project_id: str, db: Session = Depends(get_db)):
    """Rescan the cloned repository for reference images and refresh inventory."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project or not project.workspace_path:
        raise HTTPException(404, "project not found")
    from .ui_references import reference_payload, scan_workspace_references, sync_references
    ws = Path(project.workspace_path)
    items = scan_workspace_references(ws)
    data = sync_references(ws, items)
    emit(db, "ui.references.rescanned",
         f"UI reference scan found {len(data.get('references', []))} image(s)",
         project_id=project_id, payload={"count": len(data.get("references", []))}, commit=True)
    return reference_payload(ws)


@router.get("/api/projects/{project_id}/ui-reference-file")
def ui_reference_file(project_id: str, path: str, db: Session = Depends(get_db)):
    """Serve a reference image from the cloned repository (path validated)."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project or not project.workspace_path:
        raise HTTPException(404, "project not found")
    from .extract import IMAGE_EXTS
    ws = Path(project.workspace_path).resolve()
    target = (ws / path).resolve()
    # References live under the workspace (repo checkout or requirements/).
    if not is_within(ws, target) or target.suffix.lower() not in IMAGE_EXTS:
        raise HTTPException(403, "not a UI reference image inside the project workspace")
    if not target.is_file():
        raise HTTPException(404, "reference image not found")
    return FileResponse(target)


@router.get("/api/projects/{project_id}/document-content")
def document_content(project_id: str, path: str, db: Session = Depends(get_db)):
    """Read a text file inside the project workspace. Path traversal rejected."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project or not project.workspace_path:
        raise HTTPException(404, "project not found")
    ws = Path(project.workspace_path).resolve()
    target = (ws / path).resolve()
    if not is_within(ws, target):
        raise HTTPException(403, "path outside project workspace")
    if not target.exists() or not target.is_file():
        raise HTTPException(404, "file not found")
    if target.stat().st_size > 2 * 1024 * 1024:
        raise HTTPException(413, "file too large to preview")
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise HTTPException(500, f"cannot read file: {e}") from e
    return {"path": str(target.relative_to(ws)), "content": text}


@router.post("/api/projects/{project_id}/pause")
def pause_project(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if not can_pause_project(db, project):
        raise HTTPException(409, f"project in status '{project.status}' cannot be paused")
    if project.paused_at:
        return {"paused": True, "project_id": project_id}
    project.paused_at = now_ms()
    db.commit()
    emit(db, "project.paused", f"Project paused: {project.name}", project_id=project.id, commit=True)
    return {"paused": True, "project_id": project_id}


@router.post("/api/projects/{project_id}/resume")
def resume_project(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if not can_resume_project(project):
        raise HTTPException(409, f"project in status '{project.status}' is not paused")
    project.paused_at = None
    db.commit()
    emit(db, "project.resumed", f"Project resumed: {project.name}", project_id=project.id, commit=True)
    return {"paused": False, "project_id": project_id}


# ---------------------------------------------------------------------------
# sample requirement document (downloadable template)
# ---------------------------------------------------------------------------

SAMPLE_REQUIREMENT_MD = """# Sample Project Requirement Document

## 1. Project Overview
**Project name:** Acme Task Tracker
**Goal:** Build a simple internal web application where team members can create, assign, and track tasks.

## 2. Business Problem
The team currently tracks work in spreadsheets and chat messages. This causes missed deadlines, unclear ownership, and no single source of truth for task status.

## 3. Target Users
- **Team Member:** creates and updates their own tasks.
- **Team Lead:** assigns tasks, reviews progress, and views team workload.
- **Admin:** manages users and basic settings.

## 4. Core Features (MVP)
1. **Authentication**
   - Users can sign up, log in, and log out.
   - Roles: Admin, Team Lead, Team Member.
2. **Task Management**
   - Create task with title, description, priority, due date, assignee.
   - Task statuses: Todo, In Progress, Blocked, Done.
   - Edit, delete (with confirmation), and filter tasks.
3. **Dashboard**
   - Show counts by status, overdue tasks, and tasks due this week.
   - Team Lead sees team-wide view; Team Member sees own tasks.
4. **Comments**
   - Users can add comments to a task with timestamp and author.

## 5. Non-Functional Requirements
- **Security:** Passwords hashed; role-based access control; input validation.
- **Performance:** Main pages load within 2 seconds for normal use.
- **Usability:** Responsive UI for desktop and tablet.
- **Reliability:** Data persisted in a database; basic error handling and logging.

## 6. Constraints & Assumptions
- Initial deployment is for a single internal team (under 50 users).
- Web application only for MVP (no mobile app).
- Email notifications are out of scope for MVP.

## 7. Deliverables Expected
- Requirements/SRS summary
- Architecture/design document
- Working application (frontend + backend + database)
- Test report
- Deployment/run instructions
- User documentation

## 8. Acceptance Criteria
- A user can log in, create a task, assign it, change status, and add a comment.
- Dashboard reflects task status counts accurately.
- Unauthorized users cannot access protected pages/actions.
- Automated tests cover core task and auth flows.
- Project can be run locally using documented steps.
"""


@router.get("/api/sample-requirement")
def download_sample_requirement():
    return Response(
        content=SAMPLE_REQUIREMENT_MD,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sample-requirement.md"'},
    )
