"""Post-deployment review and feedback ticket service.

This module makes post-delivery work a permanent part of the organisation:

* completed projects keep their original completion record;
* users can review a delivered project and raise tickets against it;
* the orchestrator runs a small, incremental workflow (analysis -> change ->
  test -> review -> deploy/verify) instead of restarting the whole project;
* every change is isolated on a Git branch and every deployment/rollback is
  recorded without overwriting the original delivery.

Nothing here changes ``Project.status``. Maintenance progress is tracked only
through tickets, reviews and ticket deployment history.
"""

from __future__ import annotations

import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from ..activity import emit
from ..audit.service import audit
from ..models import (
    MAINTENANCE_STATUSES,
    TICKET_ACTIVE_STATUSES,
    TICKET_CATEGORIES,
    TICKET_CATEGORY_LABELS,
    TICKET_ENVIRONMENTS,
    TICKET_PRIORITIES,
    TICKET_STATUSES,
    TICKET_TRANSITIONS,
    Agent,
    Organisation,
    PostDeploymentReview,
    Project,
    ProjectDocument,
    Task,
    Ticket,
    TicketDeployment,
    TicketEvent,
    new_id,
    now_ms,
)
from ..tasks.engine import create_task

DEFAULT_ORGANISATION_NAME = "AI Software Development Organisation"
DEFAULT_ORGANISATION_SLUG = "ai-software-organisation"
TICKET_PHASE = "post_deployment"
ATTACHMENT_DIR = Path("post-deployment") / "tickets"
KNOWLEDGE_DIR = Path("post-deployment") / "learning"

# statuses in which a project is considered to have active maintenance work
ACTIVE_TICKET_SET = set(TICKET_ACTIVE_STATUSES)
RESOLVED_SET = {"resolved", "closed"}
MAJOR_CATEGORIES = {"new_feature"}

# Ticket category -> (development agent, task type) used for the incremental
# workflow. Keyword inspection can override the default for bug reports.
CATEGORY_OWNER: dict[str, tuple[str, str]] = {
    "bug": ("backend-developer", "development"),
    "ui_ux": ("frontend-developer", "development"),
    "new_feature": ("product-manager", "management"),
    "feature_change": ("backend-developer", "development"),
    "performance": ("backend-developer", "development"),
    "security": ("app-security-auditor", "security"),
    "deployment": ("deployment-engineer", "devops"),
    "documentation": ("technical-writer", "documentation"),
    "other": ("backend-developer", "development"),
}


# ---------------------------------------------------------------------------
# Vocabulary helpers
# ---------------------------------------------------------------------------


def category_label(category: str | None) -> str:
    return TICKET_CATEGORY_LABELS.get(category or "", (category or "").replace("_", " ").title())


def ticket_active(status: str | None) -> bool:
    return (status or "") in ACTIVE_TICKET_SET


def maintenance_status(tickets: Iterable[Ticket]) -> str:
    statuses = [t.status for t in tickets]
    if any(s in RESOLVED_SET for s in statuses) and any(s in ACTIVE_TICKET_SET for s in statuses):
        return "changes_in_progress"
    if any(s in ACTIVE_TICKET_SET for s in statuses):
        return "changes_in_progress" if any(
            s in {"in_progress", "under_testing", "ready_for_review", "assigned"} for s in statuses
        ) else "issues_open"
    if any(s in {"resolved", "closed", "rejected"} for s in statuses):
        return "clear"
    return "clear"


def slugify(value: str, limit: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return (slug or "ticket")[:limit].strip("-")


# ---------------------------------------------------------------------------
# Organisation scope
# ---------------------------------------------------------------------------


def ensure_default_organisation(db: Session) -> Organisation:
    org = db.query(Organisation).filter_by(slug=DEFAULT_ORGANISATION_SLUG).first()
    if org is None:
        org = Organisation(
            id=new_id("org"),
            name=DEFAULT_ORGANISATION_NAME,
            slug=DEFAULT_ORGANISATION_SLUG,
            description="Default organisation that owns every AI-delivered project.",
            status="active",
        )
        db.add(org)
        db.commit()
        db.refresh(org)
    return org


def ensure_project_organisation(db: Session, project: Project) -> Organisation:
    """Attach a project to the default organisation without touching its status.

    The raw SQL update intentionally bypasses the ORM ``onupdate`` hook so the
    project's ``updated_at`` (part of the original completion record) is not
    rewritten just because post-deployment tracking started.
    """
    org = ensure_default_organisation(db)
    if project.organisation_id != org.id:
        db.execute(
            text("UPDATE projects SET organisation_id = :org WHERE id = :pid"),
            {"org": org.id, "pid": project.id},
        )
        db.commit()
        project.organisation_id = org.id
    return org


def backfill_project_organisations(db: Session) -> int:
    org = ensure_default_organisation(db)
    result = db.execute(
        text("UPDATE projects SET organisation_id = :org WHERE organisation_id IS NULL"),
        {"org": org.id},
    )
    db.commit()
    return int(result.rowcount or 0)


# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------


def _org_name(db: Session, org_id: str | None) -> str | None:
    if not org_id:
        return None
    org = db.query(Organisation).filter_by(id=org_id).first()
    return org.name if org else None


def serialize_event(event: TicketEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "action": event.action,
        "from_status": event.from_status,
        "to_status": event.to_status,
        "actor": event.actor,
        "detail": event.detail,
        "payload": event.payload or {},
        "created_at": event.created_at,
    }


def serialize_deployment(row: TicketDeployment) -> dict[str, Any]:
    return {
        "id": row.id,
        "ticket_id": row.ticket_id,
        "project_id": row.project_id,
        "version": row.version,
        "branch_name": row.branch_name,
        "commit_sha": row.commit_sha,
        "status": row.status,
        "url": row.url,
        "notes": row.notes,
        "deployed_at": row.deployed_at,
        "created_at": row.created_at,
    }


def serialize_review(review: Optional[PostDeploymentReview], project: Project,
                     db: Session) -> dict[str, Any]:
    if review is None:
        return {
            "id": None,
            "project_id": project.id,
            "organisation_id": project.organisation_id,
            "organisation_name": _org_name(db, project.organisation_id),
            "status": "pending",
            "deployment_status": "unknown",
            "deployment_url": None,
            "production_version": None,
            "last_deployment_at": None,
            "completion_date": project.updated_at,
            "notes": "",
            "reviewed_by": None,
            "reviewed_at": None,
        }
    return {
        "id": review.id,
        "project_id": review.project_id,
        "organisation_id": review.organisation_id,
        "organisation_name": _org_name(db, review.organisation_id),
        "status": review.status,
        "deployment_status": review.deployment_status,
        "deployment_url": review.deployment_url,
        "production_version": review.production_version,
        "last_deployment_at": review.last_deployment_at,
        "completion_date": review.completion_date,
        "notes": review.notes,
        "reviewed_by": review.reviewed_by,
        "reviewed_at": review.reviewed_at,
    }


def serialize_ticket(db: Session, ticket: Ticket, detail: bool = False) -> dict[str, Any]:
    project = db.query(Project).filter_by(id=ticket.project_id).first()
    agent = db.query(Agent).filter_by(id=ticket.assigned_agent_id).first() if ticket.assigned_agent_id else None
    events = (db.query(TicketEvent).filter_by(ticket_id=ticket.id)
              .order_by(TicketEvent.created_at.desc()).all())
    deployments = (db.query(TicketDeployment).filter_by(ticket_id=ticket.id)
                   .order_by(TicketDeployment.deployed_at.desc()).all())
    data: dict[str, Any] = {
        "id": ticket.id,
        "ticket_key": ticket.ticket_key,
        "ticket_number": ticket.ticket_number,
        "organisation_id": ticket.organisation_id,
        "organisation_name": _org_name(db, ticket.organisation_id),
        "project_id": ticket.project_id,
        "project_name": project.name if project else None,
        "title": ticket.title,
        "description": ticket.description,
        "category": ticket.category,
        "category_label": category_label(ticket.category),
        "priority": ticket.priority,
        "environment": ticket.environment,
        "steps_to_reproduce": ticket.steps_to_reproduce,
        "expected_behaviour": ticket.expected_behaviour,
        "actual_behaviour": ticket.actual_behaviour,
        "attachments": ticket.attachments or [],
        "reported_by": ticket.reported_by,
        "status": ticket.status,
        "is_major": bool(ticket.is_major),
        "assigned_agent_id": ticket.assigned_agent_id,
        "assigned_agent_name": agent.name if agent else None,
        "development_task_id": ticket.development_task_id,
        "branch_name": ticket.branch_name,
        "base_branch": ticket.base_branch,
        "base_commit": ticket.base_commit,
        "verification": ticket.verification or {},
        "verified": bool(ticket.verified),
        "verified_at": ticket.verified_at,
        "resolution": ticket.resolution,
        "rejection_reason": ticket.rejection_reason,
        "resolved_at": ticket.resolved_at,
        "closed_at": ticket.closed_at,
        "reopened_count": ticket.reopened_count,
        "root_cause_category": ticket.root_cause_category,
        "root_cause": ticket.root_cause,
        "learning_applied": bool(ticket.learning_applied),
        "deployment_version": ticket.deployment_version,
        "event_count": len(events),
        "deployment_count": len(deployments),
        "created_at": ticket.created_at,
        "updated_at": ticket.updated_at,
    }
    if detail:
        tickets = db.query(Ticket).filter_by(project_id=ticket.project_id).all()
        data.update({
            "status_history": [serialize_event(e) for e in events],
            "deployments": [serialize_deployment(d) for d in deployments],
            "workflow_tasks": [{
                "id": t.id, "task_key": t.task_key, "title": t.title, "type": t.type,
                "status": t.status, "phase": t.phase,
                "assigned_agent_id": t.assigned_agent_id,
                "assigned_agent_name": (db.query(Agent).filter_by(id=t.assigned_agent_id).first().name
                                        if t.assigned_agent_id else None),
                "blocked_reason": t.blocked_reason, "summary": t.summary,
                "started_at": t.started_at, "completed_at": t.completed_at,
            } for t in (db.query(Task)
                        .filter(Task.project_id == ticket.project_id,
                                Task.task_key.like(f"{ticket.ticket_key}-%"))
                        .order_by(Task.created_at).all())],
            "project_ticket_counts": ticket_counts(db, ticket.project_id, tickets),
            "project_status": project.status if project else None,
        })
    return data


def ticket_counts(db: Session, project_id: str, tickets: Optional[list[Ticket]] = None) -> dict[str, int]:
    rows = tickets if tickets is not None else db.query(Ticket).filter_by(project_id=project_id).all()
    return {
        "total": len(rows),
        "open": sum(1 for t in rows if t.status not in RESOLVED_SET | {"rejected", "closed"}),
        "in_progress": sum(1 for t in rows if t.status in {
            "analysing", "assigned", "in_progress", "under_testing", "ready_for_review", "reopened"}),
        "resolved": sum(1 for t in rows if t.status in RESOLVED_SET),
        "reopened": sum(1 for t in rows if (t.reopened_count or 0) > 0),
        "rejected": sum(1 for t in rows if t.status == "rejected"),
    }


# ---------------------------------------------------------------------------
# Review
# ---------------------------------------------------------------------------


def ensure_review(db: Session, project: Project) -> PostDeploymentReview:
    review = db.query(PostDeploymentReview).filter_by(project_id=project.id).first()
    if review is None:
        org = ensure_project_organisation(db, project)
        review = PostDeploymentReview(
            id=new_id("pdr"),
            organisation_id=org.id,
            project_id=project.id,
            status="pending",
            deployment_status="deployed" if project.status == "completed" else "unknown",
            completion_date=project.updated_at,
        )
        db.add(review)
        db.commit()
        db.refresh(review)
    elif review.organisation_id is None:
        review.organisation_id = project.organisation_id
        db.commit()
    return review


def update_review(db: Session, project: Project, *, status: Optional[str] = None,
                  notes: Optional[str] = None, reviewed_by: Optional[str] = None,
                  deployment_status: Optional[str] = None,
                  deployment_url: Optional[str] = None) -> PostDeploymentReview:
    if status is not None and status not in ("pending", "in_progress", "reviewed"):
        raise ValueError(f"invalid review status: {status}")
    review = ensure_review(db, project)
    before = {"status": review.status, "notes": review.notes}
    if status is not None:
        review.status = status
        if status == "reviewed":
            review.reviewed_at = now_ms()
            review.reviewed_by = reviewed_by or review.reviewed_by
    if notes is not None:
        review.notes = notes
    if reviewed_by is not None:
        review.reviewed_by = reviewed_by
    if deployment_status is not None:
        review.deployment_status = deployment_status
    if deployment_url is not None:
        review.deployment_url = deployment_url
    db.commit()
    db.refresh(review)
    _eventless_audit(
        db, "ticket.review_updated", project, before=before,
        after={"status": review.status, "notes": review.notes},
        actor=reviewed_by,
    )
    return review


# ---------------------------------------------------------------------------
# Git isolation
# ---------------------------------------------------------------------------

GIT_ACTOR_NAME = "AI Organisation"
GIT_ACTOR_EMAIL = "automation@ai-organisation.local"


def branch_name_for(ticket: Ticket) -> str:
    prefix = "bugfix" if ticket.category in {"bug", "security", "performance", "deployment"} else (
        "feature" if ticket.category in {"new_feature", "feature_change"} else "improvement")
    return f"{prefix}/{ticket.ticket_key}-{slugify(ticket.title)}"


def _git(root: Path, *args: str, timeout: int = 90) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=str(root), capture_output=True, text=True,
        timeout=timeout, check=False, shell=False,
    )


def prepare_ticket_branch(db: Session, ticket: Ticket, project: Project) -> None:
    """Create an isolated branch for this ticket, preserving the old version.

    Failures (no git binary, unwritable workspace) are recorded on the ticket
    event trail rather than blocking the ticket. The change is never applied
    directly to the existing production branch.
    """
    root = Path(project.workspace_path) if project.workspace_path else None
    if root is None or not root.is_dir():
        _add_event(db, ticket, "branch_skipped", actor="system",
                   detail="Project workspace is unavailable; branch isolation skipped.")
        db.commit()
        return

    branch = branch_name_for(ticket)
    try:
        if not (root / ".git").exists():
            init = _git(root, "init")
            if init.returncode != 0:
                raise RuntimeError(init.stderr.strip() or "git init failed")
            _git(root, "config", "user.email", GIT_ACTOR_EMAIL)
            _git(root, "config", "user.name", GIT_ACTOR_NAME)
            _git(root, "add", "-A")
            _git(root, "commit", "-m", "chore: baseline before post-deployment tracking")
        current = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
        base_branch = current.stdout.strip() if current.returncode == 0 else None
        base_commit = _git(root, "rev-parse", "HEAD")
        commit = base_commit.stdout.strip() if base_commit.returncode == 0 else None
        if base_branch in ("", "HEAD"):
            base_branch = project.github_default_branch or "main"
        create = _git(root, "checkout", "-b", branch)
        if create.returncode != 0:
            # Branch already exists (retry/reopen): reuse it instead of rewriting.
            checkout = _git(root, "checkout", branch)
            if checkout.returncode != 0:
                raise RuntimeError(create.stderr.strip() or checkout.stderr.strip() or "git branch failed")
        ticket.branch_name = branch
        ticket.base_branch = base_branch
        ticket.base_commit = commit
        _add_event(db, ticket, "branch_created", actor="system",
                   detail=f"Working branch {branch} created from {base_branch or 'current'}.",
                   payload={"branch": branch, "base_branch": base_branch, "base_commit": commit})
    except Exception as exc:  # noqa: BLE001 — git absence must not lose the ticket
        _add_event(db, ticket, "branch_failed", actor="system",
                   detail=f"Could not create an isolated Git branch: {exc}")
    db.commit()


def rollback_ticket(db: Session, ticket: Ticket, project: Project, *, actor: str,
                    to_commit: Optional[str] = None) -> TicketDeployment:
    """Preserve history: create a rollback branch at the recorded base commit."""
    target = to_commit or ticket.base_commit
    status = "rolled_back"
    notes = "Rollback record created; the previous working version remains available."
    if project.workspace_path and Path(project.workspace_path, ".git").exists() and target:
        branch = f"rollback/{ticket.ticket_key}-{int(datetime.now(tz=timezone.utc).timestamp())}"
        proc = _git(Path(project.workspace_path), "checkout", "-b", branch, target)
        if proc.returncode == 0:
            notes = f"Rollback branch {branch} created at {target[:12]}."
        else:
            notes = f"Rollback branch could not be created: {proc.stderr.strip()[:300]}"
    row = record_deployment(
        db, ticket, project, version=ticket.deployment_version or "rollback",
        status=status, notes=notes, commit_sha=target, actor=actor,
    )
    _add_event(db, ticket, "rollback", actor=actor, detail=notes,
               payload={"commit": target})
    db.commit()
    return row


# ---------------------------------------------------------------------------
# Deployment history
# ---------------------------------------------------------------------------


def record_deployment(db: Session, ticket: Ticket, project: Project, *,
                      version: str, status: str = "deployed", url: Optional[str] = None,
                      notes: str = "", commit_sha: Optional[str] = None,
                      actor: str = "system") -> TicketDeployment:
    row = TicketDeployment(
        id=new_id("tdp"),
        ticket_id=ticket.id,
        project_id=project.id,
        version=version or "",
        branch_name=ticket.branch_name,
        commit_sha=commit_sha or ticket.base_commit,
        status=status,
        url=url,
        notes=notes,
        deployed_at=now_ms(),
    )
    db.add(row)
    ticket.deployment_version = version or ticket.deployment_version
    review = db.query(PostDeploymentReview).filter_by(project_id=project.id).first()
    if review is not None:
        review.deployment_status = "deployed" if status == "deployed" else status
        review.production_version = version or review.production_version
        review.last_deployment_at = row.deployed_at
        if url:
            review.deployment_url = url
    _add_event(db, ticket, f"deployment_{status}", actor=actor,
               detail=notes or f"Deployment {version} recorded ({status}).",
               payload={"version": version, "status": status, "url": url,
                        "commit": row.commit_sha, "branch": row.branch_name})
    db.commit()
    db.refresh(row)
    return row


def deploy_ticket(db: Session, ticket: Ticket, project: Project, *, actor: str) -> dict[str, Any]:
    """Deploy the approved change through the established Docker process."""
    if ticket.status not in {"ready_for_review", "resolved"}:
        raise ValueError("ticket must be ready for review and verified before deployment")
    if not ticket.verified:
        raise ValueError("ticket must pass verification before deployment")
    from ..deployment import service as deployment_service

    root = deployment_service.workspace_root(project)
    if root is None:
        raise RuntimeError("project workspace not found")
    compose = deployment_service.find_compose_file(root)
    if compose is None:
        raise RuntimeError("docker-compose.yml not found in the project workspace")
    if not deployment_service.compose_available():
        raise RuntimeError("Docker Compose is not available on this host")
    result = deployment_service.run_action(project, "rebuild", db, actor_id=actor)
    version = deployment_service.inspect(project, db).get("version") or f"{ticket.ticket_key}-{now_ms()}"
    deployment = record_deployment(
        db, ticket, project, version=str(version),
        status="deployed" if result.get("ok") else "failed",
        notes=f"Docker Compose rebuild {'succeeded' if result.get('ok') else 'failed'}.",
        actor=actor,
    )
    if not result.get("ok"):
        raise RuntimeError(f"deployment failed: {result.get('output', '')[-500:]}")
    return {"deployment": serialize_deployment(deployment), "result": result}


# ---------------------------------------------------------------------------
# Ticket creation and incremental workflow
# ---------------------------------------------------------------------------


def _next_ticket_number(db: Session) -> int:
    current = db.query(func.max(Ticket.ticket_number)).scalar() or 100
    return int(current) + 1


def _agent_by_key(db: Session, key: str) -> Optional[Agent]:
    return db.query(Agent).filter_by(agent_key=key).first()


def _infer_development_owner(ticket: Ticket) -> tuple[str, str]:
    text_blob = " ".join([
        ticket.title or "", ticket.description or "",
        ticket.steps_to_reproduce or "", ticket.actual_behaviour or "",
    ]).lower()
    if ticket.category == "security":
        return "app-security-auditor", "security"
    if ticket.category == "deployment":
        return "deployment-engineer", "devops"
    if ticket.category == "documentation":
        return "technical-writer", "documentation"
    if ticket.category == "new_feature":
        return "product-manager", "management"
    if any(word in text_blob for word in ("css", "ui ", " ui", "screen", "layout", "react", "frontend", "button", "page")):
        return "frontend-developer", "development"
    if any(word in text_blob for word in ("database", "sql", "schema", "migration", "table")):
        return "database-developer", "development"
    if any(word in text_blob for word in ("api", "endpoint", "integration", "webhook")):
        return "integration-engineer", "development"
    return CATEGORY_OWNER.get(ticket.category, ("backend-developer", "development"))


def _ticket_brief(ticket: Ticket, project: Project) -> str:
    return (
        f"Ticket {ticket.ticket_key} — {ticket.title}\n"
        f"Project: {project.name} ({project.id})\n"
        f"Category: {category_label(ticket.category)} | Priority: {ticket.priority} | "
        f"Environment: {ticket.environment}\n"
        f"Reported by: {ticket.reported_by or 'user'}\n\n"
        f"Description:\n{ticket.description or '(none)'}\n\n"
        f"Steps to reproduce:\n{ticket.steps_to_reproduce or '(none)'}\n\n"
        f"Expected behaviour:\n{ticket.expected_behaviour or '(none)'}\n\n"
        f"Actual behaviour:\n{ticket.actual_behaviour or '(none)'}\n"
    )


def _make_task(db: Session, project: Project, ticket: Ticket, *, suffix: str,
               title: str, description: str, task_type: str,
               agent_key: str, depends_on: Iterable[str] = (),
               priority: Optional[str] = None) -> Task:
    key = f"{ticket.ticket_key}-{suffix}"
    existing = db.query(Task).filter_by(project_id=project.id, task_key=key).first()
    if existing is not None:
        return existing
    agent = _agent_by_key(db, agent_key)
    task = create_task(
        db,
        project_id=project.id,
        task_key=key,
        title=title,
        description=description,
        assigned_agent_id=agent.id if agent else None,
        department_id=agent.department_id if agent else None,
        priority=priority or ticket.priority,
        phase=TICKET_PHASE,
        depends_on_keys=depends_on,
    )
    task.type = task_type
    task.definition_of_done = (
        "Change is implemented on the ticket branch, applicable tests pass, and the "
        "report links verification output. Do not restart the original project workflow."
    )
    db.commit()
    db.refresh(task)
    return task


def start_ticket_workflow(db: Session, ticket: Ticket, project: Project,
                          *, actor: str = "project-manager", rework: bool = False) -> list[Task]:
    """Create the minimal incremental workflow for a ticket.

    A small fix gets analysis -> change -> tests -> regression/review -> deploy
    verification. A major change (architecture/multi-module) additionally gets
    an architecture review task and broader regression testing.
    """
    brief = _ticket_brief(ticket, project)
    existing = db.query(Task).filter(
        Task.project_id == project.id, Task.task_key.like(f"{ticket.ticket_key}-%")
    ).count()
    iteration = ticket.reopened_count if rework else 0
    suffix = f"r{iteration}" if iteration else ""

    def keyed(name: str) -> str:
        return f"{name}-{suffix}" if suffix else name

    created: list[Task] = []
    analysis_key = keyed("analysis")
    analysis_agent = "cto" if ticket.is_major else "product-manager"
    analysis = _make_task(
        db, project, ticket,
        suffix=analysis_key,
        title=f"{ticket.ticket_key} analysis and impact assessment",
        description=(
            f"{brief}\n"
            "Read the ticket, retrieve the original project requirements, architecture "
            "and technical documentation, identify the affected functionality and the "
            "responsible agent, and assess impact/dependencies. Record whether this is "
            "a small incremental change or a major change requiring architecture review."
        ),
        task_type="management",
        agent_key=analysis_agent,
    )
    created.append(analysis)

    dev_agent_key, dev_type = _infer_development_owner(ticket)
    dev_depends = [analysis_key]
    if ticket.is_major:
        architecture = _make_task(
            db, project, ticket,
            suffix=keyed("architecture"),
            title=f"{ticket.ticket_key} architecture/impact review",
            description=(
                f"{brief}\n"
                "Assess the architectural impact across modules, update the technical "
                "design if required, and list the modules that need broader regression "
                "testing. Do not redesign unaffected areas."
            ),
            task_type="architecture",
            agent_key="solution-architect",
            depends_on=[analysis_key],
        )
        created.append(architecture)
        dev_depends = [keyed("architecture")]

    dev = _make_task(
        db, project, ticket,
        suffix=keyed("dev"),
        title=f"{ticket.ticket_key} implement: {ticket.title}",
        description=(
            f"{brief}\n"
            f"Implement ONLY the requested change on branch `{ticket.branch_name or branch_name_for(ticket)}`. "
            "Reference the ticket ID in every commit message, preserve existing behaviour, "
            "and report modified files plus real test/verification output."
        ),
        task_type=dev_type,
        agent_key=dev_agent_key,
        depends_on=dev_depends,
    )
    created.append(dev)
    ticket.development_task_id = dev.id
    ticket.assigned_agent_id = dev.assigned_agent_id

    test_agent = "regression-tester" if ticket.category in {
        "bug", "feature_change", "security", "performance"} else "functional-tester"
    test = _make_task(
        db, project, ticket,
        suffix=keyed("test"),
        title=f"{ticket.ticket_key} functional and regression tests",
        description=(
            f"{brief}\n"
            "Execute the applicable automated and manual tests for the changed modules, "
            "record pass/fail output, and confirm the reported behaviour is fixed. "
            "Resolved status is only allowed after verification."
        ),
        task_type="testing",
        agent_key=test_agent,
        depends_on=[keyed("dev")],
    )
    created.append(test)

    regression_keys = [keyed("test")]
    if ticket.category in {"bug", "security", "performance", "feature_change"} or ticket.is_major:
        regression = _make_task(
            db, project, ticket,
            suffix=keyed("regression"),
            title=f"{ticket.ticket_key} regression coverage",
            description=(
                f"{brief}\n"
                "Add or update regression tests for this defect/change so it cannot "
                "recur. Run the affected regression suites and report results."
            ),
            task_type="testing",
            agent_key="regression-tester",
            depends_on=[keyed("test")],
        )
        created.append(regression)
        regression_keys = [keyed("regression")]

    review = _make_task(
        db, project, ticket,
        suffix=keyed("review"),
        title=f"{ticket.ticket_key} code review",
        description=(
            f"{brief}\n"
            "Review the ticket branch diff for correctness, security and regressions. "
            "Reject the change back to the development agent if the quality gate fails."
        ),
        task_type="security" if ticket.category == "security" else "management",
        agent_key="security-manager" if ticket.category == "security" else "cto",
        depends_on=regression_keys,
    )
    created.append(review)

    deploy = _make_task(
        db, project, ticket,
        suffix=keyed("verify"),
        title=f"{ticket.ticket_key} deploy and verify",
        description=(
            f"{brief}\n"
            "Deploy the approved change through the established Docker Compose process "
            "without overwriting the original production record, record the deployment "
            "version, and verify the fix/requested modification end to end."
        ),
        task_type="release",
        agent_key="release-manager",
        depends_on=[keyed("review")],
    )
    created.append(deploy)

    _add_event(
        db, ticket, "workflow_started" if not rework else "rework_started", actor=actor,
        detail=(
            f"Incremental workflow created: {len(created)} tasks "
            f"({', '.join(t.task_key for t in created)})."
        ),
        payload={"tasks": [t.task_key for t in created], "major": bool(ticket.is_major)},
    )
    if ticket.status in {"open", "reopened"} and "analysing" in TICKET_TRANSITIONS.get(ticket.status, ()):
        _set_status(db, ticket, "analysing", actor=actor, detail="Workflow analysis started.")
    if ticket.status == "analysing":
        _set_status(db, ticket, "assigned", actor=actor,
                    detail=f"Assigned to {dev_agent_key}.")
    db.commit()
    return created


def create_ticket(db: Session, project: Project, *, title: str, description: str = "",
                  category: str = "bug", priority: str = "medium",
                  environment: str = "production", steps_to_reproduce: str = "",
                  expected_behaviour: str = "", actual_behaviour: str = "",
                  reported_by: str = "", is_major: Optional[bool] = None,
                  actor: str = "user") -> Ticket:
    if category not in TICKET_CATEGORIES:
        raise ValueError(f"invalid ticket category: {category}")
    if priority not in TICKET_PRIORITIES:
        raise ValueError(f"invalid ticket priority: {priority}")
    if environment not in TICKET_ENVIRONMENTS:
        raise ValueError(f"invalid ticket environment: {environment}")
    if not (title or "").strip():
        raise ValueError("ticket title is required")
    if project.status != "completed":
        raise ValueError("tickets can only be raised against completed projects")

    org = ensure_project_organisation(db, project)
    ensure_review(db, project)
    number = _next_ticket_number(db)
    major = bool(is_major) if is_major is not None else (
        category in MAJOR_CATEGORIES and priority in {"high", "critical"}
    )
    ticket = Ticket(
        id=new_id("tkt"),
        ticket_key=f"POST-{number}",
        ticket_number=number,
        organisation_id=org.id,
        project_id=project.id,
        title=title.strip(),
        description=description,
        category=category,
        priority=priority,
        environment=environment,
        steps_to_reproduce=steps_to_reproduce,
        expected_behaviour=expected_behaviour,
        actual_behaviour=actual_behaviour,
        reported_by=reported_by or actor,
        status="open",
        is_major=major,
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)
    _add_event(db, ticket, "created", actor=actor,
               detail=f"Ticket raised against {project.name}.",
               payload={"category": category, "priority": priority, "environment": environment,
                        "organisation_id": org.id})
    prepare_ticket_branch(db, ticket, project)
    try:
        start_ticket_workflow(db, ticket, project, actor="project-manager")
    except Exception as exc:  # noqa: BLE001 — ticket must survive workflow errors
        _add_event(db, ticket, "workflow_failed", actor="system",
                   detail=f"Automatic workflow could not start: {exc}")
        db.commit()
    emit(db, "ticket.created",
         f"{ticket.ticket_key} raised: {ticket.title}",
         project_id=project.id, payload={"ticket_id": ticket.id, "category": category,
                                         "priority": priority, "organisation_id": org.id},
         commit=True)
    _eventless_audit(db, "ticket.created", project, after={
        "ticket_id": ticket.id, "ticket_key": ticket.ticket_key,
        "category": category, "priority": priority,
    }, actor=actor, entity_id=ticket.id)
    return ticket


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


def _add_event(db: Session, ticket: Ticket, action: str, *, actor: str = "system",
               detail: str = "", from_status: Optional[str] = None,
               to_status: Optional[str] = None, payload: Optional[dict] = None) -> TicketEvent:
    event = TicketEvent(
        id=new_id("tev"),
        ticket_id=ticket.id,
        action=action,
        from_status=from_status,
        to_status=to_status,
        actor=actor,
        detail=detail,
        payload=payload or {},
    )
    db.add(event)
    return event


def _set_status(db: Session, ticket: Ticket, to_status: str, *, actor: str,
                detail: str = "") -> None:
    old = ticket.status
    ticket.status = to_status
    if to_status == "resolved":
        ticket.resolved_at = now_ms()
    elif to_status == "closed":
        ticket.closed_at = now_ms()
    db.add(TicketEvent(
        id=new_id("tev"), ticket_id=ticket.id, action="status_changed",
        from_status=old, to_status=to_status, actor=actor, detail=detail,
    ))


def transition_ticket(db: Session, ticket: Ticket, to_status: str, *, actor: str,
                      detail: str = "") -> Ticket:
    if to_status not in TICKET_STATUSES:
        raise ValueError(f"invalid ticket status: {to_status}")
    allowed = TICKET_TRANSITIONS.get(ticket.status, ())
    if to_status not in allowed:
        raise ValueError(f"cannot move ticket from '{ticket.status}' to '{to_status}'")
    if to_status == "resolved":
        raise ValueError("use the resolve action; a ticket cannot be resolved without verification")
    _set_status(db, ticket, to_status, actor=actor, detail=detail)
    db.commit()
    db.refresh(ticket)
    emit(db, "ticket.status", f"{ticket.ticket_key}: {ticket.status}",
         project_id=ticket.project_id,
         payload={"ticket_id": ticket.id, "status": ticket.status}, commit=True)
    _eventless_audit(db, "ticket.status_changed", None, entity_id=ticket.id,
                     after={"status": ticket.status}, actor=actor)
    return ticket


def verify_ticket(db: Session, ticket: Ticket, *, tests: list[dict[str, Any]],
                  passed: bool, notes: str, actor: str) -> Ticket:
    if not tests:
        raise ValueError("verification requires at least one recorded test result")
    payload = {
        "passed": bool(passed),
        "notes": notes,
        "tests": tests,
        "verified_by": actor,
        "verified_at": now_ms(),
    }
    ticket.verification = payload
    ticket.verified = bool(passed)
    ticket.verified_at = now_ms() if passed else None
    if passed and ticket.status == "under_testing":
        _set_status(db, ticket, "ready_for_review", actor=actor,
                    detail="Tests passed; awaiting review/resolution.")
    _add_event(db, ticket, "verified" if passed else "verification_failed", actor=actor,
               detail=notes or ("Verification passed." if passed else "Verification failed."),
               payload=payload)
    db.commit()
    db.refresh(ticket)
    emit(db, "ticket.verified",
         f"{ticket.ticket_key} verification {'passed' if passed else 'failed'}",
         project_id=ticket.project_id, payload={"ticket_id": ticket.id, "passed": bool(passed)},
         commit=True)
    return ticket


def resolve_ticket(db: Session, ticket: Ticket, *, resolution: str, actor: str) -> Ticket:
    if ticket.status != "ready_for_review":
        raise ValueError("ticket must be ready for review before it can be resolved")
    if not ticket.verified:
        raise ValueError("ticket cannot be resolved until the fix passes verification")
    if not (resolution or "").strip():
        raise ValueError("a resolution summary is required")
    ticket.resolution = resolution.strip()
    _set_status(db, ticket, "resolved", actor=actor, detail=resolution.strip())
    db.commit()
    db.refresh(ticket)
    emit(db, "ticket.resolved", f"{ticket.ticket_key} resolved", project_id=ticket.project_id,
         payload={"ticket_id": ticket.id}, commit=True)
    _eventless_audit(db, "ticket.resolved", None, entity_id=ticket.id,
                     after={"resolution": ticket.resolution}, actor=actor)
    return ticket


def close_ticket(db: Session, ticket: Ticket, *, actor: str, note: str = "") -> Ticket:
    if ticket.status != "resolved":
        raise ValueError("only a resolved ticket can be closed")
    _set_status(db, ticket, "closed", actor=actor, detail=note or "Closed by user.")
    db.commit()
    db.refresh(ticket)
    return ticket


def reopen_ticket(db: Session, ticket: Ticket, *, reason: str, actor: str) -> Ticket:
    if ticket.status not in {"resolved", "closed", "ready_for_review"}:
        raise ValueError("only a resolved, closed or ready-for-review ticket can be reopened")
    if not (reason or "").strip():
        raise ValueError("a reopen reason is required")
    ticket.reopened_count = (ticket.reopened_count or 0) + 1
    ticket.verified = False
    ticket.verified_at = None
    ticket.resolution = ""
    ticket.resolved_at = None
    ticket.closed_at = None
    _set_status(db, ticket, "reopened", actor=actor, detail=reason.strip())
    db.commit()
    project = db.query(Project).filter_by(id=ticket.project_id).first()
    if project is not None:
        start_ticket_workflow(db, ticket, project, actor=actor, rework=True)
    emit(db, "ticket.reopened", f"{ticket.ticket_key} reopened", project_id=ticket.project_id,
         payload={"ticket_id": ticket.id, "reason": reason[:300]}, commit=True)
    return ticket


def reject_ticket(db: Session, ticket: Ticket, *, reason: str, actor: str) -> Ticket:
    if not (reason or "").strip():
        raise ValueError("a documented justification is required to reject a ticket")
    if ticket.status == "closed":
        raise ValueError("a closed ticket cannot be rejected")
    ticket.rejection_reason = reason.strip()
    _set_status(db, ticket, "rejected", actor=actor, detail=reason.strip())
    db.commit()
    db.refresh(ticket)
    emit(db, "ticket.rejected", f"{ticket.ticket_key} rejected", project_id=ticket.project_id,
         payload={"ticket_id": ticket.id, "reason": reason[:300]}, commit=True)
    return ticket


# ---------------------------------------------------------------------------
# Orchestrator integration
# ---------------------------------------------------------------------------


def on_task_completed(db: Session, task: Task) -> None:
    """Advance the linked ticket when one of its workflow tasks completes."""
    if task.phase != TICKET_PHASE:
        return
    tickets = db.query(Ticket).filter_by(project_id=task.project_id).all()
    ticket = next((t for t in tickets if task.task_key.startswith(f"{t.ticket_key}-")), None)
    if ticket is None:
        return
    suffix = task.task_key[len(ticket.ticket_key) + 1:]
    base = re.sub(r"-r\d+$", "", suffix)
    target: Optional[str] = None
    if base == "analysis":
        target = "assigned"
    elif base in {"architecture", "dev"}:
        target = "in_progress"
    elif base in {"test", "regression"}:
        target = "under_testing"
    elif base == "review":
        target = "ready_for_review"
    elif base == "verify":
        target = "ready_for_review"
    if target and target in TICKET_TRANSITIONS.get(ticket.status, ()):
        _set_status(db, ticket, target, actor="orchestrator",
                    detail=f"Workflow task {task.task_key} completed.")
    _add_event(db, ticket, "workflow_task_completed", actor="orchestrator",
               detail=f"{task.task_key} completed: {(task.summary or '')[:300]}",
               payload={"task_key": task.task_key, "task_id": task.id})
    db.commit()


def active_ticket_project_ids(db: Session) -> set[str]:
    rows = (db.query(Ticket.project_id)
            .filter(Ticket.status.in_(list(TICKET_ACTIVE_STATUSES)))
            .distinct().all())
    return {r[0] for r in rows}


# ---------------------------------------------------------------------------
# Learning loop
# ---------------------------------------------------------------------------


def record_root_cause(db: Session, ticket: Ticket, *, category: str, root_cause: str,
                      actor: str) -> Ticket:
    if category not in {
        "missed_requirement", "implementation_defect", "design_problem", "testing_gap", "unknown"
    }:
        raise ValueError(f"invalid root cause category: {category}")
    ticket.root_cause_category = category
    ticket.root_cause = root_cause
    project = db.query(Project).filter_by(id=ticket.project_id).first()
    if project is not None:
        _write_knowledge(db, ticket, project)
        # Add regression coverage for defect classes where it is appropriate.
        if category in {"implementation_defect", "testing_gap"}:
            key = f"{ticket.ticket_key}-regression-test"
            exists = db.query(Task).filter_by(project_id=project.id, task_key=key).first()
            if exists is None:
                agent = _agent_by_key(db, "regression-tester")
                task = create_task(
                    db, project_id=project.id, task_key=key,
                    title=f"{ticket.ticket_key} add regression test",
                    description=(
                        f"Add a regression test for {ticket.ticket_key} ({category}). "
                        f"Root cause: {root_cause}"
                    ),
                    assigned_agent_id=agent.id if agent else None,
                    department_id=agent.department_id if agent else None,
                    priority=ticket.priority, phase=TICKET_PHASE,
                )
                task.type = "testing"
                db.commit()
                ticket.learning_applied = True
    _add_event(db, ticket, "root_cause_recorded", actor=actor,
               detail=f"{category}: {root_cause[:400]}", payload={"category": category})
    db.commit()
    db.refresh(ticket)
    return ticket


def _write_knowledge(db: Session, ticket: Ticket, project: Project) -> None:
    if not project.workspace_path:
        return
    root = Path(project.workspace_path)
    try:
        target = root / KNOWLEDGE_DIR / f"{ticket.ticket_key}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            f"# {ticket.ticket_key}: {ticket.title}\n\n"
            f"- Category: {category_label(ticket.category)}\n"
            f"- Root cause: {ticket.root_cause_category}\n"
            f"- Detail: {ticket.root_cause}\n"
            f"- Ticket status: {ticket.status}\n"
            f"- Verification: {(ticket.verification or {}).get('notes', 'not verified')}\n\n"
            "This note is project knowledge only. Organisation-wide agent instructions "
            "are never changed from a single unverified complaint.\n",
            encoding="utf-8",
        )
        rel = (KNOWLEDGE_DIR / f"{ticket.ticket_key}.md").as_posix()
        doc = db.query(ProjectDocument).filter_by(project_id=project.id, path=rel).first()
        if doc is None:
            doc = ProjectDocument(
                id=new_id("doc"), project_id=project.id, kind="other",
                title=f"Post-deployment learning: {ticket.ticket_key}",
                path=rel, status="final", phase=TICKET_PHASE,
            )
            db.add(doc)
        doc.version = (doc.version or 1) + (0 if doc.id is None else 1)
    except OSError:
        pass


def learning_summary(db: Session, organisation_id: Optional[str] = None) -> dict[str, Any]:
    q = db.query(Ticket).filter(Ticket.root_cause_category.isnot(None))
    if organisation_id:
        q = q.filter(Ticket.organisation_id == organisation_id)
    rows = q.all()
    by_category: dict[str, int] = {}
    for row in rows:
        by_category[row.root_cause_category] = by_category.get(row.root_cause_category, 0) + 1
    recurring = [
        {"category": cat, "occurrences": count,
         "recommendation": (
             "Review the relevant agent instructions and quality gate for a recurring "
             "pattern before changing organisation-wide behaviour."
         )}
        for cat, count in sorted(by_category.items(), key=lambda kv: kv[1], reverse=True)
        if count >= 3
    ]
    return {
        "analysed_tickets": len(rows),
        "by_category": by_category,
        "recurring_patterns": recurring,
        "policy": (
            "Global agent instructions are never changed automatically from a single "
            "unverified complaint; recurring patterns are reviewed by the organisation."
        ),
    }


# ---------------------------------------------------------------------------
# Project post-deployment summary
# ---------------------------------------------------------------------------


def project_post_deployment(db: Session, project: Project) -> dict[str, Any]:
    org = ensure_project_organisation(db, project)
    review = ensure_review(db, project)
    tickets = (db.query(Ticket).filter_by(project_id=project.id)
               .order_by(Ticket.created_at.desc()).all())
    deployments = (db.query(TicketDeployment).filter_by(project_id=project.id)
                   .order_by(TicketDeployment.deployed_at.desc()).limit(20).all())
    events = (db.query(TicketEvent)
              .join(Ticket, Ticket.id == TicketEvent.ticket_id)
              .filter(Ticket.project_id == project.id)
              .order_by(TicketEvent.created_at.desc()).limit(20).all())

    deployment: dict[str, Any] = {}
    try:
        from ..deployment import service as deployment_service
        deployment = deployment_service.inspect(project, db)
    except Exception as exc:  # noqa: BLE001 — dashboard must still render
        deployment = {"error": str(exc)[:300], "urls": {}, "version": "unversioned"}

    urls = deployment.get("urls") or {}
    last = deployment.get("last_deployment") or {}
    if review.deployment_url is None and urls.get("frontend"):
        review.deployment_url = urls["frontend"]
    if review.production_version is None:
        review.production_version = deployment.get("version")
    if review.deployment_status in {"unknown", None}:
        review.deployment_status = "deployed" if last.get("ok") else "not_deployed"
    if review.last_deployment_at is None and last.get("at"):
        review.last_deployment_at = last["at"]
    db.commit()

    return {
        "organisation": {"id": org.id, "name": org.name, "slug": org.slug},
        "project": {
            "id": project.id, "name": project.name, "slug": project.slug,
            "status": project.status, "progress_pct": project.progress_pct,
            "workspace_path": project.workspace_path,
            "github_repo_url": project.github_repo_url,
        },
        "review": serialize_review(review, project, db),
        "deployment": {
            "status": review.deployment_status,
            "url": review.deployment_url,
            "frontend_url": urls.get("frontend"),
            "api_docs_url": urls.get("api_docs"),
            "production_version": review.production_version,
            "last_deployment_at": review.last_deployment_at,
            "compose_file": deployment.get("compose_file"),
            "compose_available": deployment.get("compose_available"),
            "blockers": deployment.get("blockers", []),
        },
        "completion_date": review.completion_date,
        "maintenance_status": maintenance_status(tickets),
        "ticket_counts": ticket_counts(db, project.id, tickets),
        "tickets": [serialize_ticket(db, t) for t in tickets],
        "deployment_history": [serialize_deployment(d) for d in deployments],
        "latest_modifications": [serialize_event(e) for e in events],
    }


def overview(db: Session, organisation_id: Optional[str] = None) -> dict[str, Any]:
    org = ensure_default_organisation(db)
    orgs = db.query(Organisation).order_by(Organisation.created_at).all()
    projects_q = db.query(Project).filter(Project.status == "completed")
    if organisation_id:
        projects_q = projects_q.filter(Project.organisation_id == organisation_id)
    projects = projects_q.order_by(Project.updated_at.desc()).all()

    project_rows = []
    all_tickets: list[Ticket] = []
    for project in projects:
        rows = db.query(Ticket).filter_by(project_id=project.id).all()
        all_tickets.extend(rows)
        review = db.query(PostDeploymentReview).filter_by(project_id=project.id).first()
        recent_events = (db.query(TicketEvent)
                         .join(Ticket, Ticket.id == TicketEvent.ticket_id)
                         .filter(Ticket.project_id == project.id)
                         .order_by(TicketEvent.created_at.desc()).limit(5).all())
        deployments = (db.query(TicketDeployment).filter_by(project_id=project.id)
                       .order_by(TicketDeployment.deployed_at.desc()).limit(5).all())
        project_rows.append({
            "id": project.id,
            "name": project.name,
            "slug": project.slug,
            "status": project.status,
            "organisation_id": project.organisation_id or org.id,
            "organisation_name": _org_name(db, project.organisation_id or org.id),
            "workspace_path": project.workspace_path,
            "review_status": review.status if review else "pending",
            "deployment_status": review.deployment_status if review else "unknown",
            "deployment_url": review.deployment_url if review else None,
            "production_version": review.production_version if review else None,
            "last_deployment_at": review.last_deployment_at if review else None,
            "maintenance_status": maintenance_status(rows),
            "ticket_counts": ticket_counts(db, project.id, rows),
            "completion_date": (review.completion_date if review else project.updated_at),
            "latest_modifications": [serialize_event(e) for e in recent_events],
            "deployment_history": [serialize_deployment(d) for d in deployments],
        })
    ticket_q = db.query(Ticket).order_by(Ticket.created_at.desc())
    if organisation_id:
        ticket_q = ticket_q.filter(Ticket.organisation_id == organisation_id)
    all_tickets = ticket_q.all()
    return {
        "organisations": [{"id": o.id, "name": o.name, "slug": o.slug, "status": o.status} for o in orgs],
        "projects": project_rows,
        "tickets": [serialize_ticket(db, t) for t in all_tickets],
        "maintenance_status": maintenance_status(all_tickets),
        "counts": ticket_counts(db, "", all_tickets) | {"projects": len(project_rows)},
    }


# ---------------------------------------------------------------------------
# Attachments
# ---------------------------------------------------------------------------

ALLOWED_ATTACHMENT_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf", ".txt", ".log",
    ".json", ".md", ".csv", ".zip",
}
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024


def attachment_root(project: Project, ticket: Ticket) -> Path:
    base = Path(project.workspace_path) if project.workspace_path else Path.cwd()
    return base / ATTACHMENT_DIR / ticket.ticket_key / "attachments"


def save_attachment(db: Session, ticket: Ticket, project: Project, filename: str,
                    content: bytes, content_type: Optional[str], actor: str) -> dict[str, Any]:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name or "attachment")
    suffix = Path(safe).suffix.lower()
    if suffix not in ALLOWED_ATTACHMENT_SUFFIXES:
        raise ValueError(f"attachment type not allowed: {suffix or 'unknown'}")
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise ValueError("attachment is larger than 10 MB")
    root = attachment_root(project, ticket)
    root.mkdir(parents=True, exist_ok=True)
    stored = f"{new_id('att')}{suffix}"
    target = root / stored
    target.write_bytes(content)
    meta = {
        "name": safe,
        "stored_name": stored,
        "size": len(content),
        "content_type": content_type or "",
        "uploaded_at": now_ms(),
        "uploaded_by": actor,
    }
    ticket.attachments = list(ticket.attachments or []) + [meta]
    _add_event(db, ticket, "attachment_added", actor=actor, detail=safe)
    db.commit()
    return meta


def attachment_path(project: Project, ticket: Ticket, stored_name: str) -> Path:
    root = attachment_root(project, ticket)
    target = (root / Path(stored_name).name).resolve()
    if not str(target).startswith(str(root.resolve())) or not target.is_file():
        raise FileNotFoundError(stored_name)
    return target


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def _eventless_audit(db: Session, action: str, project: Optional[Project], *,
                     actor: str, after: Optional[dict] = None,
                     before: Optional[dict] = None, entity_id: Optional[str] = None) -> None:
    audit(
        db, action, actor_type="human" if actor and actor not in ("system", "orchestrator") else "system",
        actor_id=actor, entity_type="ticket" if entity_id else ("project" if project else None),
        entity_id=entity_id or (project.id if project else None),
        before=before, after=after, commit=True,
    )
