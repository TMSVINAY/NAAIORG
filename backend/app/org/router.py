"""Organization API: dashboard, departments, agents."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..agents.generate import config_hash, generate_all
from ..audit.service import audit
from ..auth.deps import get_principal, require_ceo_or_auditor
from ..config import DEFAULT_MODEL_TIERS, get_settings
from ..db import get_db
from ..models import (
    AGENT_STATUSES,
    ActivityEvent,
    Agent,
    Department,
    Project,
    Task,
)
from .catalog import AGENTS, AGENT_BY_KEY, DEPARTMENTS, AgentDef, permission_rules
from .seed import seed_organization

router = APIRouter(prefix="/api/org", tags=["org"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class DashboardStats(BaseModel):
    departments: int
    agents: int
    active_agents: int
    idle_agents: int
    blocked_agents: int
    error_agents: int
    tasks_completed: int
    tasks_pending: int
    tasks_failed: int
    active_projects: int
    overall_progress_pct: int
    pending_approvals: int = 0
    open_questions: int = 0
    pending_decisions: int = 0
    paused_projects: int = 0
    agents_by_status: dict[str, int] = Field(default_factory=dict)
    recent_activity: list[dict] = Field(default_factory=list)


class DepartmentOut(BaseModel):
    id: str
    key: str
    name: str
    mission: str
    responsibilities: list[str]
    manager_agent_id: Optional[str] = None
    manager_name: Optional[str] = None
    head_agent_key: Optional[str] = None
    cost_center: Optional[str] = None
    kpis: list[dict] = Field(default_factory=list)
    agent_count: int = 0
    workload: dict[str, int] = Field(default_factory=dict)


class AgentOut(BaseModel):
    id: str
    agent_key: str
    name: str
    department_id: Optional[str] = None
    department: Optional[str] = None
    designation: str
    role_description: str
    responsibilities: list[str]
    prohibited: list[str]
    assigned_tools: list[str]
    write_scope: list[str]
    permission_rules: list[dict]
    reporting_manager_agent_id: Optional[str] = None
    reporting_manager_name: Optional[str] = None
    reports_to_key: Optional[str] = None
    level: int
    model_tier: str
    model_id: Optional[str]
    steps_limit: int
    status: str
    current_task_id: Optional[str] = None
    current_task_key: Optional[str] = None
    current_project_id: Optional[str] = None
    completed_task_count: int
    deliverables: list
    last_action: str
    next_action: str
    last_activity_at: Optional[int] = None
    config_hash: Optional[str] = None
    status_history: dict[str, int] = Field(default_factory=dict)
    # Phase 1 additive metadata (never changes existing delivery behaviour).
    phase1: bool = False
    authority_level: Optional[str] = None
    decision_rights: list[str] = Field(default_factory=list)
    escalation_path: list[str] = Field(default_factory=list)
    kpis: list[dict] = Field(default_factory=list)
    knowledge_scopes: dict[str, Any] = Field(default_factory=dict)
    integration_scopes: list[str] = Field(default_factory=list)
    cost_center: Optional[str] = None
    max_parallel_tasks: Optional[int] = None
    review_required_for: list[str] = Field(default_factory=list)
    executive_role: Optional[str] = None


class ExecutiveOut(BaseModel):
    id: str
    agent_key: str
    name: str
    executive_role: str
    department: Optional[str] = None
    designation: str
    authority_level: Optional[str] = None
    decision_rights: list[str] = Field(default_factory=list)
    escalation_path: list[str] = Field(default_factory=list)
    kpis: list[dict] = Field(default_factory=list)
    cost_center: Optional[str] = None
    review_required_for: list[str] = Field(default_factory=list)
    status: str


class AgentPatch(BaseModel):
    model_id: Optional[str] = None
    model_tier: Optional[str] = None
    steps_limit: Optional[int] = Field(default=None, ge=1, le=500)
    status: Optional[str] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

STATUS_BUCKETS = {
    "completed": ["completed"],
    "failed": ["failed", "cancelled"],
}


def _task_counts(db: Session) -> dict[str, int]:
    rows = db.execute(select(Task.status, func.count()).group_by(Task.status)).all()
    by_status = {status: count for status, count in rows}
    completed = by_status.get("completed", 0)
    failed = sum(by_status.get(s, 0) for s in ("failed", "cancelled"))
    pending = sum(count for status, count in by_status.items() if status not in ("completed", "failed", "cancelled"))
    return {
        "completed": completed,
        "failed": failed,
        "pending": pending,
        "by_status": by_status,
    }


def _agent_out(db: Session, agent: Agent, dept_by_id: dict, agents_by_id: dict) -> AgentOut:
    manager = agents_by_id.get(agent.reporting_manager_agent_id)
    spec = AGENT_BY_KEY.get(agent.agent_key)

    task = db.get(Task, agent.current_task_id) if agent.current_task_id else None
    history = dict(
        db.execute(
            select(Task.status, func.count()).where(Task.assigned_agent_id == agent.id).group_by(Task.status)
        ).all()
    )
    return AgentOut(
        id=agent.id,
        agent_key=agent.agent_key,
        name=agent.name,
        department_id=agent.department_id,
        department=dept_by_id[agent.department_id].name if agent.department_id in dept_by_id
        else ("Executive" if agent.level <= 2 else None),
        designation=agent.designation,
        role_description=agent.role_description,
        responsibilities=list(agent.responsibilities or []),
        prohibited=list(agent.prohibited or []),
        assigned_tools=list(agent.assigned_tools or []),
        write_scope=list(agent.write_scope or []),
        permission_rules=list(agent.permission_rules or []),
        reporting_manager_agent_id=agent.reporting_manager_agent_id,
        reporting_manager_name=manager.name if manager else None,
        reports_to_key=(spec.reports_to if spec else None),
        level=agent.level,
        model_tier=agent.model_tier,
        model_id=agent.model_id,
        steps_limit=agent.steps_limit,
        status=agent.status,
        current_task_id=agent.current_task_id,
        current_task_key=task.task_key if task else None,
        current_project_id=agent.current_project_id,
        completed_task_count=agent.completed_task_count,
        deliverables=list(agent.deliverables or []),
        last_action=agent.last_action or "",
        next_action=agent.next_action or "",
        last_activity_at=agent.last_activity_at,
        config_hash=agent.config_hash,
        status_history=history,
        phase1=bool(spec.phase1) if spec else False,
        authority_level=agent.authority_level,
        decision_rights=list(agent.decision_rights or []),
        escalation_path=list(agent.escalation_path or []),
        kpis=list(agent.kpis or []),
        knowledge_scopes=dict(agent.knowledge_scopes or {}),
        integration_scopes=list(agent.integration_scopes or []),
        cost_center=agent.cost_center,
        max_parallel_tasks=agent.max_parallel_tasks,
        review_required_for=list(agent.review_required_for or []),
        executive_role=agent.executive_role,
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/dashboard", response_model=DashboardStats)
def dashboard(db: Session = Depends(get_db)) -> DashboardStats:
    agent_rows = _active_agent_rows(db)
    active = sum(1 for a in agent_rows if a.status == "working")
    idle = sum(1 for a in agent_rows if a.status == "idle")
    blocked = sum(1 for a in agent_rows if a.status == "blocked")
    error = sum(1 for a in agent_rows if a.status == "error")
    tasks = _task_counts(db)
    projects = db.execute(select(Project)).scalars().all()
    running_projects = [p for p in projects if p.status not in ("completed", "failed")]
    progress = (
        round(sum(p.progress_pct for p in running_projects) / len(running_projects))
        if running_projects
        else 0
    )
    return DashboardStats(
        departments=len(DEPARTMENTS),
        agents=len(agent_rows),
        active_agents=active,
        idle_agents=idle,
        blocked_agents=blocked,
        error_agents=error,
        tasks_completed=tasks["completed"],
        tasks_pending=tasks["pending"],
        tasks_failed=tasks["failed"],
        active_projects=len(running_projects),
        overall_progress_pct=progress,
        pending_approvals=0,
        open_questions=_open_questions(db),
        pending_decisions=_pending_decisions(db),
        paused_projects=sum(1 for p in projects if p.paused_at),
        agents_by_status=_agents_by_status(agent_rows),
        recent_activity=_recent_activity(db),
    )


def _open_questions(db: Session) -> int:
    from ..models import AgentQuestion

    return db.execute(
        select(func.count()).select_from(AgentQuestion).where(AgentQuestion.status == "open")
    ).scalar() or 0


def _pending_decisions(db: Session) -> int:
    from ..models import Decision

    return db.execute(
        select(func.count()).select_from(Decision).where(Decision.status == "proposed")
    ).scalar() or 0


def _active_agent_rows(db: Session) -> list[Agent]:
    """Agents that can receive work. Retired rows stay for history only."""
    return list(db.execute(
        select(Agent).where(Agent.status != "retired").order_by(Agent.level, Agent.name)
    ).scalars().all())


def _catalog_departments(db: Session) -> list[Department]:
    keys = {d.key for d in DEPARTMENTS}
    return [d for d in db.execute(select(Department)).scalars().all() if d.key in keys]


def _agents_by_status(agents) -> dict[str, int]:
    out: dict[str, int] = {}
    for a in agents:
        out[a.status] = out.get(a.status, 0) + 1
    return out


def _recent_activity(db: Session, limit: int = 20) -> list[dict]:
    rows = (
        db.execute(
            select(ActivityEvent).order_by(ActivityEvent.seq.desc()).limit(limit)
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": r.id, "seq": r.seq, "type": r.type, "summary": r.summary,
            "project_id": r.project_id, "agent_id": r.agent_id, "task_id": r.task_id,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.get("/hierarchy")
def hierarchy(db: Session = Depends(get_db)) -> dict:
    """Full organization hierarchy for the org chart."""
    agents = _active_agent_rows(db)
    departments = _catalog_departments(db)
    agents_by_id = {a.id: a for a in agents}
    dept_by_id = {d.id: d for d in departments}

    def node(agent: Agent) -> dict:
        return {
            "id": agent.id,
            "agent_key": agent.agent_key,
            "name": agent.name,
            "designation": agent.designation,
            "department": dept_by_id[agent.department_id].name if agent.department_id in dept_by_id else None,
            "status": agent.status,
            "current_task_id": agent.current_task_id,
            "last_action": agent.last_action,
            "children": [
                node(child)
                for child in agents
                if child.reporting_manager_agent_id == agent.id
            ],
        }

    roots = [node(a) for a in agents if not a.reporting_manager_agent_id]
    return {
        "departments": [
            {
                "id": d.id,
                "key": d.key,
                "name": d.name,
                "mission": d.mission,
                "manager_agent_id": d.manager_agent_id,
                "responsibilities": list(d.responsibilities or []),
            }
            for d in departments
        ],
        "tree": roots,
    }


@router.get("/executives", response_model=list[ExecutiveOut])
def list_executives(request: Request, db: Session = Depends(get_db)) -> list[ExecutiveOut]:
    """Executive council, including the AI CEO label on the existing chief agent."""
    require_ceo_or_auditor(request)
    agents = _active_agent_rows(db)
    departments = _catalog_departments(db)
    dept_by_id = {d.id: d for d in departments}
    out: list[ExecutiveOut] = []
    for agent in agents:
        if not agent.executive_role:
            continue
        out.append(
            ExecutiveOut(
                id=agent.id,
                agent_key=agent.agent_key,
                name=agent.name,
                executive_role=agent.executive_role,
                department=dept_by_id[agent.department_id].name
                if agent.department_id in dept_by_id
                else None,
                designation=agent.designation,
                authority_level=agent.authority_level,
                decision_rights=list(agent.decision_rights or []),
                escalation_path=list(agent.escalation_path or []),
                kpis=list(agent.kpis or []),
                cost_center=agent.cost_center,
                review_required_for=list(agent.review_required_for or []),
                status=agent.status,
            )
        )
    return out


@router.get("/departments", response_model=list[DepartmentOut])
def list_departments(db: Session = Depends(get_db)) -> list[DepartmentOut]:
    departments = _catalog_departments(db)
    agents = _active_agent_rows(db)
    agents_by_id = {a.id: a for a in agents}
    out: list[DepartmentOut] = []
    for dept in departments:
        members = [a for a in agents if a.department_id == dept.id]
        task_rows = db.execute(
            select(Task.status, func.count())
            .where(Task.department_id == dept.id)
            .group_by(Task.status)
        ).all()
        workload = {
            "total": sum(c for _, c in task_rows),
            "pending": sum(c for s, c in task_rows if s not in ("completed", "failed", "cancelled")),
            "completed": next((c for s, c in task_rows if s == "completed"), 0),
            "blocked": next((c for s, c in task_rows if s == "blocked"), 0),
            "failed": sum(c for s, c in task_rows if s in ("failed", "cancelled")),
            "working_agents": sum(1 for a in members if a.status == "working"),
        }
        manager = agents_by_id.get(dept.manager_agent_id)
        out.append(
            DepartmentOut(
                id=dept.id,
                key=dept.key,
                name=dept.name,
                mission=dept.mission,
                responsibilities=list(dept.responsibilities or []),
                manager_agent_id=dept.manager_agent_id,
                manager_name=manager.name if manager else None,
                head_agent_key=manager.agent_key if manager else None,
                cost_center=manager.cost_center if manager else None,
                kpis=list(manager.kpis or []) if manager else [],
                agent_count=len(members),
                workload=workload,
            )
        )
    return out


@router.get("/agents", response_model=list[AgentOut])
def list_agents(department: Optional[str] = None, include_retired: bool = False,
                db: Session = Depends(get_db)) -> list[AgentOut]:
    agents = _active_agent_rows(db)
    if include_retired:
        retired = db.execute(
            select(Agent).where(Agent.status == "retired").order_by(Agent.name)
        ).scalars().all()
        agents = list(agents) + list(retired)
    departments = db.execute(select(Department)).scalars().all()
    dept_by_id = {d.id: d for d in departments}
    agents_by_id = {a.id: a for a in agents}
    out = [_agent_out(db, a, dept_by_id, agents_by_id) for a in agents]
    if department:
        out = [a for a in out if a.department == department or a.department_id == department]
    return out


@router.get("/agents/{agent_id}", response_model=AgentOut)
def get_agent(agent_id: str, db: Session = Depends(get_db)) -> AgentOut:
    # accept either the internal id or the OpenCode agent key
    agent = db.get(Agent, agent_id) or db.execute(
        select(Agent).where(Agent.agent_key == agent_id)
    ).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    departments = db.execute(select(Department)).scalars().all()
    agents = db.execute(select(Agent)).scalars().all()
    return _agent_out(db, agent, {d.id: d for d in departments}, {a.id: a for a in agents})


@router.get("/agents/{agent_id}/activity")
def agent_activity(agent_id: str, limit: int = 50, db: Session = Depends(get_db)) -> list[dict]:
    agent = db.get(Agent, agent_id) or db.execute(
        select(Agent).where(Agent.agent_key == agent_id)
    ).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    rows = (
        db.execute(
            select(ActivityEvent)
            .where(ActivityEvent.agent_id == agent.id)
            .order_by(ActivityEvent.seq.desc())
            .limit(max(1, min(limit, 500)))
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": r.id,
            "seq": r.seq,
            "type": r.type,
            "summary": r.summary,
            "task_id": r.task_id,
            "session_id": r.session_id,
            "created_at": r.created_at,
            "payload": r.payload,
        }
        for r in rows
    ]


@router.patch("/agents/{agent_id}", response_model=AgentOut)
def update_agent(agent_id: str, patch: AgentPatch, request: Request,
                 db: Session = Depends(get_db)) -> AgentOut:
    principal = get_principal(request)
    actor_id = (principal.email or principal.id) if principal else "system"
    agent = db.get(Agent, agent_id) or db.execute(
        select(Agent).where(Agent.agent_key == agent_id)
    ).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    if agent.status == "retired":
        raise HTTPException(status_code=409, detail="Agent is retired and cannot receive work")

    before = {
        "model_id": agent.model_id,
        "model_tier": agent.model_tier,
        "steps_limit": agent.steps_limit,
        "status": agent.status,
    }
    if patch.model_id is not None:
        agent.model_id = patch.model_id
    if patch.model_tier is not None:
        agent.model_tier = patch.model_tier
        agent.model_id = DEFAULT_MODEL_TIERS.get(patch.model_tier, agent.model_id)
    if patch.steps_limit is not None:
        agent.steps_limit = patch.steps_limit
    if patch.status is not None:
        if patch.status not in AGENT_STATUSES:
            raise HTTPException(status_code=400, detail=f"status must be one of {AGENT_STATUSES}")
        agent.status = patch.status

    # Regenerate the OpenCode definition so a settings change takes effect live.
    _sync_agent_file(db, agent)
    db.commit()
    audit(
        db,
        "agent.updated",
        actor_type="human" if principal and principal.is_user else "system",
        actor_id=actor_id,
        entity_type="agent",
        entity_id=agent.id,
        before=before,
        after={
            "model_id": agent.model_id,
            "model_tier": agent.model_tier,
            "steps_limit": agent.steps_limit,
            "status": agent.status,
        },
    )
    departments = db.execute(select(Department)).scalars().all()
    agents = db.execute(select(Agent)).scalars().all()
    return _agent_out(db, agent, {d.id: d for d in departments}, {a.id: a for a in agents})


@router.post("/generate-agents")
def regenerate_agents(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Regenerate `.opencode/agents/*.md` from the DB configuration."""
    principal = get_principal(request)
    result = generate_all()
    agents = db.execute(select(Agent)).scalars().all()
    for agent in agents:
        spec = next((a for a in AGENTS if a.key == agent.agent_key), None)
        if spec:
            _sync_agent_file(db, agent)
    db.commit()
    audit(db, "agents.generated",
          actor_type="human" if principal and principal.is_user else "system",
          actor_id=(principal.email or principal.id) if principal else "system",
          entity_type="agent_config", after={"count": result["count"]})
    return {"generated": result["count"], "files": result["agent_files"], "config": result["config"]}


@router.post("/seed")
def seed(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    principal = get_principal(request)
    result = seed_organization(db)
    audit(db, "org.seeded",
          actor_type="human" if principal and principal.is_user else "system",
          actor_id=(principal.email or principal.id) if principal else "system",
          after=result)
    return result


def _sync_agent_file(db: Session, agent_row: Agent) -> None:
    """Rewrite one agent file from current DB settings (model/steps/permissions)."""
    from ..agents.generate import config_hash, render_agent_file
    from ..config import AGENTS_DIR

    spec = next((a for a in AGENTS if a.key == agent_row.agent_key), None)
    if spec is None:
        return
    AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    (AGENTS_DIR / f"{spec.key}.md").write_text(
        render_agent_file(spec, model_id=agent_row.model_id, steps=agent_row.steps_limit),
        encoding="utf-8",
        newline="\n",
    )
    agent_row.config_hash = config_hash(
        spec, model_id=agent_row.model_id, steps=agent_row.steps_limit
    )


@router.get("/models")
async def list_models() -> dict[str, Any]:
    """List available models (same catalogue as the OpenAI-compatible API)."""
    from .model_catalog import available_models

    result = await available_models()
    return {"models": result["models"], "error": result["error"], "source": result["source"]}
