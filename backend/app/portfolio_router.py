"""Read-only portfolio summary for dashboards and project lists.

Reuses the Phase 7 repository verification and Phase 6 quality engine to show
per-project repository and quality gate posture without mutating state or
writing audit rows.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .db import get_db
from .models import Project
from .orchestrator.stages import STAGES
from .quality import evaluate_quality_gates, gate_passed
from .repository import repository_configured, repository_verification

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"])
log = logging.getLogger(__name__)

STAGE_KEYS = {stage.key: index for index, stage in enumerate(STAGES, start=1)}


@router.get("/overview")
def portfolio_overview(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Per-project repository and quality posture plus problem counts."""
    projects = db.query(Project).order_by(Project.updated_at.desc()).all()
    items: dict[str, dict[str, Any]] = {}
    repository_problems = 0
    quality_gate_failures = 0

    for project in projects:
        phase_number = STAGE_KEYS.get(project.status or "")
        configured = False
        item: dict[str, Any] = {
            "project_id": project.id,
            "phase_number": phase_number,
            "phase_key": STAGES[phase_number - 1].key if phase_number else None,
            "repository_configured": False,
            "repository_status": "not_applicable",
            "repository_stale": False,
            "repository_reasons": [],
            "repository_branch": project.github_working_branch or project.github_default_branch,
            "repository_head_sha": None,
            "repository_pinned_sha": None,
            "quality_ok": None,
            "failed_gates": [],
        }
        try:
            configured = repository_configured(project)
            item["repository_configured"] = configured
            if configured:
                snapshot = repository_verification(db, project, phase_number)
                identity = snapshot.get("repository") or {}
                status = str(identity.get("status") or "pending")
                # A configured repository is never "not_applicable"; an
                # unconfigured legacy project is never "verified".
                if status == "pending":
                    status = "pending"
                item["repository_status"] = status
                item["repository_stale"] = bool(identity.get("stale"))
                item["repository_reasons"] = list(identity.get("reasons") or [])[:5]
                item["repository_branch"] = (
                    identity.get("current_branch")
                    or identity.get("configured_branch")
                    or item["repository_branch"]
                )
                item["repository_head_sha"] = identity.get("head_sha")
                item["repository_pinned_sha"] = identity.get("pinned_commit_sha")
            if phase_number:
                gates = evaluate_quality_gates(db, project, phase_number)
                failed = [
                    {
                        "key": gate.get("key"),
                        "status": gate.get("status"),
                        "applicable": gate.get("applicable", True),
                        "details": gate.get("details") or "",
                    }
                    for gate in gates
                    if not gate_passed(gate)
                ]
                item["quality_ok"] = not failed
                item["failed_gates"] = failed
                if failed:
                    quality_gate_failures += 1
        except Exception:  # noqa: BLE001 - one unreadable project must not break the dashboard
            log.exception("portfolio overview failed for project %s", project.id)
            # Never return raw exception text: it can contain local paths, SQL or internals.
            item["error"] = "overview unavailable"
        if item["repository_status"] in ("failed", "blocked", "stale"):
            repository_problems += 1
        items[project.id] = item

    return {
        "projects": items,
        "counts": {
            "projects": len(projects),
            "repository_problems": repository_problems,
            "quality_gate_failures": quality_gate_failures,
        },
    }
