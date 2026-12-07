"""Deployment & Docker API for the project workspace."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Project
from . import service

router = APIRouter(prefix="/api/projects", tags=["deployment"])


def _project(db: Session, project_id: str) -> Project:
    project = db.query(Project).filter_by(id=project_id).first()
    if project is None:
        raise HTTPException(404, "project not found")
    return project


def _actor(request: Request) -> Optional[str]:
    principal = getattr(request.state, "principal", None)
    if principal is None:
        return None
    return getattr(principal, "email", None) or getattr(principal, "id", None)


@router.get("/{project_id}/deployment")
def get_deployment(project_id: str, db: Session = Depends(get_db)):
    """Deployment artefacts, Compose services, URLs and the mandatory checklist."""
    return service.inspect(_project(db, project_id), db)


class DeploymentAction(BaseModel):
    action: str
    tail: int = 200


@router.post("/{project_id}/deployment/action")
def deployment_action(project_id: str, body: DeploymentAction, request: Request,
                      db: Session = Depends(get_db)):
    """Run a real Docker Compose action (start/stop/restart/rebuild/logs/health)."""
    project = _project(db, project_id)
    try:
        return service.run_action(project, body.action, db,
                                  actor_id=_actor(request), tail=body.tail)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/{project_id}/deployment/logs")
def deployment_logs(project_id: str, tail: int = 200, db: Session = Depends(get_db)):
    project = _project(db, project_id)
    try:
        return service.run_action(project, "logs", db, tail=tail)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/{project_id}/deployment/file")
def deployment_file(project_id: str, path: str, db: Session = Depends(get_db)):
    """Read an allow-listed deployment document. Secrets and .env are refused."""
    project = _project(db, project_id)
    try:
        return service.read_deployment_file(project, path)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(413, str(exc)) from exc
