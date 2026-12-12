"""Stage state machine + stage task generation (architecture-v2 §5.3/§6)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from ..activity import emit
from ..audit.service import audit
from ..models import Agent, Approval, Project, Task, TaskDependency, new_id
from ..org.catalog import AGENT_BY_KEY
from ..tasks.engine import create_task

# ---------------------------------------------------------------------------
# Stage definitions
# ---------------------------------------------------------------------------


@dataclass
class TaskTemplate:
    key: str
    title: str
    description: str
    agent: str
    type: str = "management"
    depends_on: list[str] = field(default_factory=list)
    definition_of_done: str = ""


@dataclass
class Stage:
    key: str                 # value stored in Project.status + Task.phase
    next_key: Optional[str]  # next stage key (None for terminal)
    label: str


# Stages advance automatically when their tasks are complete. There is no
# human approval gate between stages; the CTO/Decision Centre reviews outcomes
# asynchronously without blocking execution.
STAGES: list[Stage] = [
    Stage("analysis", "architecture", "Requirement Analysis"),
    Stage("architecture", "development", "Architecture & Planning"),
    Stage("development", "qa", "Development"),
    Stage("qa", "security", "Quality Assurance"),
    Stage("security", "documentation", "Security"),
    Stage("documentation", "deployment_prep", "Documentation"),
    Stage("deployment_prep", "release_review", "Deployment Preparation"),
    Stage("release_review", None, "Release Review"),
]
STAGE_BY_KEY = {s.key: s for s in STAGES}
LIVE_STATUSES = {s.key for s in STAGES}

# Historical statuses retired with the human approval workflow. They are
# normalised on read/write so old databases keep working without a gate.
LEGACY_STATUS_MAP = {
    "awaiting_analysis_approval": "analysis",
    "awaiting_architecture_approval": "architecture",
}


# ---------------------------------------------------------------------------
# Stage task templates (architecture-v2 §6)
# ---------------------------------------------------------------------------

def _t(key: str, title: str, agent: str, description: str, type: str,
       depends_on: Optional[list[str]] = None, dod: str = "") -> TaskTemplate:
    return TaskTemplate(key=key, title=title, description=description, agent=agent, type=type,
                        depends_on=depends_on or [], definition_of_done=dod)


TEMPLATES: dict[str, list[TaskTemplate]] = {
    "analysis": [
        _t("ANL-1", "Extract requirements into SRS draft", "product-manager",
           "Read every document in requirements/. Extract functional requirements (FR) and "
           "non-functional requirements (NFR), business rules, constraints, dependencies, "
           "ambiguities, contradictions, and missing information. Note complexity and effort "
           "estimates. Write requirements/srs-draft.md. For anything critical and unknown, do "
           "NOT invent an answer — list it under OPEN QUESTIONS.",
           "requirement",
           dod="requirements/srs-draft.md exists with structured FR/NFR + gaps + assumptions."),
        _t("ANL-2", "Validate business requirements and define scope", "product-manager",
           "Read requirements/srs-draft.md (and original docs). Validate business requirements, "
           "define in-scope/out-of-scope, identify significant scope risks, estimate effort, and "
           "write a development roadmap. Write product-management/scope.md.",
           "requirement", depends_on=["ANL-1"],
           dod="product-management/scope.md exists with scope, exclusions, roadmap, estimates."),
        _t("ANL-3", "Consolidate final SRS", "chief-ai-officer",
           "Read requirements/srs-draft.md, product-management/scope.md, and all original "
           "documents in requirements/. Produce the final structured Software Requirements "
           "Specification at requirements/srs.md: FRs, NFRs, constraints, dependencies, scope, "
           "complexity estimate, roadmap. Call out contradictions/ambiguities. Anything that "
           "cannot be decided from the approved requirements is listed under OPEN QUESTIONS and "
           "resolved automatically by the autonomous decision engine.",
           "requirement", depends_on=["ANL-1", "ANL-2"],
           dod="requirements/srs.md exists; no silent assumptions about critical business rules."),
    ],
    "architecture": [
        _t("ARC-1", "System architecture", "solution-architect",
           "Read requirements/srs.md. Design the overall system architecture: components, "
           "modules, boundaries, data flow, technology selection (with rationale), scalability, "
           "security posture, and key trade-offs. Write architecture/system-design.md.",
           "architecture", dod="architecture/system-design.md exists and maps to requirements."),
        _t("ARC-2", "API contract", "solution-architect",
           "Read architecture/system-design.md. Define the complete API contract: endpoints, "
           "methods, request/response schemas, error shapes, auth/authorization, versioning. "
           "Write architecture/api-spec.md.",
           "architecture", depends_on=["ARC-1"], dod="architecture/api-spec.md exists."),
        _t("ARC-3", "Database design", "solution-architect",
           "Read architecture/system-design.md. Design the data model: entities, relationships, "
           "constraints, indexes, migration strategy. Write database/schema.md.",
           "architecture", depends_on=["ARC-1"], dod="database/schema.md exists."),
        _t("ARC-4", "UI/UX design", "ui-ux-designer",
           "Read requirements/srs.md and architecture/system-design.md. Specify navigation, "
           "screens, user journeys, component inventory, states, accessibility notes. "
           "Write design/ui-spec.md.",
           "architecture", depends_on=["ARC-1"], dod="design/ui-spec.md exists."),
        _t("ARC-5", "Machine-readable development plan", "engineering-manager",
           "Read architecture/ + requirements/srs.md. Break the work into a task plan. Write "
           "architecture/dev-plan.json: a JSON array, each item exactly "
           '{"task_key": "DEV-1", "title": ..., "description": ..., "type": "development", '
           '"assigned_agent": <one of the org agent keys>, "depends_on": [task_keys], '
           '"definition_of_done": ...}. Task keys must be unique and prefixed DEV-. '
           "assigned_agent must be one of the organisation's agent keys (e.g. backend-developer, "
           "frontend-developer, database-developer, integration-engineer). Max 60 tasks. "
           "Also write a human-readable architecture/dev-plan.md summary.",
           "architecture", depends_on=["ARC-1", "ARC-2", "ARC-3", "ARC-4"],
           dod="architecture/dev-plan.json is valid JSON matching the schema; dev-plan.md exists."),
    ],
    "qa": [
        _t("QAT-1", "Functional validation", "qa-engineer",
           "Run the application's real test suite (and add smoke checks if none). Verify each FR "
           "in requirements/srs.md that is implemented. Record REAL results. Write "
           "testing/test-report.md. Write testing/defects.json: a JSON array (possibly empty) of "
           '{"title":..., "severity":..., "owner_agent": <agent key>, "details":..., '
           '"reproduce":...}. Owner = the agent who wrote the offending code.',
           "testing", dod="testing/test-report.md + testing/defects.json; results reproducible."),
        _t("QAT-2", "Regression & quality check", "qa-engineer",
           "Read testing/test-report.md. Re-run the full test suite; confirm no regressions; "
           "check core flows end to end. Write testing/regression-report.md with real output.",
           "testing", depends_on=["QAT-1"], dod="testing/regression-report.md; suite result real."),
        _t("QAT-3", "Deployment acceptance validation", "qa-engineer",
           "Read docker-compose.yml, Dockerfiles, .env.example and login.txt. Validate the "
           "mandatory deployment acceptance criteria: services build and start, database "
           "connectivity and migrations succeed, persistent volumes survive a restart, health "
           "checks pass, frontend and backend are reachable, authentication works. Record REAL "
           "results in testing/deployment-acceptance.md. Do not approve on image build alone.",
           "testing", depends_on=["QAT-2"], dod="testing/deployment-acceptance.md with real results."),
    ],
    "security": [
        _t("SEC-1", "Application security audit", "security-engineer",
           "Audit the implementation for security issues (injection, authn/authz, secrets, "
           "data exposure, unsafe deserialization, path handling, misconfig). Check "
           "requirements' security constraints. Write security/security-report.md with severity "
           "(critical/high/medium/low) per finding.",
           "security", dod="security/security-report.md; findings have severity."),
        _t("SEC-2", "Code security review", "security-engineer",
           "Read security/security-report.md; independently review code for insecure patterns. "
           "Write security/code-review.md.",
           "security", depends_on=["SEC-1"], dod="security/code-review.md."),
    ],
    "documentation": [
        _t("DOC-1", "User + technical documentation", "technical-writer",
           "Write README.md (project overview, install, run, verify, structure) and "
           "documentation/user-manual.md (end-user guide) based on what was actually built.",
           "documentation", dod="README.md + documentation/user-manual.md."),
        _t("DOC-2", "API documentation", "technical-writer",
           "Document the implemented API surface (endpoints, schemas, errors, examples) as "
           "documentation/api.md. If no API exists, note that explicitly.",
           "documentation", dod="documentation/api.md."),
    ],
    "deployment_prep": [
        _t("DEP-1", "Deployment instructions", "devops-engineer",
           "Produce devops/deployment.md: environment requirements, installation, configuration, "
           "start/verify commands, health checks, rollback. Instructions only — do NOT deploy "
           "anything; production deployment is authorised by the CTO after automated gates pass.",
           "devops", dod="devops/deployment.md complete."),
        _t("DEP-2", "Docker Compose deployment package", "devops-engineer",
           "Create the mandatory Docker deployment package in the project workspace: "
           "docker-compose.yml (plus dev/prod overrides where useful), Dockerfile(s) for every "
           "service, .env.example with safe placeholders, root login.txt access guide, "
           "deployment/ configs + healthchecks + documentation, and a root README. Use service "
           "names (db, backend, frontend) instead of localhost, named volumes for persistence, "
           "health checks and readiness-based depends_on, restart policies and non-root "
           "containers. Never hardcode or commit real credentials; .env must be gitignored.",
           "devops", depends_on=["DEP-1"],
           dod="docker-compose.yml + Dockerfiles + .env.example + login.txt + deployment docs exist."),
        _t("DEP-3", "Database migration, backup & restore plan", "devops-engineer",
           "Document and script database initialization/migrations, backup and restore, and the "
           "rollback procedure for the Compose stack. Never delete named volumes during rebuilds. "
           "Write deployment/documentation/database-operations.md.",
           "devops", depends_on=["DEP-2"],
           dod="deployment/documentation/database-operations.md with tested commands."),
    ],
    "release_review": [
        _t("REL-1", "CTO final implementation review", "cto",
           "Review the complete implementation against requirements/srs.md. Verify quality, "
           "scope fidelity, security findings addressed, docs present. Write "
           "reports/cto-review.md with verdict and any residual risks.",
           "release", dod="reports/cto-review.md."),
        _t("REL-2", "Final delivery report", "release-manager",
           "Read reports/cto-review.md, testing/, security/, documentation/. Write "
           "reports/delivery-report.md: what was delivered, deliverables list, test results, "
           "security status, docs, known limitations, deployment readiness.",
           "release", depends_on=["REL-1"], dod="reports/delivery-report.md."),
        _t("REL-3", "Docker Compose deployment verification", "devops-engineer",
           "From a clean checkout validate the full Docker workflow: environment configuration, "
           "docker compose build, container startup, database migration, login, application "
           "access and health checks. Verify data persists after a container restart and that no "
           "volume is deleted. Write deployment/verification.md with the REAL command output and "
           "a PASS/FAIL verdict. Never mark PASS without running it.",
           "release", depends_on=["REL-2"],
           dod="deployment/verification.md with real validation output and PASS verdict."),
    ],
}

# Development-stage fallback when the EM-produced dev-plan.json is unusable.
FALLBACK_DEV_PLAN: list[dict[str, Any]] = [
    {"task_key": "DEV-1", "title": "Database schema & persistence", "assigned_agent": "database-engineer",
     "type": "development", "depends_on": [], "description": "Implement persistence per database/schema.md.",
     "definition_of_done": "Schema + access layer implemented; tests."},
    {"task_key": "DEV-2", "title": "Backend services & APIs", "assigned_agent": "backend-developer",
     "type": "development", "depends_on": ["DEV-1"], "description": "Implement backend per architecture/api-spec.md.",
     "definition_of_done": "APIs implemented; tests."},
    {"task_key": "DEV-3", "title": "Frontend implementation", "assigned_agent": "frontend-developer",
     "type": "development", "depends_on": ["DEV-2"], "description": "Implement UI per design/ui-spec.md.",
     "definition_of_done": "UI wired to APIs; builds clean."},
    {"task_key": "DEV-4", "title": "Integration", "assigned_agent": "backend-developer",
     "type": "development", "depends_on": ["DEV-3"], "description": "Wire components end to end; smoke test.",
     "definition_of_done": "Full flow works; integration test."},
]

VALID_TASK_TYPES = ("requirement", "architecture", "development", "testing", "security",
                    "devops", "documentation", "release", "management")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def agent_id_for(db: Session, agent_key: Optional[str]) -> Optional[str]:
    if not agent_key:
        return None
    from ..org.catalog import resolve_agent_key

    row = (db.query(Agent)
           .filter_by(agent_key=resolve_agent_key(agent_key))
           .filter(Agent.status != "retired")
           .first())
    return row.id if row else None


def _workspace(project: Project) -> Optional[Path]:
    return Path(project.workspace_path) if project.workspace_path else None


def recompute_progress(db: Session, project: Project) -> None:
    total = db.query(Task).filter_by(project_id=project.id).count()
    done = db.query(Task).filter_by(project_id=project.id, status="completed").count()
    project.progress_pct = int(round(100 * done / total)) if total else 0


def stage_tasks(db: Session, project_id: str, stage: str) -> list[Task]:
    return db.query(Task).filter_by(project_id=project_id, phase=stage).all()


def stage_is_active(stage: Stage, project_status: str) -> bool:
    return project_status == stage.key


# ---------------------------------------------------------------------------
# Task creation
# ---------------------------------------------------------------------------

def _mk(db: Session, project: Project, stage: str, key: str, title: str, description: str,
        type: str, agent_key: Optional[str], depends_on: list[str], dod: str,
        priority: str = "medium") -> Task:
    task = create_task(
        db, project_id=project.id, task_key=key, title=title, description=description,
        department_id=None, assigned_agent_id=agent_id_for(db, agent_key),
        priority=priority, phase=stage, depends_on_keys=depends_on,
    )
    task.type = type if type in VALID_TASK_TYPES else "management"
    task.definition_of_done = dod
    db.commit()
    emit(db, "task.created", f"{key}: {title}", project_id=project.id,
         task_id=task.id, agent_id=None, payload={"phase": stage}, commit=True)
    recompute_progress(db, project)
    db.commit()
    return task


def create_stage_tasks(db: Session, project: Project, stage_key: str) -> list[Task]:
    stage = STAGE_BY_KEY[stage_key]
    created: list[Task] = []
    if stage_key == "development":
        return create_development_tasks(db, project)
    # don't duplicate on re-entry (e.g. rejection re-run keeps completed tasks)
    existing = {t.task_key for t in stage_tasks(db, project.id, stage_key)}
    for tpl in TEMPLATES.get(stage_key, []):
        if tpl.key in existing:
            continue
        created.append(_mk(db, project, stage_key, tpl.key, tpl.title, tpl.description,
                           tpl.type, tpl.agent, tpl.depends_on, tpl.definition_of_done))
    return created


def create_development_tasks(db: Session, project: Project) -> list[Task]:
    stage_key = "development"
    existing = {t.task_key for t in stage_tasks(db, project.id, stage_key)}
    if existing:
        return []
    plan, warning = load_dev_plan(project)
    if warning:
        emit(db, "stage.warning", warning, project_id=project.id,
             payload={"stage": stage_key}, commit=True)
    created: list[Task] = []
    keys = {item["task_key"] for item in plan}
    for item in plan:
        if item["task_key"] in existing:
            continue
        deps = [d for d in item.get("depends_on", []) if d in keys]
        agent_key = item.get("assigned_agent")
        if agent_key not in AGENT_BY_KEY:
            agent_key = default_agent_for_type(item.get("type", "development"))
        created.append(_mk(
            db, project, stage_key, item["task_key"], item["title"],
            item.get("description", ""), item.get("type", "development"), agent_key, deps,
            item.get("definition_of_done", ""), priority=item.get("priority", "medium")))
    return created


def default_agent_for_type(task_type: str) -> str:
    return {
        "frontend": "frontend-developer", "backend": "backend-developer",
        "development": "backend-developer", "testing": "qa-engineer",
        "database": "database-engineer", "documentation": "technical-writer",
        "security": "security-engineer", "devops": "devops-engineer",
        "architecture": "solution-architect", "requirement": "product-manager",
        "integration": "backend-developer", "release": "release-manager",
    }.get(task_type, "backend-developer")


def load_dev_plan(project: Project) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Read + validate architecture/dev-plan.json. Returns (plan, warning-or-None)."""
    ws = _workspace(project)
    plan_path = ws / "architecture" / "dev-plan.json" if ws else None
    try:
        raw = plan_path.read_text(encoding="utf-8") if plan_path and plan_path.exists() else ""
    except OSError:
        raw = ""
    if raw.strip():
        # tolerate code fences around the JSON
        text = raw.strip()
        if text.startswith("```"):
            text = text.split("```", 2)[1]
            if text.lower().startswith("json"):
                text = text[4:]
        try:
            data = json.loads(text)
            plan = validate_dev_plan(data)
            if plan:
                return plan, None
            return _fallback("dev-plan.json validated empty; used fallback plan")
        except (json.JSONDecodeError, ValueError) as e:
            return _fallback(f"dev-plan.json invalid ({e}); used fallback plan")
    return _fallback("dev-plan.json not found; used fallback plan")


def _fallback(msg: str) -> tuple[list[dict[str, Any]], str]:
    return [dict(item) for item in FALLBACK_DEV_PLAN], msg


def validate_dev_plan(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, list) or not data:
        raise ValueError("must be a non-empty JSON array")
    out: list[dict[str, Any]] = []
    keys: set[str] = set()
    for item in data[:60]:
        if not isinstance(item, dict):
            raise ValueError("every item must be an object")
        key = str(item.get("task_key") or "").strip()
        title = str(item.get("title") or "").strip()
        if not key or not title:
            raise ValueError("task_key and title are required")
        if key in keys:
            raise ValueError(f"duplicate task_key {key}")
        keys.add(key)
        out.append({
            "task_key": key,
            "title": title,
            "description": str(item.get("description") or ""),
            "type": str(item.get("type") or "development"),
            "assigned_agent": str(item.get("assigned_agent") or ""),
            "depends_on": [str(d) for d in item.get("depends_on") or [] if isinstance(d, str)],
            "definition_of_done": str(item.get("definition_of_done") or ""),
            "priority": str(item.get("priority") or "medium"),
        })
    return out


# ---------------------------------------------------------------------------
# Legacy approval helpers (read-only history / tests)
# ---------------------------------------------------------------------------
# The autonomous workflow never calls ``create_approval``. It remains as a
# small utility for historical tooling and tests; new work is recorded in the
# Decision log instead.


def pending_approval(db: Session, project_id: str, kind: str) -> Optional[Approval]:
    return db.query(Approval).filter_by(project_id=project_id, kind=kind, status="pending").first()


def create_approval(db: Session, project: Project, kind: str, title: str, body: str,
                    requested_by_agent_id: Optional[str] = None,
                    payload: Optional[dict] = None, documents: Optional[list] = None) -> Approval:
    a = Approval(
        id=new_id("apr"), project_id=project.id, kind=kind, title=title, body=body,
        requested_by_agent_id=requested_by_agent_id, payload=payload or {},
        documents=documents or [], status="pending",
    )
    db.add(a)
    db.commit()
    emit(db, "approval.requested", f"Approval requested: {title}", project_id=project.id,
         agent_id=requested_by_agent_id, payload={"kind": kind, "approval_id": a.id}, commit=True)
    return a


def approval_documents(db: Session, project: Project, stage: str) -> list[str]:
    out: list[str] = []
    ws = _workspace(project)
    for t in stage_tasks(db, project.id, stage):
        if t.summary:
            out.append(f"task {t.task_key}: {t.summary[:200]}")
    return out


# ---------------------------------------------------------------------------
# Questions
# ---------------------------------------------------------------------------

def answered_questions(db: Session, project_id: str) -> list[dict]:
    from ..models import AgentQuestion

    rows = db.query(AgentQuestion).filter_by(project_id=project_id, status="answered").all()
    return [{"question": r.question, "answer": r.answer} for r in rows]


def open_question_count(db: Session, project_id: str) -> int:
    from ..models import AgentQuestion

    return db.query(AgentQuestion).filter_by(project_id=project_id, status="open").count()
