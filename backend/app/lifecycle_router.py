"""Read-only lifecycle phase catalogue for the console.

Exposes the eight backend stages exactly as the orchestrator defines them so
the frontend never hardcodes phase names, ordering or task templates.
"""

from __future__ import annotations

from fastapi import APIRouter

from .orchestrator.stages import STAGES, TEMPLATES

router = APIRouter(prefix="/api", tags=["lifecycle"])

# Honest, short descriptions derived from the actual stage task templates.
PHASE_DESCRIPTIONS: dict[str, str] = {
    "analysis": "Discover requirements from the connected repository, extract FR/NFR, scope and roadmap, and consolidate the final SRS.",
    "architecture": "Design the system architecture, API contract, database schema and UI specification, then produce the machine-readable development plan.",
    "development": "Implement the planned development tasks from architecture/dev-plan.json against the pinned repository checkout.",
    "qa": "Run the real test suite, regression checks and deployment acceptance validation, and record results and defects.",
    "security": "Audit the implementation for security issues and independently review code for insecure patterns.",
    "documentation": "Write user, technical and API documentation from what was actually built.",
    "deployment_prep": "Produce deployment instructions, the Docker Compose deployment package and database operations runbooks.",
    "release_review": "Run the CTO final implementation review, produce the delivery report and verify the deployment package.",
}


@router.get("/lifecycle/phases")
def lifecycle_phases() -> list[dict]:
    """Return all eight phases with their task templates and requirements."""
    out: list[dict] = []
    for index, stage in enumerate(STAGES, start=1):
        templates = TEMPLATES.get(stage.key, [])
        out.append({
            "phase_number": index,
            "key": stage.key,
            "label": stage.label,
            "description": PHASE_DESCRIPTIONS.get(stage.key, ""),
            "next_key": stage.next_key,
            "is_final": stage.next_key is None,
            "task_templates": [
                {
                    "task_key": tpl.key,
                    "title": tpl.title,
                    "agent": tpl.agent,
                    "type": tpl.type,
                    "depends_on": list(tpl.depends_on),
                    "definition_of_done": tpl.definition_of_done,
                }
                for tpl in templates
            ],
            "required_deliverables": [
                tpl.definition_of_done for tpl in templates if tpl.definition_of_done
            ],
        })
    return out
