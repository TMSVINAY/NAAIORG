"""Phase 2: agent coordination guards (scope mutex, claims, broker audit)."""

from __future__ import annotations

import json

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import Agent, AuditLog, Project, Task, new_id, now_ms
from app.orchestrator import service
from app.orchestrator.permissions import (
    decide,
    parse_permission_request,
    record_decision,
)


def _factory(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'coord.db'}", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    monkeypatch.setattr("app.db.SessionLocal", factory)
    return factory


def _setup(db):
    project = Project(id=new_id("prj"), name="C", slug=new_id("c"), status="development")
    db.add(project)
    for key, scope in (("frontend-developer", "frontend/**"),
                       ("backend-developer", "backend/**"),
                       ("database-engineer", "database/**")):
        db.add(Agent(id=new_id("agt"), agent_key=key, name=key, status="idle",
                     write_scope=[scope]))
    db.commit()
    agents = {a.agent_key: a for a in db.execute(select(Agent)).scalars().all()}
    return project, agents


def _task(db, project, agent, key, status="in_progress"):
    task = Task(id=new_id("tsk"), project_id=project.id, task_key=key, title=key,
                type="development", status=status, assigned_agent_id=agent.id,
                ready_at=now_ms())
    db.add(task)
    db.commit()
    return task


def test_scope_mutex_serialises_overlapping_agents(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    with factory() as db:
        project, agents = _setup(db)
        running = _task(db, project, agents["backend-developer"], "DEV-RUN")
        by_id = {a.id: a for a in agents.values()}

        # A separate delivery folder may run at the same time.
        qa_task = _task(db, project, agents["frontend-developer"], "DEV-FE", status="backlog")
        assert service._scope_conflict(db, project.id, qa_task, by_id) is False

        # database-engineer also owns backend/migrations/**, so it overlaps.
        pending = _task(db, project, agents["database-engineer"], "DEV-DB", status="backlog")
        assert service._scope_conflict(db, project.id, pending, by_id) is True

        # The same agent may run its own tasks in parallel.
        same = _task(db, project, agents["backend-developer"], "DEV-SAME", status="backlog")
        assert service._scope_conflict(db, project.id, same, by_id) is False
        assert running.id


def test_scope_mutex_ignores_other_projects(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    with factory() as db:
        project, agents = _setup(db)
        other = Project(id=new_id("prj"), name="O", slug=new_id("o"), status="development")
        db.add(other)
        db.commit()
        _task(db, other, agents["backend-developer"], "DEV-OTHER")
        pending = _task(db, project, agents["backend-developer"], "DEV-MINE", status="backlog")
        by_id = {a.id: a for a in agents.values()}
        assert service._scope_conflict(db, project.id, pending, by_id) is False


def test_broker_is_default_deny():
    assert decide("backend-developer", "edit", "frontend/app.tsx").allowed is False
    assert decide("backend-developer", "edit", "backend/app/main.py").allowed is True
    assert decide("backend-developer", "", "").allowed is False
    assert decide("backend-developer", "unknown-action", "backend/x").allowed is False
    assert decide("", "edit", "backend/x").allowed is False


def test_broker_runs_are_audited(tmp_path, monkeypatch):
    factory = _factory(tmp_path, monkeypatch)
    with factory() as db:
        project, agents = _setup(db)
        task = _task(db, project, agents["backend-developer"], "DEV-AUDIT")
        decision = decide("backend-developer", "edit", "frontend/app.tsx")
        record_decision(db, session_id="ses_1", task_id=task.id,
                        agent_key="backend-developer", action="edit",
                        resource="frontend/app.tsx", decision=decision)
        db.commit()
        rows = db.execute(select(AuditLog).where(AuditLog.action == "permission.decision")).scalars().all()
        assert rows and rows[-1].after["allowed"] is False
        assert rows[-1].after["rule"] == "out-of-scope"


def test_permission_event_denies_out_of_scope_and_claims_in_scope(tmp_path, monkeypatch):
    """Wiring: the event consumer answers with the broker and records claims."""
    import asyncio

    from app.models import FileClaim
    from app.opencode.fake import FakeOpenCode

    factory = _factory(tmp_path, monkeypatch)
    with factory() as db:
        project, agents = _setup(db)
        task = _task(db, project, agents["backend-developer"], "DEV-EVT")
        project_id, task_id, agent_id = project.id, task.id, agents["backend-developer"].id

    fake = FakeOpenCode()
    old_oc = service._oc
    service._oc = fake
    service._sessions["ses_evt"] = {
        "task_id": task_id, "project_id": project_id, "agent_id": agent_id,
        "exe_id": None, "workspace": str(tmp_path), "grants": [],
    }

    async def run() -> None:
        service._handle_oc_event({
            "type": "permission.asked",
            "data": {"sessionID": "ses_evt", "id": "req_deny",
                     "permission": {"action": "edit", "path": "frontend/app.tsx"}},
        })
        service._handle_oc_event({
            "type": "permission.asked",
            "data": {"sessionID": "ses_evt", "id": "req_allow",
                     "permission": {"action": "edit", "path": "backend/app/main.py"}},
        })
        await asyncio.sleep(0.05)

    try:
        asyncio.run(run())
    finally:
        service._oc = old_oc
        service._sessions.pop("ses_evt", None)

    with factory() as db:
        decisions = db.execute(
            select(AuditLog).where(AuditLog.action == "permission.decision")
        ).scalars().all()
        allowed = {(d.after or {}).get("resource"): (d.after or {}).get("allowed")
                   for d in decisions}
        assert allowed.get("frontend/app.tsx") is False
        assert allowed.get("backend/app/main.py") is True
        claim = db.execute(select(FileClaim).where(
            FileClaim.path == "backend/app/main.py")).scalar_one()
        assert claim.task_id == task_id


# Captured from a real OpenCode v2.2.0 session (POST /api/session + prompt with
# permission.edit = ask). Do not change without a new live capture.
REAL_ASK_EVENT = {
    "id": "evt_26908bdc3002nh7mrlvf0Tdon9",
    "created": 1797058510276,
    "type": "permission.asked",
    "location": {"directory": "C:\\work\\proj"},
    "data": {
        "id": "per_26908bdc3001ejok0tfNN2zqIO",
        "sessionID": "ses_d96f74b95ffeMROpTgCb2ZWF2h",
        "action": "edit",
        "resources": ["backend/app/main.py"],
        "save": ["*"],
        "metadata": {"files": [{"file": "backend/app/main.py", "status": "added"}]},
        "source": {"type": "tool", "messageID": "msg_1", "id": "call_1"},
    },
}


def test_real_ask_payload_is_parsed():
    assert parse_permission_request(REAL_ASK_EVENT["data"]) == (
        "edit", "backend/app/main.py", "per_26908bdc3001ejok0tfNN2zqIO")


def test_real_ask_event_claims_and_replies(tmp_path, monkeypatch):
    """The live payload shape is answered with a claim and a correct reply."""
    import asyncio

    from app.models import FileClaim
    from app.opencode.fake import FakeOpenCode

    factory = _factory(tmp_path, monkeypatch)
    with factory() as db:
        project, agents = _setup(db)
        task = _task(db, project, agents["backend-developer"], "DEV-LIVE")
        project_id, task_id, agent_id = project.id, task.id, agents["backend-developer"].id

    fake = FakeOpenCode()
    replies: list[tuple[str, str, str]] = []

    async def record_reply(session_id, request_id, reply):
        replies.append((session_id, request_id, reply))

    fake.permission_reply = record_reply
    old_oc = service._oc
    service._oc = fake
    service._sessions["ses_live"] = {
        "task_id": task_id, "project_id": project_id, "agent_id": agent_id,
        "exe_id": None, "workspace": str(tmp_path), "grants": [],
    }
    event = {"type": "permission.asked",
             "data": dict(REAL_ASK_EVENT["data"], sessionID="ses_live")}
    denied = json.loads(json.dumps(event))
    denied["data"]["resources"] = ["frontend/app.tsx"]
    denied["data"]["id"] = "per_denied"

    async def run() -> None:
        service._handle_oc_event(event)
        service._handle_oc_event(denied)
        await asyncio.sleep(0.05)

    try:
        asyncio.run(run())
    finally:
        service._oc = old_oc
        service._sessions.pop("ses_live", None)

    assert (replies[0][1], replies[0][2]) == ("per_26908bdc3001ejok0tfNN2zqIO", "once")
    assert (replies[1][1], replies[1][2]) == ("per_denied", "reject")
    with factory() as db:
        claim = db.execute(select(FileClaim).where(
            FileClaim.path == "backend/app/main.py")).scalar_one()
        assert claim.task_id == task_id
        assert db.execute(select(FileClaim).where(
            FileClaim.path == "frontend/app.tsx")).first() is None


def test_permission_reply_uses_decision_field():
    """OpenCode v2.2.0 requires {"decision": ...}; {"reply": ...} is a 400."""
    import asyncio

    from app.opencode.client import OpenCodeClient

    client = OpenCodeClient(base_url="http://127.0.0.1:9", password="x")
    calls: list[tuple[str, dict]] = []

    async def fake_request(method, path, **kw):
        calls.append((path, kw.get("json")))
        return None

    client._request = fake_request  # type: ignore[assignment]
    try:
        asyncio.run(client.permission_reply("ses_1", "per_1", "once"))
        asyncio.run(client.permission_reply("ses_1", "per_2", "reject"))
        # An unexpected value must never allow the request.
        asyncio.run(client.permission_reply("ses_1", "per_3", "allow"))
    finally:
        asyncio.run(client.aclose())
    assert calls[0] == ("/api/session/ses_1/permission/per_1/reply", {"decision": "once"})
    assert calls[1][1] == {"decision": "reject"}
    assert calls[2][1] == {"decision": "reject"}


def test_interrupted_event_ends_the_wait():
    """A rejected permission ends in session.execution.interrupted."""
    import asyncio

    loop = asyncio.new_event_loop()
    fut = loop.create_future()
    service._waiters["ses_int"] = fut
    try:
        service._handle_oc_event({"type": "session.execution.interrupted",
                                  "data": {"sessionID": "ses_int"}})
    finally:
        service._waiters.pop("ses_int", None)
        loop.close()
    assert fut.done()
    assert isinstance(fut.exception(), RuntimeError)


def test_failed_permission_reply_interrupts_session():
    import asyncio

    from app.opencode.fake import FakeOpenCode

    fake = FakeOpenCode()
    interrupted: list[str] = []

    async def failing_reply(session_id, request_id, reply):
        raise RuntimeError("connection reset")

    async def record_interrupt(session_id):
        interrupted.append(session_id)

    fake.permission_reply = failing_reply
    fake.interrupt = record_interrupt
    old_oc = service._oc
    service._oc = fake
    try:
        asyncio.run(service._reply_permission("ses_x", "per_x", "once"))
    finally:
        service._oc = old_oc
    assert interrupted == ["ses_x"]


def test_permission_request_shapes_are_parsed_safely():
    assert parse_permission_request(
        {"id": "req_1", "permission": {"action": "edit", "path": "backend/a.py"}}
    ) == ("edit", "backend/a.py", "req_1")
    assert parse_permission_request(
        {"id": "req_2", "action": "shell", "command": "npm test"}
    ) == ("shell", "npm test", "req_2")
    action, resource, request_id = parse_permission_request({"id": "req_3", "permission": {}})
    assert action == "" and resource == "" and request_id == "req_3"
    # Empty action is denied, never allowed by accident.
    assert decide("backend-developer", action, resource).allowed is False
