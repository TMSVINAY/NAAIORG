"""Project management router (extended per architecture-v2 A4)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..activity import emit
from ..audit.service import audit
from ..db import get_db
from ..decisions.service import list_decisions, public as decision_public
from ..intake.workspace import (
    create_workspace,
    slugify,
    validate_target_directory,
)
from ..github.service import GitHubError, ensure_repo_checkout, get_repo_activity, parse_repo_url, verify_repository, resolve_git_token
from ..models import (
    ActivityEvent,
    Agent,
    AgentQuestion,
    Approval,
    Communication,
    Decision,
    Defect,
    GitHubActivity,
    Project,
    ProjectDocument,
    ProjectPhase,
    PostDeploymentReview,
    Task,
    TaskDependency,
    TaskDeliverable,
    TaskExecution,
    Ticket,
    now_ms,
)
from ..orchestrator.stages import STAGES, recompute_progress, stage_tasks
from ..tickets.service import ensure_default_organisation, maintenance_status, ticket_counts
from .actions import available_actions

router = APIRouter(prefix="/api/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str
    description: str = ""
    priority: str = "medium"
    target_directory: Optional[str] = None
    slug: Optional[str] = None
    # legacy fields kept additively
    requirement_doc_path: Optional[str] = None
    # GitHub intake
    github_repo_url: Optional[str] = None
    github_verified: bool = False
    github_branch: Optional[str] = None


def _unique_slug(db: Session, base: str) -> str:
    slug = slugify(base)
    if not db.query(Project).filter_by(slug=slug).first():
        return slug
    n = 2
    while db.query(Project).filter_by(slug=f"{slug}-{n}").first():
        n += 1
    return f"{slug}-{n}"


def _counts(db: Session, pid: str) -> dict[str, int]:
    def cnt(model, **f):
        return db.query(model).filter_by(project_id=pid, **f).count()

    tasks_total = db.query(Task).filter_by(project_id=pid).count()
    tasks_done = db.query(Task).filter_by(project_id=pid, status="completed").count()
    by_status = {s: 0 for s in ("backlog", "assigned", "in_progress", "under_review",
                                "testing", "blocked", "completed", "failed", "cancelled")}
    rows = db.query(Task.status, func.count()).filter(Task.project_id == pid).group_by(Task.status).all()
    by_status.update({s: c for s, c in rows})
    return {
        "tasks_total": tasks_total,
        "tasks_completed": tasks_done,
        "tasks_failed": by_status.get("failed", 0),
        "tasks_blocked": by_status.get("blocked", 0),
        "tasks_by_status": by_status,
        "documents": cnt(ProjectDocument),
        # Historical approvals are retained read-only; there is no live queue.
        "pending_approvals": 0,
        "open_questions": db.query(AgentQuestion).filter_by(project_id=pid, status="open").count(),
        "deliverables": db.query(TaskDeliverable).filter_by(project_id=pid).count(),
    }


def _stage_counts(db: Session, pid: str) -> list[dict[str, Any]]:
    out = []
    for s in STAGES:
        tasks = stage_tasks(db, pid, s.key)
        out.append({
            "key": s.key, "label": s.label,
            "total": len(tasks),
            "completed": sum(1 for t in tasks if t.status == "completed"),
            "blocked": sum(1 for t in tasks if t.status == "blocked"),
            "failed": sum(1 for t in tasks if t.status == "failed"),
        })
    return out


def _serialize(db: Session, p: Project, detail: bool = False) -> dict[str, Any]:
    tickets = db.query(Ticket).filter_by(project_id=p.id).all()
    review = db.query(PostDeploymentReview).filter_by(project_id=p.id).first()
    d = {
        "id": p.id, "name": p.name, "slug": p.slug, "description": p.description,
        "priority": p.priority, "status": p.status,
        "effective_status": "paused" if p.paused_at else p.status,
        "paused": bool(p.paused_at),
        "organisation_id": p.organisation_id,
        "requirement_doc_path": p.requirement_doc_path,
        "workspace_path": p.workspace_path,
        "progress_pct": p.progress_pct,
        "created_at": p.created_at, "updated_at": p.updated_at,
        "phase_started_at": p.phase_started_at,
        "current_stage": p.status,
        "is_terminal": p.status in {"completed", "failed", "cancelled"},
        # Post-deployment indicators are deliberately separate from status:
        # a completed project stays completed while tickets are in flight.
        "post_deployment": {
            "available": p.status == "completed",
            "review_status": review.status if review else "pending",
            "deployment_status": review.deployment_status if review else "unknown",
            "deployment_url": review.deployment_url if review else None,
            "production_version": review.production_version if review else None,
            "maintenance_status": maintenance_status(tickets),
            "ticket_counts": ticket_counts(db, p.id, tickets),
        },
        # Server-derived action policy; the UI uses the identical rules and
        # refreshes whenever project status changes.
        "available_actions": available_actions(db, p),
        "github_repo_url": p.github_repo_url,
        "github_repo_owner": p.github_repo_owner,
        "github_repo_name": p.github_repo_name,
        "github_default_branch": p.github_default_branch,
        "github_working_branch": p.github_working_branch,
        "github_connection_status": p.github_connection_status,
        "github_last_sync_at": p.github_last_sync_at,
        "requirement_processing_status": p.requirement_processing_status,
        "requirement_summary": p.requirement_summary,
        **_counts(db, p.id),
    }
    if detail:
        d["stages"] = _stage_counts(db, p.id)
        d["phases"] = _phase_rows(db, p.id)
        d["github_activity"] = _github_activity_rows(db, p.id, limit=15)
        from ..models import AgentQuestion
        d["open_questions"] = (db.query(AgentQuestion)
                               .filter_by(project_id=p.id, status="open").count())
        d["post_deployment"] = _post_deployment_summary(db, p)
    return d


def _post_deployment_summary(db: Session, project: Project) -> dict[str, Any]:
    """Delivery record + maintenance state; never changes project status."""
    from ..models import PostDeploymentReview, Ticket
    from ..tickets import service as ticket_service

    review = db.query(PostDeploymentReview).filter_by(project_id=project.id).first()
    tickets = db.query(Ticket).filter_by(project_id=project.id).all()
    return {
        "available": project.status == "completed",
        "review_status": review.status if review else "pending",
        "maintenance_status": ticket_service.maintenance_status(tickets),
        "ticket_counts": ticket_service.ticket_counts(db, project.id, tickets),
    }


def _phase_rows(db: Session, project_id: str) -> list[dict[str, Any]]:
    rows = (db.query(ProjectPhase).filter_by(project_id=project_id)
            .order_by(ProjectPhase.phase_number.asc(), ProjectPhase.created_at.asc()).all())
    return [{
        "id": r.id, "phase_number": r.phase_number, "phase_key": r.phase_key,
        "name": r.name, "description": r.description, "requirements": r.requirements or [],
        "acceptance_criteria": r.acceptance_criteria or [], "status": r.status,
        "progress_pct": r.progress_pct or 0, "started_at": r.started_at, "completed_at": r.completed_at,
    } for r in rows]


def _github_activity_rows(db: Session, project_id: str, limit: int = 20) -> list[dict[str, Any]]:
    rows = (db.query(GitHubActivity).filter_by(project_id=project_id)
            .order_by(GitHubActivity.created_at.desc()).limit(limit).all())
    return [{
        "id": r.id, "event_type": r.event_type, "branch_name": r.branch_name,
        "commit_sha": r.commit_sha, "pull_request_number": r.pull_request_number,
        "pull_request_url": r.pull_request_url, "event_status": r.event_status,
        "details": r.details or {}, "created_at": r.created_at,
    } for r in rows]


@router.get("")
def list_projects(db: Session = Depends(get_db)):
    return [_serialize(db, p) for p in db.query(Project).order_by(Project.updated_at.desc()).all()]


@router.post("", status_code=201)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "name required")

    # Duplicate name guard (case-insensitive, active-ish).
    existing = db.query(Project).filter(func.lower(Project.name) == name.lower()).first()
    if existing:
        raise HTTPException(409, f"A project named '{existing.name}' already exists.")

    # New intake: auto workspace. Legacy: optional target_directory still accepted.
    target_raw = payload.target_directory
    if target_raw:
        try:
            target = validate_target_directory(str(target_raw))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    else:
        from ..config import get_settings
        settings = get_settings()
        base = settings.workspace_root
        base.mkdir(parents=True, exist_ok=True)
        target = base

    slug = _unique_slug(db, payload.slug or name)
    workspace = create_workspace(target, slug, name, payload.description)

    repo_meta = None
    repo_url = (payload.github_repo_url or "").strip() or None
    selected_branch = (payload.github_branch or "").strip() or None
    working_branch = None
    if repo_url:
        token = resolve_git_token(db)
        try:
            repo_meta = verify_repository(repo_url, branch=selected_branch, token=token)
        except GitHubError as e:
            raise HTTPException(400, str(e)) from e
        working_branch = selected_branch or repo_meta.get("default_branch")
        # clone into workspace/repo so existing codebase is used (on the selected branch)
        try:
            ensure_repo_checkout(workspace, repo_meta["repository_url"], working_branch, token=token)
        except GitHubError as e:
            raise HTTPException(400, str(e)) from e

    p = Project(
        name=name, slug=slug, description=payload.description,
        priority=payload.priority or "medium", status="awaiting_requirements",
        requirement_doc_path=payload.requirement_doc_path,
        organisation_id=ensure_default_organisation(db).id,
        workspace_path=str(workspace),
        github_repo_url=repo_meta["repository_url"] if repo_meta else repo_url,
        github_repo_owner=repo_meta.get("repository_owner") if repo_meta else None,
        github_repo_name=repo_meta.get("repository_name") if repo_meta else None,
        github_default_branch=repo_meta.get("default_branch") if repo_meta else None,
        github_working_branch=working_branch,
        github_connection_status="verified" if repo_meta else None,
        github_last_sync_at=now_ms() if repo_meta else None,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    if repo_meta:
        db.add(GitHubActivity(
            project_id=p.id, event_type="repository.connected", branch_name=working_branch,
            event_status="verified",
            details={"repository": repo_meta.get("full_name"), "visibility": repo_meta.get("visibility"),
                     "default_branch": repo_meta.get("default_branch"),
                     "selected_branch": working_branch},
        ))
        db.commit()
    emit(db, "project.created", f"Project created: {p.name}", project_id=p.id,
         payload={"workspace_path": p.workspace_path, "github_repo": p.github_repo_url}, commit=True)
    audit(db, "project.created", entity_type="project", entity_id=p.id,
          after={"name": p.name, "slug": p.slug, "workspace": p.workspace_path,
                 "github_repo": p.github_repo_url}, commit=True)
    return _serialize(db, p, detail=True)


@router.get("/{project_id}")
def get_project(project_id: str, db: Session = Depends(get_db)):
    p = db.query(Project).filter_by(id=project_id).first()
    if not p:
        raise HTTPException(404, "project not found")
    return _serialize(db, p, detail=True)

@router.get("/{project_id}/discussion")
def get_discussion(project_id: str, db: Session = Depends(get_db)):
    """Shared discussion room for one project.

    All messages, questions and decisions are scoped to the same project
    discussion ID. The data is assembled from existing tables �?" no duplicate
    chat store �?" so it survives orchestrator restarts (master instruction A3,
    A7, A9C).
    """
    p = db.query(Project).filter_by(id=project_id).first()
    if not p:
        raise HTTPException(404, "project not found")

    def row_json(row) -> dict[str, Any]:
        return {c.name: getattr(row, c.name) for c in row.__table__.columns}

    participant_ids = {
        r[0] for r in db.query(Task.assigned_agent_id)
        .filter(Task.project_id == project_id, Task.assigned_agent_id.isnot(None)).all()
    }
    participants = [
        {"id": a.id, "agent_key": a.agent_key, "name": a.name,
         "status": a.status, "department_id": a.department_id}
        for a in db.query(Agent).filter(Agent.id.in_(participant_ids)).all()
    ] if participant_ids else []

    messages = [
        row_json(r) for r in db.query(Communication)
        .filter(Communication.project_id == project_id)
        .order_by(Communication.created_at).all()
    ]
    questions = [
        row_json(r) for r in db.query(AgentQuestion)
        .filter(AgentQuestion.project_id == project_id)
        .order_by(AgentQuestion.created_at).all()
    ]
    decisions = [decision_public(r) for r in list_decisions(db, project_id=project_id)]

    planning = {"analysis", "architecture"}
    discussion_status = (
        "open" if p.status in {"draft", "awaiting_requirements"}
        else "planning" if p.status in planning
        else "finalized"
    )
    return {
        "discussion_id": f"disc_{project_id}",
        "project_id": project_id,
        "status": discussion_status,
        "project_status": p.status,
        "participants": participants,
        "messages": messages,
        "questions": questions,
        "decisions": decisions,
    }


@router.get("/{project_id}/tasks")
def get_project_tasks(project_id: str, status: Optional[str] = None, phase: Optional[str] = None,
                      db: Session = Depends(get_db)):
    q = db.query(Task).filter(Task.project_id == project_id)
    if status:
        q = q.filter(Task.status == status)
    if phase:
        q = q.filter(Task.phase == phase)
    tasks = q.order_by(Task.created_at, Task.task_key).all()
    return [_task_json(db, t) for t in tasks]


def _task_json(db: Session, t: Task) -> dict[str, Any]:
    deps = [d.depends_on_task_id for d in db.query(TaskDependency).filter_by(task_id=t.id).all()]
    dep_keys = []
    for did in deps:
        dt = db.query(Task).filter_by(id=did).first()
        if dt:
            dep_keys.append(dt.task_key)
    return {
        "id": t.id, "project_id": t.project_id, "task_key": t.task_key, "title": t.title,
        "description": t.description, "type": t.type, "status": t.status, "priority": t.priority,
        "phase": t.phase, "assigned_agent_id": t.assigned_agent_id,
        "definition_of_done": t.definition_of_done, "depends_on": dep_keys,
        "blocked_reason": t.blocked_reason, "attempt_count": t.attempt_count,
        "max_attempts": t.max_attempts, "summary": t.summary,
        "started_at": t.started_at, "completed_at": t.completed_at,
        "created_at": t.created_at, "updated_at": t.updated_at,
    }


@router.get("/{project_id}/deliverables")
def project_deliverables(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    dels = (db.query(TaskDeliverable).filter_by(project_id=project_id)
            .order_by(TaskDeliverable.created_at.desc()).all())
    docs = (db.query(ProjectDocument).filter_by(project_id=project_id)
            .order_by(ProjectDocument.created_at.desc()).all())
    return {
        "deliverables": [
            {"id": d.id, "task_id": d.task_id, "kind": d.kind, "title": d.title, "path": d.path,
             "summary": d.summary, "files_changed": d.files_changed,
             "test_results": d.test_results, "known_limitations": d.known_limitations,
             "created_at": d.created_at}
            for d in dels
        ],
        "documents": [
            {"id": d.id, "kind": d.kind, "title": d.title, "path": d.path,
             "produced_by_agent_id": d.produced_by_agent_id, "created_at": d.created_at}
            for d in docs
        ],
        "workspace_path": project.workspace_path,
    }


@router.get("/{project_id}/phases")
def project_phases(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    return _phase_rows(db, project_id)


@router.get("/{project_id}/github")
def project_github(project_id: str, refresh: bool = False, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    live = None
    if refresh and project.github_repo_url:
        try:
            live = get_repo_activity(project.github_repo_url)
            project.github_last_sync_at = now_ms()
            db.add(GitHubActivity(project_id=project.id, event_type="repository.synced", event_status="ok",
                                  branch_name=project.github_default_branch,
                                  details={"commits": len(live.get("commits", [])), "pull_requests": len(live.get("pull_requests", []))}))
            db.commit()
        except Exception as e:
            db.add(GitHubActivity(project_id=project.id, event_type="repository.sync_failed", event_status="error",
                                  details={"error": str(e)[:300]}))
            db.commit()
            live = {"error": str(e)[:300], "commits": [], "pull_requests": []}
    return {
        "repository_url": project.github_repo_url,
        "owner": project.github_repo_owner,
        "name": project.github_repo_name,
        "default_branch": project.github_default_branch,
        "working_branch": project.github_working_branch,
        "connection_status": project.github_connection_status,
        "last_sync_at": project.github_last_sync_at,
        "activity": _github_activity_rows(db, project_id, limit=30),
        "live": live,
    }


@router.delete("/{project_id}")
def delete_project(project_id: str, request: Request, delete_workspace: bool = True,
                   db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    from .actions import can_delete_project, requires_ceo_for_delete

    if not can_delete_project(project, strict=False):
        raise HTTPException(409, f"project in status '{project.status}' cannot be deleted")
    principal = getattr(request.state, "principal", None)
    if requires_ceo_for_delete(project) and (principal is None or not principal.is_ceo):
        raise HTTPException(403, "deleting a completed project requires the human CEO")
    running = (
        db.query(TaskExecution)
        .join(Task, Task.id == TaskExecution.task_id)
        .filter(Task.project_id == project_id, TaskExecution.status == "running")
        .count()
    )
    if running:
        raise HTTPException(409, "Project has running executions; pause it and wait for them to stop before deleting.")

    # Clear agent pointers so the org view does not reference a deleted project.
    for a in db.query(Agent).filter(Agent.current_project_id == project_id).all():
        a.status = "idle"
        a.current_project_id = None
        a.current_task_id = None
        a.session_id = None
        a.last_action = f"Project deleted: {project.name}"

    # Rows without FK cascade to project.
    db.query(ActivityEvent).filter_by(project_id=project_id).delete(synchronize_session=False)
    db.query(AgentQuestion).filter_by(project_id=project_id).delete(synchronize_session=False)
    db.query(Communication).filter_by(project_id=project_id).delete(synchronize_session=False)

    ws = project.workspace_path
    name = project.name
    deleted_status = project.status
    db.delete(project)
    db.commit()

    removed_ws = False
    if delete_workspace and ws:
        try:
            p = Path(ws)
            if p.exists() and p.is_dir():
                shutil.rmtree(p)
                removed_ws = True
        except OSError:
            pass

    emit(db, "project.deleted", f"Project deleted: {name}", project_id=project_id,
         payload={"workspace_removed": removed_ws}, commit=True)
    audit(db, "project.deleted", entity_type="project", entity_id=project_id,
          actor_type="human" if (principal and principal.is_ceo) else "system",
          actor_id=(principal.email or principal.id) if principal else None,
          before={"name": name, "status": deleted_status, "workspace_path": ws},
          after={"deleted": True}, commit=True)
    return {"deleted": True, "project_id": project_id, "workspace_removed": removed_ws}
