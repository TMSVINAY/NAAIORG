"""Phase 2: runtime permission enforcement, file claims and decision limits.

These tests exercise the security boundary directly. They do not need the
OpenCode service.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from sqlalchemy import select

from app.decisions.service import auto_resolve_question, create_proposal, resolve_decision
from app.governance.policy import check_action, check_shell, check_write
from app.models import Agent, AgentQuestion, Decision, FileClaim, Project, Task, TaskExecution, new_id, now_ms
from app.orchestrator.permissions import (
    claim_path,
    claim_holder,
    grants_for_task,
    release_claims,
    renew_claims,
    snapshot_workspace,
    sweep_expired_claims,
    verify_and_recover,
)
from app.org.seed import seed_organization


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------

def test_out_of_scope_edit_denied():
    decision = check_write("frontend-developer", "backend/app/main.py")
    assert decision.allowed is False
    assert decision.rule == "out-of-scope"


def test_in_scope_edit_allowed():
    assert check_write("frontend-developer", "frontend/src/App.tsx").allowed is True
    assert check_write("backend-developer", "backend/app/api/main.py").allowed is True


def test_hard_deny_blocks_every_agent_even_with_grant():
    protected = [".env", "opencode.jsonc", ".opencode/agents/cto.md", "AGENTS.md",
                 "backend/app/org/catalog.py", "backend/app/governance/policy.py"]
    for key in ("cto", "decision-manager", "backend-developer", "devops-engineer"):
        for path in protected:
            decision = check_write(key, path, grants=["**"])
            assert decision.allowed is False, f"{key} could write {path}"
            assert decision.rule == "hard-deny"


def test_grant_is_limited_to_its_patterns():
    assert check_write("chief-ai-officer", "testing/test-report.md",
                       grants=["testing/**"]).allowed is True
    assert check_write("chief-ai-officer", "backend/app/main.py",
                       grants=["testing/**"]).allowed is False
    # An unrestricted grant string is ignored.
    assert check_write("chief-ai-officer", "backend/app/main.py", grants=["**"]).allowed is False


def test_path_escape_denied():
    assert check_write("backend-developer", "../../etc/passwd").allowed is False
    assert check_write("backend-developer", "/etc/passwd").allowed is False
    assert check_write("backend-developer", "C:/Windows/system32/x.py").allowed is False


def test_shell_allowlist_and_denylist():
    denied_npm = check_shell("frontend-developer", "npm test")
    assert denied_npm.allowed is False and denied_npm.rule == "shell-allowlist"
    assert check_shell("frontend-developer", "git status").allowed is True
    assert check_shell("frontend-developer", "git push origin main").allowed is False
    assert check_shell("frontend-developer", "rm -rf node_modules").allowed is False
    assert check_shell("frontend-developer", "curl http://example.com").allowed is False
    assert check_shell("frontend-developer", "ls && rm x").allowed is False
    assert check_shell("frontend-developer", "echo $(whoami)").allowed is False
    # No shell at all.
    assert check_shell("product-manager", "ls").allowed is False


def test_shell_safe_read_allowed_and_test_commands_checked():
    # Safe read-only + git inspection.
    assert check_shell("backend-developer", "git status --short").allowed is True
    assert check_shell("backend-developer", "ls -la").allowed is True
    # python -m pytest is not in the dev allowlist and stays denied.
    denied_python = check_shell("backend-developer", "python -m pytest -q 2>&1 | tee results.log")
    assert denied_python.allowed is False and denied_python.rule == "shell-allowlist"
    # QA has the test profile, which allows pytest and tee only.
    assert check_shell("qa-engineer", "pytest -q | tee test-output.log").allowed is True


def test_shell_restricted_and_dangerous_are_denied():
    # Redirect outside the workspace.
    assert check_shell("backend-developer", "git diff > C:/Windows/x.txt").allowed is False
    assert check_shell("backend-developer", "git diff > ../escape.txt").allowed is False
    # Arbitrary deletion and privilege escalation.
    assert check_shell("backend-developer", "rm -rf node_modules").allowed is False
    assert check_shell("backend-developer", "sudo ls").allowed is False
    # Dangerous unparsable constructs stay denied (never turned into allow).
    for cmd in ("echo $(whoami)", "echo `whoami`", "sleep 1 &"):
        assert check_shell("backend-developer", cmd).allowed is False
        assert check_shell("backend-developer", cmd).rule == "unparsable"
    # Unsupported but harmless command is safely denied by the allowlist.
    denied = check_shell("backend-developer", "frobnicate --fast")
    assert denied.allowed is False and denied.rule == "shell-allowlist"


def test_real_v251_shell_payload_is_reassembled_and_checked():
    from app.orchestrator.permissions import parse_permission_request

    payload = {
        "id": "per_test", "sessionID": "ses_test", "action": "shell",
        "resources": ["python -m pytest -q 2>&1", "tee capture_test.log"],
    }
    action, resource, request_id = parse_permission_request(payload)
    assert action == "shell" and request_id == "per_test"
    assert resource == "python -m pytest -q 2>&1 | tee capture_test.log"
    denied = check_shell("backend-developer", resource)
    assert denied.allowed is False and denied.rule == "shell-allowlist"


def test_arbitrary_code_execution_forms_stay_denied():
    denied_commands = (
        "python -c 'print(1)'",
        "python3 -c 'print(1)'",
        "node -e 'console.log(1)'",
        "npm test",
        "npm run build",
        "npx vite --version",
        "sudo ls",
        "frobnicate --fast",
        "git push origin main",
    )
    for command in denied_commands:
        decision = check_shell("backend-developer", command)
        assert decision.allowed is False, command
    # QA may run the exact pytest command prefix, but not node/npm/npx.
    for command in ("node -e '1'", "npm test", "npx jest", "python -c '1'"):
        assert check_shell("qa-engineer", command).allowed is False, command


def test_unknown_action_and_retired_agent_deny():
    assert check_action("backend-developer", "approve_payment", "x").allowed is False
    assert check_action("backend-developer", "webfetch", "http://example.com").allowed is False
    assert check_action("business-analyst", "edit", "product-management/x.md").allowed is False
    assert check_action("", "edit", "frontend/x").allowed is False


# ---------------------------------------------------------------------------
# File claims
# ---------------------------------------------------------------------------

@pytest.fixture()
def seeded(db):
    seed_organization(db)
    db.commit()
    return db


def _project_task(db, key="DEV-1", agent_key="backend-developer", phase="development"):
    project = Project(id=new_id("prj"), name="P", slug=new_id("p"), status="development")
    db.add(project)
    db.commit()
    agent = db.execute(select(Agent).where(Agent.agent_key == agent_key)).scalar_one()
    task = Task(id=new_id("tsk"), project_id=project.id, task_key=key, title=key,
                type="development", phase=phase, status="in_progress",
                assigned_agent_id=agent.id, write_grants=[])
    db.add(task)
    db.commit()
    return project, task, agent


def test_claim_conflict_blocks_second_agent(seeded):
    db = seeded
    project, first, _ = _project_task(db, "DEV-1")
    _, second, _ = _project_task(db, "DEV-2")
    ok, _ = claim_path(db, project_id=project.id, task_id=first.id, agent_id=first.assigned_agent_id,
                       session_id="ses_1", path="backend/app/main.py")
    assert ok is True
    blocked, reason = claim_path(db, project_id=project.id, task_id=second.id,
                                 agent_id=second.assigned_agent_id, session_id="ses_2",
                                 path="backend/app/main.py")
    assert blocked is False
    assert "another agent" in reason
    # The same task may renew its own claim.
    again, _ = claim_path(db, project_id=project.id, task_id=first.id,
                          agent_id=first.assigned_agent_id, session_id="ses_1",
                          path="backend/app/main.py")
    assert again is True


def test_claims_release_on_completion_and_expiry(seeded):
    db = seeded
    project, task, _ = _project_task(db)
    claim_path(db, project_id=project.id, task_id=task.id, agent_id=task.assigned_agent_id,
               session_id="ses_expire", path="backend/expire.py")
    claim = db.execute(select(FileClaim).where(FileClaim.path == "backend/expire.py")).scalar_one()
    claim.heartbeat_at = now_ms() - 2 * 60 * 60 * 1000
    db.commit()
    assert sweep_expired_claims(db, ttl_s=1800) >= 1
    assert claim_holder(db, project.id, "backend/expire.py") is None

    claim_path(db, project_id=project.id, task_id=task.id, agent_id=task.assigned_agent_id,
               session_id="ses_2", path="backend/b.py")
    before = db.execute(select(FileClaim).where(
        FileClaim.path == "backend/b.py")).scalar_one().heartbeat_at
    assert renew_claims(db, "ses_2") == 1
    assert db.execute(select(FileClaim).where(
        FileClaim.path == "backend/b.py")).scalar_one().heartbeat_at >= before
    assert release_claims(db, session_id="ses_2", reason="completed") == 1
    assert claim_holder(db, project.id, "backend/b.py") is None


def test_recovery_grants_are_stage_limited(seeded):
    db = seeded
    _, task, _ = _project_task(db, "TOP-REC-QA-1", phase="qa")
    task.type = "management"
    db.commit()
    grants = grants_for_task(task)
    assert "testing/**" in grants
    assert "**" not in grants
    assert "backend/**" not in grants


# ---------------------------------------------------------------------------
# Workspace guard
# ---------------------------------------------------------------------------

def _execution(db, project, task):
    exe = TaskExecution(id=new_id("exe"), task_id=task.id, agent_id=task.assigned_agent_id,
                        session_id="ses_guard", status="running")
    db.add(exe)
    db.commit()
    return exe


def test_guard_restores_out_of_scope_write(seeded, tmp_path):
    db = seeded
    project, task, _ = _project_task(db)
    exe = _execution(db, project, task)
    workspace = tmp_path / "ws"
    (workspace / "frontend").mkdir(parents=True)
    target = workspace / "frontend" / "app.js"
    target.write_text("original", encoding="utf-8")

    before = snapshot_workspace(workspace)
    target.write_text("agent change", encoding="utf-8")

    records = verify_and_recover(
        db, execution=exe, project_id=project.id, task_id=task.id,
        agent_key="backend-developer", grants=[], workspace=workspace,
        before=before, session_id="ses_guard",
    )
    assert records and records[0]["status"] == "restored"
    assert target.read_text(encoding="utf-8") == "original"
    db.commit()
    db.refresh(exe)
    assert exe.modified_files


def test_guard_never_overwrites_another_writer(seeded, tmp_path):
    db = seeded
    project, task, _ = _project_task(db)
    _execution(db, project, task)
    workspace = tmp_path / "ws2"
    (workspace / "frontend").mkdir(parents=True)
    target = workspace / "frontend" / "app.js"
    target.write_text("original", encoding="utf-8")
    before = snapshot_workspace(workspace)

    target.write_text("agent change", encoding="utf-8")
    after = snapshot_workspace(workspace)  # state when the session ended
    # A second writer changes the file after the session wrote it.
    target.write_text("user change", encoding="utf-8")

    records = verify_and_recover(
        db, execution=None, project_id=project.id, task_id=task.id,
        agent_key="backend-developer", grants=[], workspace=workspace,
        before=before, session_id="ses_guard", after=after,
    )
    assert records and records[0]["status"] == "third_party_modified"
    assert target.read_text(encoding="utf-8") == "user change"


def test_guard_quarantines_new_out_of_scope_file(seeded, tmp_path):
    db = seeded
    project, task, _ = _project_task(db)
    workspace = tmp_path / "ws3"
    workspace.mkdir()
    before = snapshot_workspace(workspace)
    target = workspace / "ops" / "deploy.sh"
    target.parent.mkdir()
    target.write_text("echo hi", encoding="utf-8")

    records = verify_and_recover(
        db, execution=None, project_id=project.id, task_id=task.id,
        agent_key="backend-developer", grants=[], workspace=workspace,
        before=before, session_id="ses_guard",
    )
    assert records and records[0]["status"] == "quarantined"
    assert not target.exists()
    quarantined = workspace / ".quarantine" / "ses_guard" / "ops" / "deploy.sh"
    assert quarantined.exists()


# ---------------------------------------------------------------------------
# Decision limits
# ---------------------------------------------------------------------------

def _question(db, text, key="qst_1"):
    project = Project(id=new_id("prj"), name="D", slug=new_id("d"), status="development")
    db.add(project)
    db.commit()
    row = AgentQuestion(id=key, project_id=project.id, question=text, status="open")
    db.add(row)
    db.commit()
    return row


def test_security_question_is_not_auto_resolved(seeded):
    db = seeded
    q = _question(db, "Should we disable the auth check to fix the failing test? security bypass")
    decision = auto_resolve_question(db, q.id)
    assert decision is not None
    assert decision.status == "proposed"
    assert decision.kind in ("security", "permission")
    assert decision.risk_assessment.get("protected") is True
    db.refresh(q)
    assert q.status == "open", "a protected question stays open for the CTO"


def test_phase_boundary_question_is_not_auto_resolved(seeded):
    db = seeded
    q = _question(db, "Can we advance to the next phase now?", key="qst_2")
    decision = auto_resolve_question(db, q.id)
    assert decision.status == "proposed"
    assert decision.kind == "phase_boundary"
    db.refresh(q)
    assert q.status == "open"


def test_decision_manager_cannot_resolve_protected_kind(seeded):
    db = seeded
    proposal = create_proposal(db, title="Exempt a critical finding", kind="security",
                              actor_type="agent", actor_id="security-engineer")
    with pytest.raises(ValueError, match="protected"):
        resolve_decision(db, proposal.id, decided_by="decision-manager", actor_type="agent",
                         selected_decision="Exempt it")
    with pytest.raises(ValueError, match="protected"):
        resolve_decision(db, proposal.id, decided_by="deputy:decision-manager",
                         actor_type="agent", selected_decision="Exempt it")


def test_phase_decision_requires_the_user(seeded):
    db = seeded
    proposal = create_proposal(db, title="Start phase 3", kind="phase_boundary",
                               actor_type="agent", actor_id="chief-ai-officer")
    with pytest.raises(ValueError, match="phase boundary"):
        resolve_decision(db, proposal.id, decided_by="cto", actor_type="agent",
                         selected_decision="Start it")


def test_decision_module_cannot_advance_a_stage():
    from app.decisions import service as decision_service

    source = inspect.getsource(decision_service)
    assert "_advance_stage" not in source
    assert "_advance_project" not in source
    assert "import app.orchestrator" not in source
