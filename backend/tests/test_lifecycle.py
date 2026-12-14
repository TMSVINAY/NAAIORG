"""Phase 3 M1: durable execution lifecycle, ownership and the dispatcher lease."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError

from app.db import db_session
from app.models import Agent, Project, Task, TaskExecution, TaskStateTransition, new_id, now_ms
from app.orchestrator import lease
from app.orchestrator.lifecycle import (
    IllegalTransition,
    active_agent_counts,
    is_terminal,
    set_owner,
    transition,
)
from app.tasks.engine import claim_execution, complete_execution, fail_execution


# ---------------------------------------------------------------------------
# fixtures / helpers
# ---------------------------------------------------------------------------

_CREATED: dict[str, list[str]] = {"task": [], "project": [], "agent": []}


@pytest.fixture(autouse=True)
def _no_shared_state(db):
    """Remove every row these tests created.

    The suite uses one shared database, and the organisation tests count agents.
    Leaving test agents behind would change their expected numbers.
    """
    _CREATED["task"].clear()
    _CREATED["project"].clear()
    _CREATED["agent"].clear()
    yield
    from app.models import OrchestratorLease

    # A test can leave an open write transaction (a compare-and-set UPDATE that
    # matched no rows, for example). End it before the cleanup below writes on
    # another connection, or SQLite reports "database is locked".
    db.rollback()

    with db_session() as s:
        if _CREATED["task"]:
            s.query(TaskStateTransition).filter(
                TaskStateTransition.task_id.in_(_CREATED["task"])).delete(
                synchronize_session=False)
            s.query(TaskExecution).filter(
                TaskExecution.task_id.in_(_CREATED["task"])).delete(
                synchronize_session=False)
            s.query(Task).filter(Task.id.in_(_CREATED["task"])).delete(
                synchronize_session=False)
        if _CREATED["project"]:
            s.query(Project).filter(Project.id.in_(_CREATED["project"])).delete(
                synchronize_session=False)
        if _CREATED["agent"]:
            s.query(Agent).filter(Agent.id.in_(_CREATED["agent"])).delete(
                synchronize_session=False)
        s.query(OrchestratorLease).delete(synchronize_session=False)
        s.commit()


def _fixtures(db, key="M1"):
    p = Project(id=new_id("prj"), name=f"M1 {key}", slug=f"m1-{key.lower()}-{new_id('x')[-6:]}",
                status="development")
    # agent_key is unique in the schema, so every test uses its own key.
    a = Agent(id=new_id("agt"), agent_key=f"backend-developer-{key.lower()}",
              name="BD", status="idle")
    db.add_all([p, a])
    db.commit()
    t = Task(id=new_id("tsk"), project_id=p.id, task_key=f"{key}-1", title="t",
             type="development", phase="development", status="backlog",
             assigned_agent_id=a.id)
    db.add(t)
    db.commit()
    _CREATED["project"].append(p.id)
    _CREATED["agent"].append(a.id)
    _CREATED["task"].append(t.id)
    return p, a, t


def _claimed(db, key="M1"):
    p, a, t = _fixtures(db, key)
    exe = claim_execution(db, t, a.id, None, instance_id="inst_test")
    return p, a, t, exe


# ---------------------------------------------------------------------------
# claiming and duplicate prevention
# ---------------------------------------------------------------------------

def test_claim_persists_state_and_history(db):
    p, a, t, exe = _claimed(db, "CLAIM")
    row = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert row.state == "dispatching"
    assert row.status == "running"          # legacy value kept in parallel
    assert row.attempt == 1
    assert row.instance_id == "inst_test"
    assert row.ownership_epoch == 1
    assert row.state_changed_at is not None

    history = (db.query(TaskStateTransition)
               .filter_by(execution_id=exe.id)
               .order_by(TaskStateTransition.created_at)
               .all())
    assert [(h.from_state, h.to_state) for h in history] == [
        (None, "pending"), ("pending", "dispatching")
    ]
    assert all(h.task_id == t.id for h in history)
    assert t.status == "in_progress"


def test_second_claim_is_rejected(db):
    p, a, t, exe = _claimed(db, "DUP")
    with pytest.raises(RuntimeError):
        claim_execution(db, t, a.id, None, instance_id="inst_other")
    assert db.query(TaskExecution).filter_by(task_id=t.id).count() == 1
    assert t.attempt_count == 1


def test_database_refuses_second_active_row(db):
    p, a, t, exe = _claimed(db, "IDX")
    db.add(TaskExecution(id=new_id("exe"), task_id=t.id, status="running",
                         state="running"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    assert db.query(TaskExecution).filter_by(task_id=t.id).count() == 1


# ---------------------------------------------------------------------------
# transitions
# ---------------------------------------------------------------------------

def test_transition_writes_history_and_legacy_status(db):
    p, a, t, exe = _claimed(db, "TRN")
    exe = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert transition(db, exe, "running", reason_code="session_created") is True
    row = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert row.state == "running" and row.status == "running"
    last = (db.query(TaskStateTransition)
            .filter_by(execution_id=exe.id)
            .order_by(TaskStateTransition.created_at.desc()).first())
    assert (last.from_state, last.to_state, last.reason_code) == (
        "dispatching", "running", "session_created")


def test_illegal_transition_is_rejected(db):
    p, a, t, exe = _claimed(db, "ILL")
    transition(db, exe, "running", reason_code="go")
    exe = db.query(TaskExecution).filter_by(id=exe.id).one()
    with pytest.raises(IllegalTransition):
        transition(db, exe, "pending")
    with pytest.raises(IllegalTransition):
        transition(db, exe, "queued")
    assert db.query(TaskExecution).filter_by(id=exe.id).one().state == "running"


def test_unknown_state_is_rejected(db):
    p, a, t, exe = _claimed(db, "UNK")
    exe = db.query(TaskExecution).filter_by(id=exe.id).one()
    with pytest.raises(IllegalTransition):
        transition(db, exe, "finished")


def test_terminal_state_is_final(db):
    p, a, t, exe = _claimed(db, "TERM")
    transition(db, exe, "running", reason_code="go")
    exe = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert transition(db, exe, "completed", reason_code="done") is True
    exe = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert is_terminal(exe.state)
    with pytest.raises(IllegalTransition):
        transition(db, exe, "running")
    with pytest.raises(IllegalTransition):
        transition(db, exe, "retrying")


def test_compare_and_set_rejects_a_stale_writer(db):
    p, a, t, exe = _claimed(db, "CAS")
    exe = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert transition(db, exe, "running", reason_code="go") is True

    # A second worker still believes the row is `dispatching`.
    stale = TaskExecution(id=exe.id, task_id=t.id, state="dispatching")
    assert transition(db, stale, "completed", reason_code="stale") is False
    assert db.query(TaskExecution).filter_by(id=exe.id).one().state == "running"

    # Explicit from_state mismatch is refused before any write.
    fresh = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert transition(db, fresh, "completed", from_state="dispatching") is False
    assert db.query(TaskExecution).filter_by(id=exe.id).one().state == "running"


def test_completion_twice_is_idempotent(db):
    p, a, t, exe = _claimed(db, "IDEM")
    transition(db, exe, "running", reason_code="go")
    exe = db.query(TaskExecution).filter_by(id=exe.id).one()
    complete_execution(db, exe, "done")
    before = db.query(TaskStateTransition).filter_by(execution_id=exe.id).count()
    exe = db.query(TaskExecution).filter_by(id=exe.id).one()
    complete_execution(db, exe, "done again")
    after = db.query(TaskStateTransition).filter_by(execution_id=exe.id).count()
    assert before == after
    assert db.query(TaskExecution).filter_by(id=exe.id).one().state == "completed"


def test_legacy_row_without_state_still_transitions(db):
    p, a, t = _fixtures(db, "LEGACY")
    row = TaskExecution(id=new_id("exe"), task_id=t.id, status="running", attempt=1)
    db.add(row)
    db.commit()
    assert row.state is None
    assert transition(db, row, "completed", reason_code="legacy") is True
    row = db.query(TaskExecution).filter_by(id=row.id).one()
    assert row.state == "completed" and row.status == "succeeded"
    assert t.status == "completed"


def test_fail_execution_sets_terminal_state(db):
    p, a, t, exe = _claimed(db, "FAIL")
    transition(db, exe, "running", reason_code="go")
    exe = db.query(TaskExecution).filter_by(id=exe.id).one()
    fail_execution(db, exe, "boom", retry=False)
    row = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert row.state == "failed" and row.status == "failed"


# ---------------------------------------------------------------------------
# ownership
# ---------------------------------------------------------------------------

def test_ownership_epoch_compare_and_set(db):
    p, a, t, exe = _claimed(db, "OWN")
    row = db.query(TaskExecution).filter_by(id=exe.id).one()
    epoch = row.ownership_epoch
    assert set_owner(db, exe.id, "inst_second", expected_epoch=epoch + 1) is False
    assert set_owner(db, exe.id, "inst_second", expected_epoch=epoch) is True
    row = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert row.instance_id == "inst_second"
    assert row.ownership_epoch == epoch + 1


def test_ownership_transfer_uses_current_epoch(db):
    """A stale epoch cannot take a row back from its new owner."""
    p, a, t, exe = _claimed(db, "OWN2")
    assert set_owner(db, exe.id, "inst_a", expected_epoch=1) is True
    assert set_owner(db, exe.id, "inst_b", expected_epoch=1) is False
    assert db.query(TaskExecution).filter_by(id=exe.id).one().instance_id == "inst_a"


def test_stale_worker_cannot_write_after_ownership_transfer(db):
    """A at epoch 1, A loses it, B at epoch 2, A's epoch-1 update fails.

    This runs on the production ownership write path (``set_owner``), which is
    the compare-and-set every persisted execution update relies on.
    """
    p, a, t, exe = _claimed(db, "EPOCH")

    # Worker A acquires ownership at epoch 1.
    assert set_owner(db, exe.id, "inst_a", expected_epoch=1) is True
    assert db.query(TaskExecution).filter_by(id=exe.id).one().ownership_epoch == 2

    # A loses the lease; worker B takes the row over at the next epoch.
    assert set_owner(db, exe.id, "inst_b", expected_epoch=2) is True
    owner = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert (owner.instance_id, owner.ownership_epoch) == ("inst_b", 3)

    # A still believes it owns epoch 1: its persisted update is rejected.
    assert set_owner(db, exe.id, "inst_a", expected_epoch=1) is False
    assert set_owner(db, exe.id, "inst_a", expected_epoch=2) is False
    unchanged = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert (unchanged.instance_id, unchanged.ownership_epoch) == ("inst_b", 3)

    # B updates at the current epoch: it succeeds.
    assert set_owner(db, exe.id, "inst_b", expected_epoch=3) is True
    assert db.query(TaskExecution).filter_by(id=exe.id).one().ownership_epoch == 4

    # A stale lifecycle write is also refused by the state compare-and-set:
    # the worker still believes the row is `running`, but it is `dispatching`.
    stale = TaskExecution(id=exe.id, task_id=t.id, state="running")
    assert transition(db, stale, "completed", reason_code="stale") is False


def test_active_agent_counts_reads_the_database(db):
    p, a, t, exe = _claimed(db, "CNT")
    counts = active_agent_counts(db)
    assert counts.get(a.id, 0) >= 1
    transition(db, db.query(TaskExecution).filter_by(id=exe.id).one(), "running",
               reason_code="go")
    assert active_agent_counts(db).get(a.id, 0) >= 1
    complete_execution(db, db.query(TaskExecution).filter_by(id=exe.id).one(), "done")
    assert active_agent_counts(db).get(a.id, 0) == 0


# ---------------------------------------------------------------------------
# boot recovery (M1 behaviour: close and requeue, no server reconciliation)
# ---------------------------------------------------------------------------

def test_boot_recovery_closes_and_requeues(db):
    from app.orchestrator import service

    p, a, t, exe = _claimed(db, "BOOT")
    transition(db, db.query(TaskExecution).filter_by(id=exe.id).one(), "running",
               reason_code="go")
    a.status = "working"
    a.current_task_id = t.id
    db.commit()

    # Run recovery in this session so it sees the test's uncommitted rows.
    service.recover_on_boot(db)
    db.expire_all()
    row = db.query(TaskExecution).filter_by(id=exe.id).one()
    assert row.state == "cancelled"
    assert row.status == "interrupted"       # same visible value as before M1
    task = db.query(Task).filter_by(id=t.id).one()
    assert task.status == "backlog"
    agent = db.query(Agent).filter_by(id=a.id).one()
    assert agent.status == "idle"
    last = (db.query(TaskStateTransition)
            .filter_by(execution_id=exe.id)
            .order_by(TaskStateTransition.created_at.desc()).first())
    assert last.reason_code == "restart_orphan"


def test_boot_recovery_leaves_terminal_rows_alone(db):
    from app.orchestrator import service

    p, a, t, exe = _claimed(db, "BOOT2")
    transition(db, db.query(TaskExecution).filter_by(id=exe.id).one(), "running",
               reason_code="go")
    complete_execution(db, db.query(TaskExecution).filter_by(id=exe.id).one(), "done")
    before = db.query(TaskStateTransition).filter_by(execution_id=exe.id).count()

    service.recover_on_boot(db)

    assert db.query(TaskStateTransition).filter_by(execution_id=exe.id).count() == before
    assert db.query(TaskExecution).filter_by(id=exe.id).one().state == "completed"


# ---------------------------------------------------------------------------
# dispatcher lease
# ---------------------------------------------------------------------------

def _clear_lease():
    with db_session() as s:
        from app.models import OrchestratorLease
        row = s.get(OrchestratorLease, lease.LEASE_ID)
        if row is not None:
            s.delete(row)
            s.commit()


def test_lease_acquire_renew_release(db):
    _clear_lease()
    with db_session() as s:
        assert lease.acquire(s, instance_id="a", ttl_s=60) is True
        assert lease.is_held_by(s, "a") is True
        info = lease.holder(s)
        assert info and info["instance_id"] == "a" and info["expired"] is False

        # A different instance cannot take a live lease.
        assert lease.acquire(s, instance_id="b", ttl_s=60) is False
        assert lease.is_held_by(s, "a") is True

        assert lease.renew(s, instance_id="a", ttl_s=60) is True
        assert lease.renew(s, instance_id="b", ttl_s=60) is False

        assert lease.release(s, instance_id="b") is False
        assert lease.release(s, instance_id="a") is True
        assert lease.is_held_by(s, "a") is False

        # A released lease is free for the next process.
        assert lease.acquire(s, instance_id="b", ttl_s=60) is True
    _clear_lease()


def test_expired_lease_is_taken_over(db):
    _clear_lease()
    with db_session() as s:
        assert lease.acquire(s, instance_id="dead", ttl_s=60) is True
        row = lease.current(s)
        row.expires_at = now_ms() - 1000
        s.commit()
        assert lease.is_held_by(s, "dead") is False
        assert lease.acquire(s, instance_id="alive", ttl_s=60) is True
        assert lease.is_held_by(s, "alive") is True
    _clear_lease()


def test_force_acquire_overrides_a_live_lease(db):
    _clear_lease()
    with db_session() as s:
        assert lease.acquire(s, instance_id="old", ttl_s=60) is True
        assert lease.acquire(s, instance_id="new", ttl_s=60) is False
        assert lease.acquire(s, instance_id="new", ttl_s=60, force=True) is True
        assert lease.holder(s)["instance_id"] == "new"
    _clear_lease()
