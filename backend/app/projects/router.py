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
from ..github.service import GitHubError, ensure_repo_checkout, get_repo_activity, verify_repository, resolve_git_token
from ..models import (
    ActivityEvent,
    Agent,
    AgentQuestion,
    Communication,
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
from ..orchestrator.stages import STAGES, stage_tasks
from ..tickets.service import ensure_default_organisation, maintenance_status, ticket_counts
from .actions import available_actions

router = APIRouter(prefix="/api/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str
    description: str = ""
    priority: str = "medium"
    target_directory: Optional[str] = None
    slug: Optional[str] = None
    # GitHub intake
    github_repo_url: Optional[str] = None
    github_verified: bool = False
    github_branch: Optional[str] = None


class PhaseStartRequest(BaseModel):
    phase_number: int


class PhaseCompleteRequest(BaseModel):
    pass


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
        # Onboarding discovery only: documentation is recorded, never executed.
        from ..github.discovery import discover_repository_structure
        _repo_dir = workspace / "repo"
        _structure = discover_repository_structure(_repo_dir) if _repo_dir.is_dir() else {}
        repo_meta["discovery"] = {
            "total_files": _structure.get("total_files", 0),
            "top_level_dirs": _structure.get("top_level_dirs", []),
            "files_by_category": _structure.get("files_by_category", {}),
        }

    p = Project(
        name=name, slug=slug, description=payload.description,
        priority=payload.priority or "medium",         status="awaiting_requirements",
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
            event_status="verified", commit_sha=repo_meta.get("branch_sha"),
            details={"repository": repo_meta.get("full_name"), "visibility": repo_meta.get("visibility"),
                     "default_branch": repo_meta.get("default_branch"),
                     "selected_branch": working_branch,
                     "commit_sha": repo_meta.get("branch_sha"),
                     "discovery": repo_meta.get("discovery", {})},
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


@router.get("/{project_id}/budget-status")
def project_budget_status(project_id: str, phase: Optional[str] = None,
                          agent_key: Optional[str] = None, task_id: Optional[str] = None,
                          db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    from ..governance.budgets import evaluate_budgets

    return evaluate_budgets(db, project_id=project_id, phase=phase,
                            agent_key=agent_key, task_id=task_id)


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

# ---------------------------------------------------------------------------
# Manual major-phase execution (manual gate between phases)
# ---------------------------------------------------------------------------
def _stage_index(status: str) -> Optional[int]:
    for i, s in enumerate(STAGES):
        if s.key == status:
            return i
    return None


def _latest_phase_activity(db: Session, project_id: str, event_type: str):
    return (db.query(GitHubActivity)
            .filter_by(project_id=project_id, event_type=event_type, event_status="ok")
            .order_by(GitHubActivity.created_at.desc()).first())


def _phase_is_active(db: Session, project_id: str) -> bool:
    started = _latest_phase_activity(db, project_id, "phase.started")
    completed = _latest_phase_activity(db, project_id, "phase.completed")
    return started is not None and (completed is None or started.created_at > completed.created_at)


class EvidenceRequest(BaseModel):
    phase_number: Optional[int] = None
    payload: dict[str, Any]


@router.get("/{project_id}/evidence")
def project_evidence(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    from ..evidence import evidence_public
    from ..models import CompletionEvidence

    rows = (db.query(CompletionEvidence)
            .filter_by(project_id=project_id)
            .order_by(CompletionEvidence.created_at.desc()).all())
    return [evidence_public(row) for row in rows]


@router.post("/{project_id}/evidence", status_code=201)
def add_project_evidence(project_id: str, payload: EvidenceRequest, request: Request,
                         db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    phase_key = None
    if payload.phase_number is not None:
        if payload.phase_number < 1 or payload.phase_number > len(STAGES):
            raise HTTPException(400, f"phase_number must be 1..{len(STAGES)}")
        phase_key = STAGES[payload.phase_number - 1].key
    from ..evidence import evidence_public, record_evidence, validate_evidence_context
    from ..quality import implementer_keys
    from ..repository import (
        record_repository_audit,
        repository_context,
        validate_evidence_repository,
    )

    principal = getattr(request.state, "principal", None)
    implementers = implementer_keys(db, project.id, phase_key) if phase_key else None
    repository_errors = validate_evidence_repository(db, project, payload.payload)
    repo_state = repository_context(db, project)
    trusted_identity = None
    if principal is not None:
        trusted_identity = {
            "kind": principal.kind, "id": principal.id, "email": principal.email,
            "agent_key": principal.agent_key, "agent_id": principal.agent_id,
        }
    context_errors = validate_evidence_context(
        db, project.id, payload.phase_number, phase_key, payload.payload,
        implementers=implementers, trusted_identity=trusted_identity,
        repository_state=repo_state if repo_state.get("configured") else None,
    )
    row = record_evidence(
        db, project_id=project.id, phase_number=payload.phase_number,
        phase_key=phase_key, payload=payload.payload,
        created_by=(principal.email or principal.id) if principal else "system",
        implementers=implementers,
        extra_errors=list(repository_errors) + list(context_errors),
    )
    actor_type, actor_id = principal.actor() if principal is not None else ("system", None)
    audit(db, "project.evidence_recorded", entity_type="project", entity_id=project.id,
          actor_type=actor_type, actor_id=actor_id,
          before=None, after={"evidence_id": row.id, "phase_number": row.phase_number,
                              "valid": bool(row.valid),
                              "validation_errors": row.validation_errors or [],
                              "repository_errors": repository_errors}, commit=True)
    if isinstance(payload.payload, dict) and payload.payload.get("repository") is not None:
        record_repository_audit(
            db, project, identity=repo_state["identity"],
            phase_number=payload.phase_number,
            actor_type=actor_type, actor_id=actor_id,
            events=["repository.evidence_claimed"],
            extra={"evidence_valid": bool(row.valid),
                   "evidence_errors": list(row.validation_errors or [])[:10],
                   "operation": "evidence"},
            dedupe=False,
        )
    return evidence_public(row)


@router.post("/{project_id}/phases/{phase_number}/start")
def start_phase(project_id: str, phase_number: int, db: Session = Depends(get_db)):
    """Manually start a major phase. User must call this explicitly.

    Pins the branch commit SHA at start, checks the checkout out detached at
    that SHA, records the discovered document paths, then creates the phase
    tasks. No other code path (creation, connect, discovery, task completion,
    Decision Manager, recovery) may start a phase or create these tasks.
    """
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if project.paused_at:
        raise HTTPException(409, "project is paused")
    if project.status in ("completed", "failed", "cancelled"):
        raise HTTPException(409, f"project in status '{project.status}' cannot start a phase")
    if phase_number < 1 or phase_number > len(STAGES):
        raise HTTPException(400, f"phase_number must be 1..{len(STAGES)}")
    stage = STAGES[phase_number - 1]

    # Ordering: phase 1 from onboarding; later phases only after the previous
    # phase was explicitly completed by the user.
    if project.status in ("awaiting_requirements", "draft"):
        if phase_number != 1:
            raise HTTPException(409, "only phase 1 can start from awaiting_requirements")
    else:
        current_idx = _stage_index(project.status or "")
        if current_idx is None:
            raise HTTPException(409, f"project status '{project.status}' cannot start a phase")
        if phase_number - 1 <= current_idx:
            raise HTTPException(409, f"phase {phase_number} already passed or current")
        if phase_number - 1 > current_idx + 1:
            raise HTTPException(409, f"must start phase {current_idx + 2} next (got {phase_number})")
        prev = STAGES[phase_number - 2]
        prev_completed = _latest_phase_activity(db, project.id, "phase.completed")
        if prev_completed is None or (prev_completed.details or {}).get("phase_key") != prev.key:
            raise HTTPException(409, f"previous phase '{prev.key}' must be completed by the user first")

    if not project.github_repo_url:
        raise HTTPException(400, "Project has no connected GitHub repository.")
    ws = Path(project.workspace_path) if project.workspace_path else None
    if not ws:
        raise HTTPException(409, "project has no workspace")

    try:
        token = resolve_git_token(db, project)
        branch = project.github_working_branch or project.github_default_branch
        meta = verify_repository(project.github_repo_url, branch=branch, token=token)
        commit_sha = meta.get("branch_sha")
        if not commit_sha:
            raise GitHubError("Could not resolve the selected branch commit SHA.")
        # Pin the checkout at exactly this commit before any agent runs.
        ensure_repo_checkout(ws, project.github_repo_url, branch,
                             token=token, commit_sha=commit_sha)
    except GitHubError as e:
        raise HTTPException(400, f"GitHub verification failed: {e}") from e

    from ..github.discovery import discover_repository_structure
    repo_dir = ws / "repo"
    structure = discover_repository_structure(repo_dir) if repo_dir.is_dir() else {}
    doc_paths = sorted(
        e["path"] for entries in (structure.get("files_by_category") or {}).values() for e in entries
        if e.get("category") in ("requirement", "technical-design", "ui-reference", "general")
    )
    db.add(GitHubActivity(project_id=project.id, event_type="phase.started",
                          event_status="ok", branch_name=branch, commit_sha=commit_sha,
                          details={"phase_number": phase_number, "phase_key": stage.key,
                                   "commit_sha": commit_sha, "branch": branch,
                                   "document_paths": doc_paths}))
    project.status = stage.key
    project.phase_started_at = now_ms()
    db.commit()

    from ..orchestrator.stages import create_stage_tasks
    tasks_created = create_stage_tasks(db, project, stage.key)
    emit(db, "phase.started", f"Phase {phase_number} ({stage.label}) started manually",
         project_id=project.id, payload={"phase_number": phase_number, "phase_key": stage.key,
                                         "commit_sha": commit_sha, "branch": branch,
                                         "documents": len(doc_paths),
                                         "tasks_created": len(tasks_created)}, commit=True)
    audit(db, "phase.started", entity_type="project", entity_id=project.id, commit=True,
          after={"phase_number": phase_number, "phase_key": stage.key, "commit_sha": commit_sha})
    from ..repository import record_repository_audit, repository_context
    repo_ctx = repository_context(db, project)
    record_repository_audit(
        db, project, identity=repo_ctx["identity"], phase_number=phase_number,
        events=["repository.verification_started"],
        extra={"operation": "phase_start"}, dedupe=False,
    )
    return {
        "project_id": project.id,
        "phase_number": phase_number,
        "phase_key": stage.key,
        "label": stage.label,
        "status": project.status,
        "commit_sha": commit_sha,
        "branch": branch,
        "document_paths": doc_paths,
        "tasks_created": len(tasks_created),
    }


@router.post("/{project_id}/phases/{phase_number}/complete")
def complete_phase(project_id: str, phase_number: int, request: Request,
                   db: Session = Depends(get_db)):
    """Mark a phase complete. Does NOT automatically start the next phase.

    For the final phase this is also the only path that may complete the
    project, and only when the full completion gate passes.
    """
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if phase_number < 1 or phase_number > len(STAGES):
        raise HTTPException(400, f"phase_number must be 1..{len(STAGES)}")
    stage = STAGES[phase_number - 1]
    if project.status != stage.key:
        raise HTTPException(409, f"project is in status '{project.status}', not '{stage.key}'")
    if not _phase_is_active(db, project.id):
        raise HTTPException(409, "no manually started phase is active for this project")

    from ..evidence import has_valid_evidence

    if not has_valid_evidence(db, project.id, phase_number):
        raise HTTPException(409, "phase cannot complete: valid completion evidence is required")
    tasks = stage_tasks(db, project.id, stage.key)
    if not tasks:
        raise HTTPException(400, f"phase {phase_number} has no tasks")
    incomplete = [t.task_key for t in tasks if t.status != "completed"]
    if incomplete:
        raise HTTPException(409, f"phase cannot complete: tasks not completed: {', '.join(incomplete[:10])}")
    if db.query(AgentQuestion).filter_by(project_id=project.id, status="open").count():
        raise HTTPException(409, "phase cannot complete: open questions remain")
    for t in tasks:
        dlv = db.query(TaskDeliverable).filter_by(task_id=t.id).first()
        if dlv is None:
            raise HTTPException(409, f"task {t.task_key} has no deliverable")
        if any("MISSING:" in (f or "") for f in (dlv.files_changed or [])):
            raise HTTPException(409, f"task {t.task_key} has missing deliverables")

    from ..quality import quality_blockers
    from ..repository import record_repository_audit, repository_identity

    principal = getattr(request.state, "principal", None)
    actor_type, actor_id = principal.actor() if principal is not None else ("system", None)
    repo_identity = repository_identity(db, project)
    blockers = quality_blockers(db, project, phase_number)
    if blockers:
        blocked_by_repo = any(b.startswith("repository_verification") for b in blockers)
        if blocked_by_repo:
            record_repository_audit(
                db, project, identity=repo_identity, phase_number=phase_number,
                actor_type=actor_type, actor_id=actor_id,
                events=["phase.completion_blocked_by_repository"],
                extra={"operation": "phase_complete", "completion_blocked": True,
                       "blockers": blockers[:10]},
                dedupe=True,
            )
        audit(db, "phase.completion_blocked", entity_type="project", entity_id=project.id,
              actor_type=actor_type, actor_id=actor_id,
              after={"phase_number": phase_number, "phase_key": stage.key,
                     "blocked_by_repository": blocked_by_repo,
                     "repository_status": repo_identity.get("status"),
                     "blockers": blockers[:10]}, commit=True)
        raise HTTPException(409, "phase cannot complete: " + "; ".join(blockers[:5]))

    started = _latest_phase_activity(db, project.id, "phase.started")
    pinned_sha = started.commit_sha if started else None
    pinned_paths = (started.details or {}).get("document_paths", []) if started else []
    is_final = stage.next_key is None

    if is_final:
        from ..orchestrator.service import _completion_blockers, _complete_project
        blockers = _completion_blockers(db, project)
        if blockers:
            raise HTTPException(409, "project completion blocked: " + "; ".join(blockers[:5]))
    db.add(GitHubActivity(project_id=project.id, event_type="phase.completed",
                          event_status="ok", commit_sha=pinned_sha,
                          details={"phase_number": phase_number, "phase_key": stage.key,
                                   "commit_sha": pinned_sha,
                                   "document_paths": pinned_paths,
                                   "tasks": len(tasks)}))
    db.commit()
    emit(db, "phase.completed", f"Phase {phase_number} ({stage.label}) completed manually",
         project_id=project.id, payload={"phase_number": phase_number, "phase_key": stage.key,
                                         "commit_sha": pinned_sha}, commit=True)
    audit(db, "phase.completed", entity_type="project", entity_id=project.id, commit=True,
          after={"phase_number": phase_number, "phase_key": stage.key, "commit_sha": pinned_sha})
    permitted_identity = repository_identity(db, project)
    record_repository_audit(
        db, project, identity=permitted_identity, phase_number=phase_number,
        actor_type=actor_type, actor_id=actor_id,
        events=["phase.completion_permitted"],
        extra={"operation": "phase_complete", "completion_blocked": False},
        dedupe=False,
    )
    audit(db, "phase.completion_permitted", entity_type="project", entity_id=project.id,
          actor_type=actor_type, actor_id=actor_id,
          after={"phase_number": phase_number, "phase_key": stage.key,
                 "commit_sha": pinned_sha, "repository_status": permitted_identity.get("status")},
          commit=True)
    if is_final:
        from ..orchestrator.service import _complete_project
        _complete_project(db, project)
    repo_identity = repository_identity(db, project)
    return {
        "project_id": project.id,
        "phase_number": phase_number,
        "phase_key": stage.key,
        "label": stage.label,
        "status": project.status,
        "commit_sha": pinned_sha,
        "repository_verification": {
            "status": repo_identity["status"],
            "branch": repo_identity.get("current_branch") or repo_identity.get("configured_branch"),
            "head_sha": repo_identity.get("head_sha"),
            "pinned_commit_sha": repo_identity.get("pinned_commit_sha"),
            "stale": repo_identity.get("stale"),
        },
        "completed_at": now_ms(),
        "next_action": "project_completed" if is_final else "start_next_phase_manually",
    }


@router.get("/{project_id}/phases/{phase_number}/completion-report")
def phase_completion_report(project_id: str, phase_number: int, db: Session = Depends(get_db)):
    """Return a structured completion report for a phase.

    Aggregates objectives, tasks, agents, files, tests, security findings,
    limits, deliverables, and status from the phase's tasks, deliverables
    and completion evidence.  Does not mutate state.
    """
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if phase_number < 1 or phase_number > len(STAGES):
        raise HTTPException(400, f"phase_number must be 1..{len(STAGES)}")
    stage = STAGES[phase_number - 1]

    started = _latest_phase_activity(db, project_id, "phase.started")
    completed = _latest_phase_activity(db, project_id, "phase.completed")
    phase_started = started if (started and (started.details or {}).get("phase_key") == stage.key) else None
    phase_completed = completed if (completed and (completed.details or {}).get("phase_key") == stage.key) else None

    tasks = stage_tasks(db, project.id, stage.key)
    agents: list[str] = []
    files_changed: list[str] = []
    deliverables_list: list[dict] = []
    for t in tasks:
        if t.assigned_agent_id and t.assigned_agent_id not in agents:
            agents.append(t.assigned_agent_id)
        dlv = db.query(TaskDeliverable).filter_by(task_id=t.id).first()
        if dlv:
            deliverables_list.append({
                "task_key": t.task_key,
                "kind": dlv.kind,
                "title": dlv.title,
                "files_changed": dlv.files_changed or [],
                "summary": dlv.summary,
            })
            for f in (dlv.files_changed or []):
                if f and f not in files_changed:
                    files_changed.append(f)

    from ..models import CompletionEvidence
    from ..evidence import evidence_public
    ev_rows = (db.query(CompletionEvidence)
               .filter_by(project_id=project_id, phase_number=phase_number)
               .order_by(CompletionEvidence.created_at.desc()).all())
    valid_evidence = next((e for e in ev_rows if e.valid), None)

    tests_info = None
    security_findings = None
    limits: list[str] = []
    if valid_evidence and isinstance(valid_evidence.payload, dict):
        tests_info = valid_evidence.payload.get("test_report")
        security_findings = valid_evidence.payload.get("security_findings")
        limits = valid_evidence.payload.get("residual_known_limitations") or []

    from ..repository import repository_verification
    repo_info = repository_verification(db, project, phase_number)
    return {
        "project_id": project.id,
        "phase_number": phase_number,
        "phase_key": stage.key,
        "label": stage.label,
        "status": project.status,
        "started_at": phase_started.created_at if phase_started else None,
        "completed_at": phase_completed.created_at if phase_completed else None,
        "commit_sha": (phase_started.commit_sha if phase_started else None),
        "repository": repo_info["repository"],
        "repository_changes": repo_info["changes"],
        "repository_deliverables": repo_info["deliverables"],
        "tasks": [
            {"task_key": t.task_key, "title": t.title, "status": t.status,
             "agent": t.assigned_agent_id, "phase": t.phase}
            for t in tasks
        ],
        "agents": agents,
        "files": files_changed,
        "tests": tests_info,
        "security_findings": security_findings,
        "limits": limits,
        "deliverables": deliverables_list,
        "evidence_id": valid_evidence.id if valid_evidence else None,
        "evidence_valid": bool(valid_evidence),
    }


@router.get("/{project_id}/repository/verification")
def project_repository_verification(project_id: str, request: Request,
                                    phase_number: Optional[int] = None,
                                    db: Session = Depends(get_db)):
    """Read-only repository-backed verification snapshot for a project/phase.

    Reports repository identity, branch, pinned/head commit, stale context,
    actual Git changes, deliverable verification, requirement traceability and
    quality gate eligibility.  Never mutates repository state.
    """
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if phase_number is not None and (phase_number < 1 or phase_number > len(STAGES)):
        raise HTTPException(400, f"phase_number must be 1..{len(STAGES)}")
    from ..quality import evaluate_quality_gates, gate_passed
    from ..repository import record_repository_audit, repository_verification

    snapshot = repository_verification(db, project, phase_number)
    effective_phase = phase_number or snapshot.get("phase_number")
    gates = evaluate_quality_gates(db, project, effective_phase) if effective_phase else []
    snapshot["quality_gates"] = gates
    snapshot["completion_eligible"] = bool(effective_phase) and all(
        gate_passed(gate) for gate in gates
    )
    snapshot["status"] = snapshot["repository"]["status"]
    # Persistent audit on state change only; repeated polling does not add rows.
    # The operation itself remains read-only for repository and project state.
    principal = getattr(getattr(request, "state", None), "principal", None)
    actor_type, actor_id = principal.actor() if principal is not None else ("system", None)
    record_repository_audit(
        db, project, identity=snapshot["repository"],
        phase_number=effective_phase, actor_type=actor_type, actor_id=actor_id,
        snapshot=snapshot, extra={"operation": "verification_read"}, dedupe=True,
    )
    return snapshot


@router.get("/{project_id}/phases/{phase_number}/quality-gates")
def phase_quality_gates(project_id: str, phase_number: int, db: Session = Depends(get_db)):
    """Machine-checkable quality gates for one phase (read-only)."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if phase_number < 1 or phase_number > len(STAGES):
        raise HTTPException(400, f"phase_number must be 1..{len(STAGES)}")
    from ..quality import evaluate_quality_gates, gate_passed

    gates = evaluate_quality_gates(db, project, phase_number)
    return {
        "project_id": project.id,
        "phase_number": phase_number,
        "phase_key": STAGES[phase_number - 1].key,
        "ok": all(gate_passed(g) for g in gates),
        "gates": gates,
    }


@router.get("/{project_id}/phase-history")
def phase_history(project_id: str, db: Session = Depends(get_db)):
    """Return the phase start/completion history for a project.

    Reads from the GitHubActivity log (phase.started, phase.completed).
    Does not mutate state.
    """
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    rows = (db.query(GitHubActivity)
            .filter(GitHubActivity.project_id == project_id,
                    GitHubActivity.event_type.in_(["phase.started", "phase.completed"]))
            .order_by(GitHubActivity.created_at.asc()).all())
    return [
        {
            "event_type": r.event_type,
            "phase_number": (r.details or {}).get("phase_number"),
            "phase_key": (r.details or {}).get("phase_key"),
            "commit_sha": r.commit_sha,
            "created_at": r.created_at,
            "details": r.details,
        }
        for r in rows
    ]
