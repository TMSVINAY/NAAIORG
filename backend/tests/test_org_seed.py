"""Milestone 2 tests: organization seeding, catalog consistency, permission generation."""

from __future__ import annotations

from sqlalchemy import select

from app.models import Agent, Department, Setting
from app.org.catalog import (
    AGENTS,
    AGENT_BY_KEY,
    DEPARTMENTS,
    MODEL_TIERS,
    SHELL_ALLOWLISTS,
    permission_rules,
)
from app.org.seed import seed_organization

EXPECTED_AGENT_COUNT = 15
EXPECTED_DEPARTMENT_COUNT = 8


def test_department_count_matches_architecture(db):
    seed_organization(db)
    rows = db.execute(select(Department)).scalars().all()
    assert len(rows) == EXPECTED_DEPARTMENT_COUNT
    assert {r.key for r in rows} == {d.key for d in DEPARTMENTS}


def test_agent_count_matches_architecture(db):
    seed_organization(db)
    rows = db.execute(select(Agent)).scalars().all()
    assert len(rows) == EXPECTED_AGENT_COUNT
    assert len(AGENTS) == EXPECTED_AGENT_COUNT


def test_seeding_is_idempotent(db):
    first = seed_organization(db)
    second = seed_organization(db)
    assert second["agents_created"] == 0, "re-seeding must not duplicate agents"
    assert second["departments_created"] == 0
    assert first["agents_total"] == EXPECTED_AGENT_COUNT
    rows = db.execute(select(Agent)).scalars().all()
    assert len(rows) == EXPECTED_AGENT_COUNT


def test_reporting_chain_is_complete(db):
    seed_organization(db)
    agents = db.execute(select(Agent)).scalars().all()
    by_id = {a.id: a for a in agents}
    roots = [a for a in agents if not a.reporting_manager_agent_id]
    # The CTO is the single root of the autonomous hierarchy.
    assert {a.agent_key for a in roots} == {"cto"}
    for agent in agents:
        if agent.agent_key == "cto":
            continue
        assert agent.reporting_manager_agent_id, f"{agent.agent_key} must report to someone"
        assert agent.reporting_manager_agent_id in by_id

    # every manager actually exists and is a manager-level agent
    managers = {
        a.agent_key
        for a in agents
        if any(m.reporting_manager_agent_id == a.id for m in agents)
    }
    expected_managers = {
        "cto", "chief-ai-officer", "solution-architect", "engineering-manager",
        "release-manager",
    }
    assert expected_managers <= managers


def test_department_manager_references(db):
    seed_organization(db)
    depts = db.execute(select(Department)).scalars().all()
    for dept in depts:
        assert dept.manager_agent_id, f"department {dept.key} needs a manager"
        manager = db.get(Agent, dept.manager_agent_id)
        assert manager is not None
        assert manager.department_id == dept.id or manager.agent_key == "chief-ai-officer"


def test_all_agents_have_required_fields(db):
    seed_organization(db)
    for agent in db.execute(select(Agent)).scalars().all():
        if agent.status == "retired":
            continue
        assert agent.agent_key and agent.name and agent.designation
        assert agent.role_description, f"{agent.agent_key} missing role description"
        assert agent.responsibilities, f"{agent.agent_key} missing responsibilities"
        assert agent.prohibited, f"{agent.agent_key} must know what it may not do"
        assert agent.model_id, f"{agent.agent_key} missing model"
        assert agent.steps_limit > 0
        assert agent.status in ("idle", "working", "blocked", "error", "offline")


def test_models_are_the_zero_cost_models(db):
    seed_organization(db)
    allowed = set(MODEL_TIERS.values())
    for agent in db.execute(select(Agent)).scalars().all():
        if agent.status == "retired":
            continue
        assert agent.model_id in allowed, f"{agent.agent_key} uses non-tiered model {agent.model_id}"
        assert agent.model_id in MODEL_TIERS.values()
        # verified zero-cost set from the environment assessment
        assert agent.model_id.startswith("opencode/")
        assert agent.model_id.endswith("-free")


def test_permission_rules_deny_by_default(db):
    seed_organization(db)
    for agent in db.execute(select(Agent)).scalars().all():
        if agent.status == "retired":
            continue
        rules = agent.permission_rules
        assert rules, f"{agent.agent_key} has no permission rules"
        assert rules[0] == {"action": "*", "resource": "*", "effect": "deny"}
        # out-of-bounds capabilities must be denied (last match wins)
        deny_set = {(r["action"], r["resource"]) for r in rules if r["effect"] == "deny"}
        for action in ("external_directory", "webfetch", "websearch", "subagent", "question"):
            assert (action, "*") in deny_set, f"{agent.agent_key} must deny {action}"
        # secret files stay protected
        assert ("read", "*.env") in deny_set
        # global capability allows are explicit and come after the broad deny
        assert {"action": "skill", "resource": "*", "effect": "allow"} in rules
        assert {"action": "browser", "resource": "*", "effect": "allow"} in rules


def test_agents_can_read_but_writes_need_a_decision():
    # Every agent may read inside the workspace. Writes are ask-by-default and
    # only the agent's own scope is a standing allow. No blanket edit allow.
    for agent in AGENTS:
        rules = permission_rules(agent)
        allows = {(r["action"], r["resource"]) for r in rules if r["effect"] == "allow"}
        assert ("read", "*") in allows, f"{agent.key} cannot read files"
        assert ("edit", "*") not in allows, f"{agent.key} has a blanket edit allow"
        assert ("edit", "**") not in allows, f"{agent.key} has a blanket edit allow"
        assert {"action": "edit", "resource": "*", "effect": "ask"} in rules
        for pattern in agent.write_scope:
            assert {"action": "edit", "resource": pattern, "effect": "allow"} in rules
        denies = {(r["action"], r["resource"]) for r in rules if r["effect"] == "deny"}
        assert ("edit", "*.env") in denies, f"{agent.key} must deny .env edits"
        assert ("external_directory", "*") in denies, f"{agent.key} must deny external dirs"
        assert ("edit", ".opencode/**") in denies, f"{agent.key} must deny config edits"
        for pattern in agent.write_scope:
            assert not pattern.startswith("/") and ":" not in pattern


def test_shell_profiles_only_allow_known_commands():
    for agent in AGENTS:
        allowed = SHELL_ALLOWLISTS[agent.shell_profile]
        rules = permission_rules(agent)
        allowed_shell = [r["resource"] for r in rules if r["action"] == "shell" and r["effect"] == "allow"]
        assert allowed_shell == allowed
        denied = [r["resource"] for r in rules if r["action"] == "shell" and r["effect"] == "deny"]
        assert "git push *" in denied
        assert "rm *" in denied


def test_default_settings_seeded(db):
    seed_organization(db)
    tiers = db.get(Setting, "model_tiers")
    assert tiers is not None
    assert set(tiers.value) == {"manager", "architect", "worker"}
    execution = db.get(Setting, "execution")
    assert execution.value["max_concurrent_executions"] >= 1


def test_retired_agents_are_kept_and_not_dispatchable(db):
    from app.models import new_id
    from app.org.catalog import ALIASES

    # Simulate an installation that still has the pre-compaction agents.
    for key in ALIASES:
        db.add(Agent(id=new_id("agt"), agent_key=key, name=key, status="idle"))
    db.commit()
    seed_organization(db)
    rows = db.execute(select(Agent)).scalars().all()
    retired = {r.agent_key for r in rows if r.status == "retired"}
    assert retired == set(ALIASES)
    active = {r.agent_key for r in rows if r.status != "retired"}
    assert active == {a.key for a in AGENTS}


def test_catalog_and_db_agree_on_responsibilities(db):
    seed_organization(db)
    for spec in AGENTS:
        row = db.execute(select(Agent).where(Agent.agent_key == spec.key)).scalar_one()
        assert row.name == spec.name
        assert list(row.responsibilities) == list(spec.responsibilities)
        assert row.write_scope == list(spec.write_scope)
        assert row.level == spec.level
