"""Idempotent seeding of the organization (departments, agents, settings)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Agent, Department, Setting, new_id, now_ms
from .catalog import (
    ACTIVE_AGENT_KEYS,
    AGENTS,
    DEPARTMENTS,
    MODEL_TIERS,
    permission_rules,
)

DEFAULT_SETTINGS: dict[str, dict] = {
    "model_tiers": {
        "value": dict(MODEL_TIERS),
        "updated_by": "system",
    },
    "execution": {
        "value": {
            "max_task_retries": 2,
            "max_concurrent_executions": 5,
            "permission_ask_timeout_s": 300,
            "default_steps": {"chief": 60, "manager": 50, "architect": 45, "worker": 40},
        },
        "updated_by": "system",
    },
    "logging": {"value": {"level": "INFO", "capture_session_logs": True}, "updated_by": "system"},
    # Retained for backward compatibility with old installations. No human
    # approval is required anywhere in the development workflow.
    "approvals": {
        "value": {"human_approvals": False, "require": [], "auto": ["*"]},
        "updated_by": "system",
    },
    "autonomy": {
        "value": {
            "enabled": True,
            "human_approvals": False,
            "human_reserved_operations": ["emergency_stop", "backup_restore"],
            "max_auto_reassign": 2,
            "max_auto_restart": 2,
            "security_remediation_limit": 2,
        },
        "updated_by": "system",
    },
    "workspace": {"value": {"root": "workspace", "projects_subdir": "projects"}, "updated_by": "system"},
    "query_resolution": {
        # Open questions are resolved automatically by the central decision
        # engine; stale ones escalate to the CTO / Deputy CTO.
        "value": {"timeout_s": 900, "fallback_decision_level": "deputy_fallback", "enabled": True},
        "updated_by": "system",
    },
    "governance": {
        # CTO is the highest authority; the AI Approval Manager is Deputy CTO.
        "value": {
            "cto_available": True,
            "deputy_cto_agent_key": "decision-manager",
            "fallback_decision_level": "deputy_fallback",
            "restricted_to_in_scope": True,
            "human_reserved_operations": ["emergency_stop", "backup_restore"],
        },
        "updated_by": "system",
    },
}


def _upgrade_autonomy_settings(db: Session) -> None:
    """Upgrade legacy governance settings in place (no data loss)."""
    governance = db.get(Setting, "governance")
    if governance is not None:
        value = dict(governance.value or {})
        if value.get("deputy_cto_agent_key") in (None, "chief-ai-officer", "approval-manager"):
            value["deputy_cto_agent_key"] = "decision-manager"
        value.setdefault("cto_available", True)
        value.setdefault("fallback_decision_level", "deputy_fallback")
        value.setdefault("restricted_to_in_scope", True)
        value["human_reserved_operations"] = ["emergency_stop", "backup_restore"]
        governance.value = value
        governance.updated_by = "system"
        governance.updated_at = now_ms()

    resolution = db.get(Setting, "query_resolution")
    if resolution is not None:
        value = dict(resolution.value or {})
        value.setdefault("enabled", True)
        value.setdefault("timeout_s", 900)
        value["fallback_decision_level"] = "deputy_fallback"
        resolution.value = value
        resolution.updated_by = "system"
        resolution.updated_at = now_ms()

    approvals = db.get(Setting, "approvals")
    if approvals is not None:
        approvals.value = {"human_approvals": False, "require": [], "auto": ["*"]}
        approvals.updated_by = "system"
        approvals.updated_at = now_ms()


def seed_organization(db: Session) -> dict:
    """Create departments and agents from the catalog. Safe to run repeatedly."""
    created_departments = 0
    created_agents = 0
    updated_agents = 0

    dept_ids: dict[str, str] = {}
    for dept in DEPARTMENTS:
        row = db.execute(select(Department).where(Department.key == dept.key)).scalar_one_or_none()
        if row is None:
            row = Department(
                id=new_id("dep"),
                key=dept.key,
                name=dept.name,
                mission=dept.mission,
                responsibilities=list(dept.responsibilities),
            )
            db.add(row)
            created_departments += 1
        else:
            row.name = dept.name
            row.mission = dept.mission
            row.responsibilities = list(dept.responsibilities)
        db.flush()
        dept_ids[dept.key] = row.id

    # Managers must exist before reports_to can be resolved.
    agent_rows: dict[str, Agent] = {}
    for agent in AGENTS:
        row = db.execute(select(Agent).where(Agent.agent_key == agent.key)).scalar_one_or_none()
        if row is None:
            row = Agent(id=new_id("agt"), agent_key=agent.key, name=agent.name)
            db.add(row)
            created_agents += 1
        else:
            updated_agents += 1
        row.name = agent.name
        row.department_id = dept_ids.get(agent.department)
        row.designation = agent.designation
        row.role_description = agent.role_description
        row.responsibilities = list(agent.responsibilities)
        row.prohibited = list(agent.prohibited)
        row.assigned_tools = list(agent.tools)
        row.permission_rules = permission_rules(agent)
        row.reporting_manager_agent_id = None  # resolved in the second pass
        row.level = agent.level
        row.model_tier = agent.tier
        row.model_id = agent.model_id
        row.steps_limit = agent.steps
        row.write_scope = list(agent.write_scope)
        # Phase 1 structural metadata. Existing agents receive inert defaults
        # from the catalog, so their behaviour and prompts are unchanged.
        row.authority_level = agent.authority_level or "department"
        row.decision_rights = list(agent.decision_rights)
        row.escalation_path = list(agent.escalation_path)
        row.kpis = list(agent.kpis)
        row.knowledge_scopes = dict(agent.knowledge_scopes or {})
        row.integration_scopes = list(agent.integration_scopes)
        row.cost_center = agent.cost_center or ""
        row.max_parallel_tasks = agent.max_parallel_tasks or 3
        row.review_required_for = list(agent.review_required_for)
        row.executive_role = agent.executive_role
        db.flush()
        agent_rows[agent.key] = row

    # Retire agents that are no longer in the catalogue. Their rows stay so old
    # tasks, sessions and reports still resolve to a name.
    retired = 0
    for row in db.execute(select(Agent)).scalars().all():
        if row.agent_key not in ACTIVE_AGENT_KEYS and row.status != "retired":
            row.status = "retired"
            row.current_task_id = None
            row.current_project_id = None
            row.next_action = "Retired by organisation compaction; history is retained."
            retired += 1
    db.flush()

    for agent in AGENTS:
        row = agent_rows[agent.key]
        manager = agent_rows.get(agent.reports_to) if agent.reports_to else None
        row.reporting_manager_agent_id = manager.id if manager else None
        if row.status not in ("working", "blocked", "error", "retired"):
            row.status = "idle"
        if not row.last_action:
            row.last_action = "Registered in the organization; awaiting first assignment."
            row.next_action = "Awaiting task assignment from the reporting manager."

    for key, payload in DEFAULT_SETTINGS.items():
        if db.get(Setting, key) is None:
            db.add(
                Setting(
                    key=key,
                    value=payload["value"],
                    updated_by=payload["updated_by"],
                )
            )
    db.flush()
    _upgrade_autonomy_settings(db)

    # Department manager references
    manager_by_dept = {
        "executive": "cto",
        "product": "product-manager",
        "architecture": "solution-architect",
        "engineering": "engineering-manager",
        "qa": "qa-engineer",
        "security": "security-engineer",
        "devops": "devops-engineer",
        "delivery": "release-manager",
    }
    for dept_key, agent_key in manager_by_dept.items():
        dept = db.get(Department, dept_ids[dept_key])
        if dept and agent_key in agent_rows:
            dept.manager_agent_id = agent_rows[agent_key].id

    db.commit()
    return {
        "departments_created": created_departments,
        "agents_created": created_agents,
        "agents_updated": updated_agents,
        "agents_retired": retired,
        "departments_total": len(DEPARTMENTS),
        "agents_total": len(AGENTS),
    }
