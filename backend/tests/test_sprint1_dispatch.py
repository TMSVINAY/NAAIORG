"""Sprint 1: per-agent parallelism, work stealing, retry backoff and metrics.

These tests exercise the scheduler and retry policy in isolation (no live
OpenCode service). The full end-to-end execution test lives in
`test_orchestrator.py`.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import (
    Agent,
    Project,
    Task,
    TaskDependency,
    TaskExecution,
    new_id,
    now_ms,
)
from app.opencode.fake import FakeOpenCode
from app.orchestrator import service
from app.tasks.engine import complete_execution, ready_tasks
from app import models  # noqa: F401  (register tables)


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'sprint1.db'}", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    monkeypatch.setattr("app.db.SessionLocal", factory)
    return factory


@pytest.fixture(autouse=True)
def _reset_scheduler_state():
    service._agent_runs.clear()
    service._busy_agents.clear()
    service._scheduled_tasks.clear()
    service._rr_cursor = 0
    yield
    service._agent_runs.clear()
    service._busy_agents.clear()
    service._scheduled_tasks.clear()


def _agent(key: str, parallel: int | None = 3, model: str = "opencode/worker-free") -> Agent:
    return Agent(
        id=new_id("agt"), agent_key=key, name=key, status="idle",
        max_parallel_tasks=parallel, model_id=model,
    )


def _project(db) -> Project:
    project = Project(id=new_id("prj"), name="Sprint", slug=new_id("p"),
                      status="development")
    db.add(project)
    db.commit()
    return project


def _task(db, project, agent, key="DEV-1", task_type="development") -> Task:
    task = Task(
        id=new_id("tsk"), project_id=project.id, task_key=key, title=key,
        type=task_type, phase="development", status="backlog",
        assigned_agent_id=agent.id, ready_at=now_ms(),
    )
    db.add(task)
    db.commit()
    return task


# ---------------------------------------------------------------------------
# capacity + work stealing
# ---------------------------------------------------------------------------

def test_agent_limit_defaults_to_one():
    agent = Agent(id="a", agent_key="x", name="x", max_parallel_tasks=None)
    assert service._agent_limit(agent) == 1
    agent.max_parallel_tasks = 4
    assert service._agent_limit(agent) == 4


def test_agent_run_counting_tracks_capacity():
    agent = _agent("backend-developer", parallel=3)
    assert service._agent_slots(agent) == 3
    service._mark_started(agent.id)
    service._mark_started(agent.id)
    assert service._agent_slots(agent) == 1
    assert agent.id in service._busy_agents
    service._mark_finished(agent.id)
    service._mark_finished(agent.id)
    assert service._agent_slots(agent) == 3
    assert agent.id not in service._busy_agents


def test_select_agent_prefers_owner_then_steals(iso):
    with iso() as db:
        owner = _agent("backend-developer", parallel=1)
        thief = _agent("frontend-developer", parallel=2)
        db.add_all([owner, thief])
        db.commit()
        task = _task(db, _project(db), owner)
        by_id = {owner.id: owner, thief.id: thief}
        by_key = {owner.agent_key: owner, thief.agent_key: thief}

        agent, stolen = service._select_agent(task, by_id, by_key)
        assert agent.id == owner.id and stolen is False

        service._agent_runs[owner.id] = 1  # owner is now saturated
        agent, stolen = service._select_agent(task, by_id, by_key)
        assert agent.id == thief.id and stolen is True


def test_select_agent_returns_none_when_everyone_is_saturated(iso):
    with iso() as db:
        owner = _agent("backend-developer", parallel=1)
        other = _agent("frontend-developer", parallel=1)
        db.add_all([owner, other])
        db.commit()
        task = _task(db, _project(db), owner)
        service._agent_runs[owner.id] = 1
        service._agent_runs[other.id] = 1
        agent, stolen = service._select_agent(
            task, {owner.id: owner, other.id: other},
            {owner.agent_key: owner, other.agent_key: other},
        )
        assert agent is None and stolen is False


# ---------------------------------------------------------------------------
# retry classification, backoff and model fallback
# ---------------------------------------------------------------------------

def test_error_classification():
    assert service._classify_error("HTTP 429 Too Many Requests") == "rate_limit"
    assert service._classify_error("FreeUsageLimitError: free-limit reached") == "rate_limit"
    assert service._classify_error("connection reset by peer") == "transient"
    assert service._classify_error("no structured === TASK REPORT ===") == "permanent"


def _settings_stub():
    return SimpleNamespace(
        retry_base_delay_s=5,
        retry_max_delay_s=300,
        rate_limit_delay_s=60,
        rate_limit_max_delay_s=1800,
        max_rate_limit_retries=6,
        model_fallbacks=("opencode/a-free", "opencode/b-free"),
    )


def _execution(db, task, agent, model="opencode/worker-free") -> TaskExecution:
    exe = TaskExecution(task_id=task.id, agent_id=agent.id, status="running",
                        attempt=1, model_used=model)
    db.add(exe)
    db.commit()
    return exe


def test_rate_limit_fails_on_first_failure_and_advances_fallback(iso, monkeypatch):
    monkeypatch.setattr(service, "get_settings", _settings_stub)
    with iso() as db:
        agent = _agent("backend-developer")
        db.add(agent)
        db.commit()
        task = _task(db, _project(db), agent)
        service._fail(db, task, agent, _execution(db, task, agent),
                      "HTTP 429 FreeUsageLimitError: free-limit reached", "ses_1")
        db.commit()
        db.refresh(task)
        # First failure stops the task; no retry is scheduled.
        assert task.status == "failed"
        assert task.next_attempt_at is None
        assert task.model_override == "opencode/a-free"
        assert "free-limit reached" in (task.blocked_reason or "")

        # A later failure still advances the fallback chain.
        service._fail(db, task, agent, _execution(db, task, agent, "opencode/a-free"),
                      "429 rate limit", "ses_2")
        db.commit()
        db.refresh(task)
        assert task.status == "failed"
        assert task.next_attempt_at is None
        assert task.model_override == "opencode/b-free"


def test_transient_error_fails_on_first_failure(iso, monkeypatch):
    monkeypatch.setattr(service, "get_settings", _settings_stub)
    with iso() as db:
        agent = _agent("backend-developer")
        db.add(agent)
        db.commit()
        task = _task(db, _project(db), agent)
        service._fail(db, task, agent, _execution(db, task, agent),
                      "connection reset by peer", "ses_3")
        db.commit()
        db.refresh(task)
        assert task.status == "failed"
        assert task.next_attempt_at is None
        assert task.model_override is None
        assert "connection reset by peer" in (task.blocked_reason or "")


def test_permanent_error_fails_on_first_failure(iso, monkeypatch):
    monkeypatch.setattr(service, "get_settings", _settings_stub)
    with iso() as db:
        agent = _agent("backend-developer")
        db.add(agent)
        db.commit()
        task = _task(db, _project(db), agent)
        service._fail(db, task, agent, _execution(db, task, agent),
                      "no structured === TASK REPORT ===", "ses_4")
        db.commit()
        db.refresh(task)
        assert task.status == "failed"
        assert task.next_attempt_at is None
        assert "no structured === TASK REPORT ===" in (task.blocked_reason or "")


def test_ready_tasks_respects_retry_cooldown(iso):
    with iso() as db:
        agent = _agent("backend-developer")
        db.add(agent)
        db.commit()
        task = _task(db, _project(db), agent)
        task.next_attempt_at = now_ms() + 60_000
        db.commit()
        assert ready_tasks(db, task.project_id) == []

        task.next_attempt_at = now_ms() - 1
        db.commit()
        assert [t.id for t in ready_tasks(db, task.project_id)] == [task.id]


# ---------------------------------------------------------------------------
# metrics
# ---------------------------------------------------------------------------

def test_dependency_release_resets_queue_clock(iso):
    with iso() as db:
        agent = _agent("backend-developer")
        db.add(agent)
        db.commit()
        project = _project(db)
        parent = _task(db, project, agent, "DEV-1")
        child = _task(db, project, agent, "DEV-2")
        db.add(TaskDependency(task_id=child.id, depends_on_task_id=parent.id))
        parent.status = "in_progress"
        child.ready_at = 1
        db.commit()
        exe = _execution(db, parent, agent)

        complete_execution(db, exe, "done")
        db.refresh(child)
        assert child.ready_at is not None and child.ready_at > 1


@pytest.mark.asyncio
async def test_execute_records_queue_wait_latency_and_model(iso, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    with iso() as db:
        agent = _agent("backend-developer", parallel=2, model="opencode/test-model")
        db.add(agent)
        db.commit()
        project = _project(db)
        project.workspace_path = str(workspace)
        db.commit()
        task = _task(db, project, agent)
        task.ready_at = now_ms() - 5_000
        db.commit()
        ids = (task.id, project.id, agent.id)

    fake = FakeOpenCode()
    old_oc = service._oc
    service._oc = fake
    consumer = asyncio.create_task(service._event_consumer())
    try:
        await asyncio.wait_for(service._execute(*ids), timeout=20)
    finally:
        service._oc = old_oc
        consumer.cancel()

    with iso() as db:
        exe = db.query(TaskExecution).filter_by(task_id=ids[0]).first()
        assert exe is not None
        assert exe.queue_wait_ms is not None and exe.queue_wait_ms >= 4_000
        assert exe.latency_ms is not None and exe.latency_ms >= 0
        assert exe.model_used == "opencode/test-model"


def test_dispatch_metrics_endpoint(client):
    resp = client.get("/api/metrics/dispatch", params={"hours": 0})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "executions" in body and "by_agent" in body
    assert "avg_queue_wait_ms" in body and "p95_latency_ms" in body


def test_extract_usage_handles_payload_variants():
    assert service._extract_usage(
        {"usage": {"inputTokens": 10, "outputTokens": 5, "totalCost": 0.02}}
    ) == (10, 5, 0.02)
    assert service._extract_usage(
        {"tokens": {"input": 10, "output": 5}, "cost": 0.02}
    ) == (10, 5, 0.02)
    assert service._extract_usage({"input_tokens": 3}) == (3, None, None)
    assert service._extract_usage({"usage": {"prompt_tokens": 7, "completion_tokens": 2}}) == (7, 2, None)
