"""Organisation -> project -> post-deployment review and ticket API."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import (
    TICKET_CATEGORIES,
    TICKET_ENVIRONMENTS,
    TICKET_PRIORITIES,
    Organisation,
    Project,
    Ticket,
)
from . import service

router = APIRouter(prefix="/api", tags=["post-deployment"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _actor(request: Request) -> str:
    principal = getattr(request.state, "principal", None)
    if principal is None:
        return "system"
    return getattr(principal, "email", None) or getattr(principal, "id", None) or "user"


def _project(db: Session, project_id: str) -> Project:
    project = db.query(Project).filter_by(id=project_id).first()
    if project is None:
        raise HTTPException(404, "project not found")
    return project


def _ticket(db: Session, ticket_id: str) -> Ticket:
    ticket = (db.query(Ticket)
              .filter((Ticket.id == ticket_id) | (Ticket.ticket_key == ticket_id)).first())
    if ticket is None:
        raise HTTPException(404, "ticket not found")
    return ticket


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class TicketCreate(BaseModel):
    title: str = Field(min_length=2, max_length=300)
    description: str = ""
    category: str = "bug"
    priority: str = "medium"
    environment: str = "production"
    steps_to_reproduce: str = ""
    expected_behaviour: str = ""
    actual_behaviour: str = ""
    reported_by: Optional[str] = None
    is_major: Optional[bool] = None


class ReviewUpdate(BaseModel):
    status: Optional[str] = None
    notes: Optional[str] = None
    reviewed_by: Optional[str] = None
    deployment_status: Optional[str] = None
    deployment_url: Optional[str] = None


class StatusUpdate(BaseModel):
    status: str
    note: str = ""
    actor: Optional[str] = None


class VerificationIn(BaseModel):
    tests: list[dict[str, Any]] = Field(default_factory=list)
    passed: bool = True
    notes: str = ""
    actor: Optional[str] = None


class ResolveIn(BaseModel):
    resolution: str
    actor: Optional[str] = None


class ReopenIn(BaseModel):
    reason: str
    actor: Optional[str] = None


class RejectIn(BaseModel):
    reason: str
    actor: Optional[str] = None


class RootCauseIn(BaseModel):
    category: str
    root_cause: str
    actor: Optional[str] = None


class DeploymentIn(BaseModel):
    version: str
    status: str = "deployed"
    url: Optional[str] = None
    notes: str = ""
    commit_sha: Optional[str] = None
    actor: Optional[str] = None


class RollbackIn(BaseModel):
    to_commit: Optional[str] = None
    actor: Optional[str] = None


# ---------------------------------------------------------------------------
# Organisation / overview (static paths first)
# ---------------------------------------------------------------------------


@router.get("/organisations")
def list_organisations(db: Session = Depends(get_db)):
    service.ensure_default_organisation(db)
    rows = db.query(Organisation).order_by(Organisation.created_at).all()
    out = []
    for org in rows:
        projects = db.query(Project).filter_by(organisation_id=org.id, status="completed").count()
        tickets = db.query(Ticket).filter_by(organisation_id=org.id).count()
        out.append({
            "id": org.id, "name": org.name, "slug": org.slug, "status": org.status,
            "completed_projects": projects, "tickets": tickets,
        })
    return out


@router.get("/post-deployment/overview")
def post_deployment_overview(organisation_id: Optional[str] = None,
                             db: Session = Depends(get_db)):
    return service.overview(db, organisation_id)


@router.get("/post-deployment/learning")
def post_deployment_learning(organisation_id: Optional[str] = None,
                             db: Session = Depends(get_db)):
    return service.learning_summary(db, organisation_id)


# ---------------------------------------------------------------------------
# Per-project review + tickets
# ---------------------------------------------------------------------------


@router.get("/projects/{project_id}/post-deployment")
def project_post_deployment(project_id: str, db: Session = Depends(get_db)):
    return service.project_post_deployment(db, _project(db, project_id))


@router.post("/projects/{project_id}/review")
def update_project_review(project_id: str, body: ReviewUpdate, request: Request,
                          db: Session = Depends(get_db)):
    project = _project(db, project_id)
    review = _call(
        service.update_review, db, project,
        status=body.status, notes=body.notes,
        reviewed_by=body.reviewed_by or _actor(request),
        deployment_status=body.deployment_status,
        deployment_url=body.deployment_url,
    )
    return service.serialize_review(review, project, db)


@router.get("/projects/{project_id}/tickets")
def list_project_tickets(project_id: str, status: Optional[str] = None,
                         category: Optional[str] = None, priority: Optional[str] = None,
                         db: Session = Depends(get_db)):
    _project(db, project_id)
    q = db.query(Ticket).filter_by(project_id=project_id)
    if status:
        q = q.filter(Ticket.status == status)
    if category:
        q = q.filter(Ticket.category == category)
    if priority:
        q = q.filter(Ticket.priority == priority)
    return [service.serialize_ticket(db, t)
            for t in q.order_by(Ticket.created_at.desc()).all()]


@router.post("/projects/{project_id}/tickets", status_code=201)
def create_project_ticket(project_id: str, body: TicketCreate, request: Request,
                          db: Session = Depends(get_db)):
    project = _project(db, project_id)
    ticket = _call(
        service.create_ticket, db, project,
        title=body.title, description=body.description,
        category=body.category, priority=body.priority, environment=body.environment,
        steps_to_reproduce=body.steps_to_reproduce,
        expected_behaviour=body.expected_behaviour,
        actual_behaviour=body.actual_behaviour,
        reported_by=body.reported_by or _actor(request),
        is_major=body.is_major,
        actor=_actor(request),
    )
    return service.serialize_ticket(db, ticket, detail=True)


# ---------------------------------------------------------------------------
# Ticket collection (filters) + static learning route
# ---------------------------------------------------------------------------


@router.get("/tickets")
def list_tickets(organisation_id: Optional[str] = None, project_id: Optional[str] = None,
                 status: Optional[str] = None, category: Optional[str] = None,
                 priority: Optional[str] = None, environment: Optional[str] = None,
                 created_from: Optional[int] = None, created_to: Optional[int] = None,
                 db: Session = Depends(get_db)):
    q = db.query(Ticket)
    if organisation_id:
        q = q.filter(Ticket.organisation_id == organisation_id)
    if project_id:
        q = q.filter(Ticket.project_id == project_id)
    if status:
        q = q.filter(Ticket.status == status)
    if category:
        q = q.filter(Ticket.category == category)
    if priority:
        q = q.filter(Ticket.priority == priority)
    if environment:
        q = q.filter(Ticket.environment == environment)
    if created_from:
        q = q.filter(Ticket.created_at >= created_from)
    if created_to:
        q = q.filter(Ticket.created_at <= created_to)
    return [service.serialize_ticket(db, t)
            for t in q.order_by(Ticket.created_at.desc()).all()]


@router.get("/tickets/meta")
def ticket_meta():
    return {
        "categories": [{"value": key, "label": service.category_label(key)}
                       for key in TICKET_CATEGORIES],
        "priorities": list(TICKET_PRIORITIES),
        "environments": list(TICKET_ENVIRONMENTS),
    }


@router.get("/tickets/learning/summary")
def ticket_learning(organisation_id: Optional[str] = None, db: Session = Depends(get_db)):
    return service.learning_summary(db, organisation_id)


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: str, db: Session = Depends(get_db)):
    return service.serialize_ticket(db, _ticket(db, ticket_id), detail=True)


# ---------------------------------------------------------------------------
# Ticket lifecycle actions
# ---------------------------------------------------------------------------


@router.post("/tickets/{ticket_id}/status")
def update_ticket_status(ticket_id: str, body: StatusUpdate, request: Request,
                         db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    ticket = _call(service.transition_ticket, db, ticket, body.status,
                   actor=body.actor or _actor(request), detail=body.note)
    return service.serialize_ticket(db, ticket, detail=True)


@router.post("/tickets/{ticket_id}/verify")
def verify_ticket(ticket_id: str, body: VerificationIn, request: Request,
                  db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    ticket = _call(service.verify_ticket, db, ticket, tests=body.tests,
                   passed=body.passed, notes=body.notes,
                   actor=body.actor or _actor(request))
    return service.serialize_ticket(db, ticket, detail=True)


@router.post("/tickets/{ticket_id}/resolve")
def resolve_ticket(ticket_id: str, body: ResolveIn, request: Request,
                   db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    ticket = _call(service.resolve_ticket, db, ticket, resolution=body.resolution,
                   actor=body.actor or _actor(request))
    return service.serialize_ticket(db, ticket, detail=True)


@router.post("/tickets/{ticket_id}/close")
def close_ticket(ticket_id: str, request: Request, db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    ticket = _call(service.close_ticket, db, ticket, actor=_actor(request))
    return service.serialize_ticket(db, ticket, detail=True)


@router.post("/tickets/{ticket_id}/reopen")
def reopen_ticket(ticket_id: str, body: ReopenIn, request: Request,
                  db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    ticket = _call(service.reopen_ticket, db, ticket, reason=body.reason,
                   actor=body.actor or _actor(request))
    return service.serialize_ticket(db, ticket, detail=True)


@router.post("/tickets/{ticket_id}/reject")
def reject_ticket(ticket_id: str, body: RejectIn, request: Request,
                  db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    ticket = _call(service.reject_ticket, db, ticket, reason=body.reason,
                   actor=body.actor or _actor(request))
    return service.serialize_ticket(db, ticket, detail=True)


@router.post("/tickets/{ticket_id}/workflow")
def start_ticket_workflow(ticket_id: str, request: Request, db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    project = _project(db, ticket.project_id)
    _call(service.start_ticket_workflow, db, ticket, project,
          actor=_actor(request), rework=ticket.status == "reopened")
    return service.serialize_ticket(db, ticket, detail=True)


@router.post("/tickets/{ticket_id}/root-cause")
def record_root_cause(ticket_id: str, body: RootCauseIn, request: Request,
                      db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    ticket = _call(service.record_root_cause, db, ticket, category=body.category,
                   root_cause=body.root_cause, actor=body.actor or _actor(request))
    return service.serialize_ticket(db, ticket, detail=True)


# ---------------------------------------------------------------------------
# Deployment / rollback history
# ---------------------------------------------------------------------------


@router.post("/tickets/{ticket_id}/deploy")
def deploy_ticket(ticket_id: str, request: Request, db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    project = _project(db, ticket.project_id)
    return _call(service.deploy_ticket, db, ticket, project, actor=_actor(request))


@router.post("/tickets/{ticket_id}/deployments")
def record_ticket_deployment(ticket_id: str, body: DeploymentIn, request: Request,
                             db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    project = _project(db, ticket.project_id)
    row = service.record_deployment(
        db, ticket, project, version=body.version, status=body.status,
        url=body.url, notes=body.notes, commit_sha=body.commit_sha,
        actor=body.actor or _actor(request),
    )
    return service.serialize_deployment(row)


@router.post("/tickets/{ticket_id}/rollback")
def rollback_ticket(ticket_id: str, body: RollbackIn, request: Request,
                    db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    project = _project(db, ticket.project_id)
    row = _call(service.rollback_ticket, db, ticket, project,
                actor=body.actor or _actor(request), to_commit=body.to_commit)
    return service.serialize_deployment(row)


# ---------------------------------------------------------------------------
# Attachments / screenshots
# ---------------------------------------------------------------------------


@router.post("/tickets/{ticket_id}/attachments", status_code=201)
def upload_ticket_attachments(ticket_id: str, request: Request,
                              files: list[UploadFile] = File(...),
                              db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    project = _project(db, ticket.project_id)
    saved = []
    for upload in files:
        content = upload.file.read()
        saved.append(_call(
            service.save_attachment, db, ticket, project,
            upload.filename or "attachment", content, upload.content_type,
            _actor(request),
        ))
    return {"attachments": saved, "ticket": service.serialize_ticket(db, ticket, detail=True)}


@router.get("/tickets/{ticket_id}/attachments/{stored_name}")
def download_ticket_attachment(ticket_id: str, stored_name: str,
                               db: Session = Depends(get_db)):
    ticket = _ticket(db, ticket_id)
    project = _project(db, ticket.project_id)
    path = _call(service.attachment_path, project, ticket, stored_name)
    return FileResponse(path, filename=stored_name)
