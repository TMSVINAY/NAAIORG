"""Centralised project lifecycle action policy.

The frontend imports the same rules (frontend/src/utils/projectActions.js).
Backend endpoints enforce them — hiding a button is never the only guard.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import GitHubActivity, Project, Task, TaskExecution
from ..orchestrator.stages import STAGES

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


def _phase_completed_keys(db: Session, project_id: str) -> set[str]:
    rows = (db.query(GitHubActivity)
            .filter_by(project_id=project_id, event_type="phase.completed", event_status="ok")
            .all())
    return {(r.details or {}).get("phase_key") for r in rows if (r.details or {}).get("phase_key")}


def _phase_started_key(db: Session, project_id: str):
    row = (db.query(GitHubActivity)
           .filter_by(project_id=project_id, event_type="phase.started", event_status="ok")
           .order_by(GitHubActivity.created_at.desc()).first())
    return (row.details or {}).get("phase_key") if row else None


def next_phase_to_start(db: Session, project: Project):
    """(phase_number, stage_key) the user may start now, or None.

    Phase 1 is startable from onboarding. Any later phase requires the
    previous phase's explicit ``phase.completed`` record.
    """
    if project.paused_at or (project.status or "") in TERMINAL_STATUSES:
        return None
    if not getattr(project, "github_repo_url", None):
        return None
    if (project.status or "") in PRE_SUBMISSION_STATUSES:
        return (1, STAGES[0].key)
    idx = next((i for i, s in enumerate(STAGES) if s.key == project.status), None)
    if idx is None or idx + 1 >= len(STAGES):
        return None
    if STAGES[idx].key not in _phase_completed_keys(db, project.id):
        return None
    nxt = STAGES[idx + 1]
    return (idx + 2, nxt.key)


def available_actions(db: Session, project: Project) -> list[str]:
    actions = []
    nxt = next_phase_to_start(db, project)
    if nxt is not None:
        actions.append(f"phase_start:{nxt[0]}:{nxt[1]}")
    if (project.status or "") in ACTIVE_STATUSES and _phase_started_key(db, project.id) == project.status \
            and project.status not in _phase_completed_keys(db, project.id):
        idx = next((i for i, s in enumerate(STAGES) if s.key == project.status), None)
        if idx is not None:
            actions.append(f"phase_complete:{idx + 1}:{project.status}")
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
