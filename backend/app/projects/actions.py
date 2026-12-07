"""Centralised project lifecycle action policy.

The frontend imports the same rules (frontend/src/utils/projectActions.js).
Backend endpoints enforce them — hiding a button is never the only guard.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import Project, Task, TaskExecution

# Statuses in which execution may be paused. There are no awaiting-approval
# states: the autonomous hierarchy resolves work without blocking the project.
ACTIVE_STATUSES = {
    "analysis", "architecture", "development", "qa", "security",
    "documentation", "deployment_prep", "release_review",
}
PRE_SUBMISSION_STATUSES = {"draft", "awaiting_requirements"}
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
# Completed projects are the permanent delivery record for pause/resume, but
# the Product Owner may still delete one explicitly (audited).
HISTORY_LOCKED_STATUSES = {"completed"}


def is_terminal_project_status(status: str | None) -> bool:
    return (status or "") in TERMINAL_STATUSES


def effective_status(project: Project) -> str:
    return "paused" if project.paused_at else (project.status or "")


def has_running_execution(db: Session, project_id: str) -> bool:
    task_ids = db.query(Task.id).filter(Task.project_id == project_id)
    return (
        db.query(TaskExecution.id)
        .filter(TaskExecution.status == "running", TaskExecution.task_id.in_(task_ids))
        .first()
        is not None
    )


def can_pause_project(db: Session, project: Project) -> bool:
    status = effective_status(project)
    if status == "paused" or is_terminal_project_status(status):
        return False
    return status in ACTIVE_STATUSES


def can_resume_project(project: Project) -> bool:
    return effective_status(project) == "paused" and not is_terminal_project_status(project.status)


def can_delete_project(project: Project, *, strict: bool = True) -> bool:
    """Paused, failed, cancelled, pre-submission and completed projects are deletable.

    Deleting a completed project is an explicit, audited Product Owner action:
    it removes the project record and workspace, while append-only audit rows
    are retained. Pause/resume stay unavailable for completed projects.
    """
    status = effective_status(project)
    raw = (project.status or "").lower()
    if not strict:
        return True
    # Completed delivery history may be deleted deliberately, even if paused.
    if raw in HISTORY_LOCKED_STATUSES or status in HISTORY_LOCKED_STATUSES:
        return True
    if status == "paused":
        return True
    return status in PRE_SUBMISSION_STATUSES or status in {"failed", "cancelled"}


def requires_ceo_for_delete(project: Project) -> bool:
    """Retained for API compatibility. No human approval is required to delete."""
    return False


def available_actions(db: Session, project: Project) -> list[str]:
    actions = []
    if can_pause_project(db, project):
        actions.append("pause")
    if can_resume_project(project):
        actions.append("resume")
    if can_delete_project(project):
        # Never offer delete while an execution is still running; the endpoint
        # enforces the same guard.
        if effective_status(project) != "paused" or not has_running_execution(db, project.id):
            actions.append("delete")
    return actions
