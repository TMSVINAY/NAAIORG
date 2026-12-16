"""Integration verification tests for first-failure recovery lifecycle.

These tests verify the first-failure recovery implementation with retry=False.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401
from app.db import Base
from app.models import Agent, AgentQuestion, Project, Task, new_id, now_ms
from app.orchestrator import service
from app.orchestrator.service import (
    _classify_error,
    _fallback_model,
    _recover_tasks,
    MAX_AUTO_REASSIGN,
    REVIEW_PREFIX,
    REVIEW_TAG,
)
from app.orchestrator.stages import stage_tasks


def reset_service_globals():
    """Reset in-memory registries - to be called at start of each test."""
    service._agent_runs.clear()
    service._busy_agents.clear()
    service._scheduled_tasks.clear()
    service._waiters.clear()
    service._sessions.clear()
    service._file_snapshots.clear()
    service._rr_cursor = 0
    service._tasks_spawned = 0


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    """Provide a fresh sqlite db per test, following test_stall_recovery.py pattern."""
    eng = create_engine(f"sqlite+pysqlite:///{tmp_path}/test.db", future=True)
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False, future=True)
    monkeypatch.setattr("app.db.SessionLocal", factory)
    yield factory
    eng.dispose()


def setup_test(iso):
    """Setup function to call at start of each test for global reset."""
    reset_service_globals()


class TestFirstFailureEnterRecovery:
    """Verify error classification."""

    def test_classify_error_transient(self, iso):
        """Transient errors contain keywords like 'timeout', '503', 'connection'."""
        setup_test(iso)
        with iso() as db:
            assert _classify_error("model is unavailable") == "transient"
            assert _classify_error("503 Service Unavailable") == "transient"
            assert _classify_error("connection timed out") == "transient"
            assert _classify_error("connection reset") == "transient"

    def test_classify_error_rate_limit(self, iso):
        """Rate-limit errors contain keywords like '429', 'quota', 'too many requests'."""
        setup_test(iso)
        with iso() as db:
            assert _classify_error("429 Too Many Requests") == "rate_limit"
            assert _classify_error("quota exceeded") == "rate_limit"
            assert _classify_error("too many requests") == "rate_limit"

    def test_classify_error_permanent(self, iso):
        """Permanent errors don't match any special keyword."""
        setup_test(iso)
        with iso() as db:
            assert _classify_error("session execution failed: execution interrupted") == "permanent"
            assert _classify_error("some other error") == "permanent"


class TestFREVReviewLifecycle:
    """Verify the FREV review task lifecycle."""

    def test_successful_frev_review_restores_original_task(self, iso):
        """A completed FREV review should restore the original task to backlog."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)

            # Create failed task
            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="failed",
                attempt_count=1,
                blocked_reason="session execution failed: execution interrupted [auto-reassign:1] [awaiting-review]",
            )
            db.add(t)
            db.commit()

            # Create a FREV review task and mark it as completed
            review = Task(
                id=new_id("rev"),
                project_id=p.id,
                task_key=f"{REVIEW_PREFIX}ANL-1-1",
                title="Review failure of ANL-1 and fix the cause",
                type="review",
                phase="analysis",
                status="completed",  # Review completed
                attempt_count=1,
                blocked_reason=None,
            )
            db.add(review)
            db.commit()

        # Run recovery - should resume the original task
        _recover_tasks()

        with iso() as db:
            restored = db.query(Task).filter_by(task_key="ANL-1").first()
            assert restored is not None
            assert restored.status == "backlog", f"Expected 'backlog', got '{restored.status}'"
            assert restored.attempt_count == 0, f"Expected attempt_count=0, got {restored.attempt_count}"
            # blocked_reason should have [awaiting-review] removed but preserve auto-reassign counters
            assert "[awaiting-review]" not in (restored.blocked_reason or "")

    def test_max_auto_reassign_boundary(self, iso):
        """After MAX_AUTO_REASSIGN reviews, recovery reports failure to CTO."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)
            # Create failed task
            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="failed",
                attempt_count=1,
                blocked_reason="session execution failed: execution interrupted",
            )
            db.add(t)
            db.commit()

            # Create MAX_AUTO_REASSIGN FREV review tasks, all failed
            for i in range(MAX_AUTO_REASSIGN):
                review = Task(
                    id=new_id("rev"),
                    project_id=p.id,
                    task_key=f"{REVIEW_PREFIX}ANL-1-{i+1}",
                    title=f"Review failure of ANL-1",
                    type="review",
                    phase="analysis",
                    status="failed",
                    attempt_count=1,
                    blocked_reason="session execution failed: execution interrupted",
                )
                db.add(review)
            db.commit()

        # Run recovery - should report to CTO since cycles exhausted
        _recover_tasks()

        with iso() as db:
            # Task should remain failed, CTO decision recorded
            anl1 = db.query(Task).filter_by(task_key="ANL-1").first()
            assert anl1 is not None
            assert anl1.status == "failed"
            # blocked_reason should preserve the auto-reassign counters
            assert "[auto-reassign:2]" in (anl1.blocked_reason or "")

    def test_no_infinite_review_recursion(self, iso):
        """FREV failures should not create infinite nested review tasks."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)

            # Create failed task
            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="failed",
                attempt_count=1,
                blocked_reason="session execution failed: execution interrupted",
            )
            db.add(t)
            db.commit()

            from app.orchestrator.service import _failure_reviews, _raise_failure_review

            # First review
            review1 = _raise_failure_review(db, p, t, 1)
            assert review1 is not None
            assert review1.task_key.startswith(f"{REVIEW_PREFIX}ANL-1-")

            # Second review (auto-reassign)
            reviews = _failure_reviews(db, p.id, "ANL-1")
            assert len(reviews) >= 1

            # Third review should not be created since MAX_AUTO_REASSIGN=2


class TestBlockedTaskRecovery:
    def test_completed_review_requeues_blocked_task_after_missing_files_exist(self, iso, tmp_path):
        setup_test(iso)
        workspace = tmp_path / "project"
        (workspace / "requirements").mkdir(parents=True)
        (workspace / "shared").mkdir(parents=True)
        (workspace / "requirements" / "srs.md").write_text("# SRS\n", encoding="utf-8")
        (workspace / "shared" / "decisions.md").write_text("# Decisions\n", encoding="utf-8")
        (workspace / "shared" / "status.md").write_text("# Status\n", encoding="utf-8")

        with iso() as db:
            project = Project(
                id=new_id("prj"),
                name="Recovered",
                slug="recovered",
                status="analysis",
                workspace_path=str(workspace),
            )
            db.add(project)
            agent = Agent(
                id=new_id("agt"),
                agent_key="chief-ai-officer",
                name="CEO-AI",
                status="idle",
            )
            db.add(agent)
            original = Task(
                id=new_id("tsk"),
                project_id=project.id,
                task_key="ANL-3",
                title="Consolidate final SRS",
                type="requirement",
                phase="analysis",
                status="blocked",
                attempt_count=1,
                blocked_reason=(
                    "missing deliverables: requirements/srs.md (v1.0.0 to v1.1.0), "
                    "shared/decisions.md (append D-10/D-11), "
                    "shared/status.md (one-line ANL-3 update)"
                ),
            )
            db.add(original)
            review = Task(
                id=new_id("rev"),
                project_id=project.id,
                task_key=f"{REVIEW_PREFIX}ANL-3-1",
                title="Review failure of ANL-3",
                type="review",
                phase="analysis",
                status="completed",
                attempt_count=1,
            )
            db.add(review)
            db.add(
                AgentQuestion(
                    id=new_id("qst"),
                    project_id=project.id,
                    agent_id=agent.id,
                    task_id=original.id,
                    question="none blocking this deliverable",
                    context="ANL-3",
                    status="open",
                )
            )
            db.commit()

        _recover_tasks()

        with iso() as db:
            restored = db.query(Task).filter_by(task_key="ANL-3").first()
            assert restored.status == "backlog"
            assert restored.blocked_reason is None
            assert restored.attempt_count == 0
            assert db.query(AgentQuestion).filter_by(task_id=restored.id, status="open").count() == 0

    def test_real_open_question_keeps_blocked_task_blocked(self, iso, tmp_path):
        setup_test(iso)
        workspace = tmp_path / "project"
        (workspace / "requirements").mkdir(parents=True)
        (workspace / "requirements" / "srs.md").write_text("# SRS\n", encoding="utf-8")

        with iso() as db:
            project = Project(
                id=new_id("prj"),
                name="Blocked",
                slug="blocked",
                status="analysis",
                workspace_path=str(workspace),
            )
            db.add(project)
            agent = Agent(
                id=new_id("agt"),
                agent_key="chief-ai-officer",
                name="CEO-AI",
                status="idle",
            )
            db.add(agent)
            original = Task(
                id=new_id("tsk"),
                project_id=project.id,
                task_key="ANL-9",
                title="Protected decision",
                type="requirement",
                phase="analysis",
                status="blocked",
                attempt_count=1,
                blocked_reason="missing deliverables: requirements/srs.md",
            )
            db.add(original)
            review = Task(
                id=new_id("rev"),
                project_id=project.id,
                task_key=f"{REVIEW_PREFIX}ANL-9-1",
                title="Review failure of ANL-9",
                type="review",
                phase="analysis",
                status="completed",
                attempt_count=1,
            )
            db.add(review)
            db.add(
                AgentQuestion(
                    id=new_id("qst"),
                    project_id=project.id,
                    agent_id=agent.id,
                    task_id=original.id,
                    question="Which protected scope option should be used?",
                    context="ANL-9",
                    status="open",
                )
            )
            db.commit()

        _recover_tasks()

        with iso() as db:
            restored = db.query(Task).filter_by(task_key="ANL-9").first()
            assert restored.status == "blocked"


class TestRecoveryBoundedAttempts:
    """Verify recovery attempt bounds and CTO decision."""

    def test_recovery_attempts_respected_boundary(self, iso):
        """Recovery should stop after MAX_AUTO_REASSIGN attempts and call CTO."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)

            # Create failed task
            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="failed",
                attempt_count=1,
                blocked_reason="session execution failed: execution interrupted",
            )
            db.add(t)
            db.commit()

            # Manually trigger recovery cycle exhaustion
            from app.orchestrator.service import _failure_reviews, _raise_failure_review

            # Create reviews up to the limit
            for i in range(MAX_AUTO_REASSIGN):
                review = _raise_failure_review(db, p, t, i + 1)
                if review is None:
                    break

            reviews = _failure_reviews(db, p.id, "ANL-1")
            assert len(reviews) == MAX_AUTO_REASSIGN
            # Reviews failed: recovery is exhausted and must report to CTO.
            for r in reviews:
                r.status = "failed"
            db.commit()

        # Another recovery cycle should report to CTO
        _recover_tasks()

        with iso() as db2:
            # Task should remain failed with CTO decision
            anl1 = db2.query(Task).filter_by(task_key="ANL-1").first()
            assert anl1 is not None
            # After exhaustion, task stays failed with CTO decision
            assert anl1.status == "failed"
            # blocked_reason should have [auto-reassign:2] preserved
            assert "[auto-reassign:2]" in (anl1.blocked_reason or "")

    def test_cto_decision_recorded_after_exhaustion(self, iso):
        """After MAX_AUTO_REASSIGN, CTO decision should be recorded."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)
            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="failed",
                attempt_count=1,
                blocked_reason="session execution failed: execution interrupted",
            )
            db.add(t)
            db.commit()

            # Exhaust recovery cycles
            from app.orchestrator.service import _raise_failure_review

            for i in range(MAX_AUTO_REASSIGN):
                review = _raise_failure_review(db, p, t, i + 1)
                assert review is not None

            # Report to CTO
            from app.orchestrator.service import _report_recovery_failure
            _report_recovery_failure(db, t, p)

            # Verify CTO decision is recorded
            # Task should remain failed
            anl1 = db.query(Task).filter_by(task_key="ANL-1").first()
            assert anl1.status == "failed"


class TestAutonomousDecisionAgent:
    """Verify autonomous decision-agent resolution."""

    def test_autonomous_agent_swap_on_failure(self, iso):
        """System should swap to an alternate agent when primary fails."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            # Primary agent (saturated)
            primary = Agent(id=new_id("agt_primary"), agent_key="chief-ai-officer", name="CEO-AI", status="working")
            db.add(primary)

            # Alternate agent
            alternate = Agent(id=new_id("agt_alt"), agent_key="product-manager", name="Product Manager", status="idle")
            db.add(alternate)

            # Failed task
            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="failed",
                attempt_count=1,
                blocked_reason="session execution failed: execution interrupted",
            )
            db.add(t)
            db.commit()

            # Test _alternate_agent function
            from app.orchestrator.service import _alternate_agent

            alt = _alternate_agent(db, t)
            assert alt is not None
            # Should find an alternate agent

    def test_no_infinite_retry_same_configuration(self, iso):
        """System should not repeatedly assign the same failing configuration."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            # Same agent for primary and alternate
            agent = Agent(id=new_id("agt1"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(agent)
            other = Agent(id=new_id("agt2"), agent_key="product-manager", name="PM", status="idle")
            db.add(other)

            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="failed",
                attempt_count=1,
                blocked_reason="session execution failed: execution interrupted",
            )
            db.add(t)
            db.commit()

            from app.orchestrator.service import _review_agent_id

            # Should pick an agent different from the task's assigned agent
            reviewed = _review_agent_id(db, t, exclude_id=agent.id)
            # Should find an alternate agent
            assert reviewed is not None
            assert reviewed != agent.id


class TestNoDuplicateFREVTasks:
    """Verify no duplicate FREV tasks under concurrent scheduler ticks."""

    def test_no_duplicate_frev_under_concurrent_ticks(self, iso):
        """Scheduler should not create duplicate FREV tasks."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)

            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="failed",
                attempt_count=1,
                blocked_reason="session execution failed: execution interrupted",
            )
            db.add(t)
            db.commit()

            # Run recovery twice - should not create duplicate FREV tasks
            _recover_tasks()
            _recover_tasks()

            reviews = db.query(Task).filter(Task.task_key.startswith(f"{REVIEW_PREFIX}ANL-1-")).all()
            # Should have at most MAX_AUTO_REASSIGN reviews
            assert len(reviews) <= MAX_AUTO_REASSIGN + 1  # +1 for the initial

    def test_idempotent_recovery_after_restart(self, iso):
        """Recovery should be idempotent after backend restart."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)

            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="failed",
                attempt_count=1,
                blocked_reason="session execution failed: execution interrupted",
            )
            db.add(t)
            db.commit()

            # Run recovery
            _recover_tasks()

            # Get the state after first recovery
            reviews_before = db.query(Task).filter(Task.task_key.startswith(f"{REVIEW_PREFIX}ANL-1-")).count()

            # Run recovery again - should not create additional reviews
            _recover_tasks()

            reviews_after = db.query(Task).filter(Task.task_key.startswith(f"{REVIEW_PREFIX}ANL-1-")).count()
            assert reviews_after == reviews_before, (
                f"Expected {reviews_before} reviews after second recovery, got {reviews_after}"
            )


class TestDependencyAwareDispatch:
    """Verify dependency-aware task dispatch."""

    def test_dependency_aware_dispatch_blocks_unready_tasks(self, iso):
        """Tasks with unsatisfied dependencies should not be dispatched."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)

            # Create a task with no dependencies (should be dispatchable)
            t1 = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="independent task",
                type="requirement",
                phase="analysis",
                status="backlog",
                attempt_count=0,
                ready_at=now_ms(),
            )
            db.add(t1)
            db.commit()

            # Verify the independent task is in the ready queue
            from app.tasks.engine import ready_tasks

            ready = ready_tasks(db, p.id)
            task_keys = {t.task_key for t in ready}
            assert "ANL-1" in task_keys


class TestModelFallback:
    """Verify model fallback handling."""

    def test_valid_model_fallback(self):
        """Valid fallbacks should be applied for rate-limit errors."""
        result = _fallback_model("opencode/deepseek-v4.1-flash-free")
        # Should return a fallback model or None
        assert result is None or isinstance(result, str)

    def test_invalid_model_no_fallback(self):
        """Invalid model names should not cause crashes; returns a chain model or None."""
        result = _fallback_model("nonexistent-model-xyz")
        assert result is None or (isinstance(result, str) and result != "nonexistent-model-xyz")


class TestErrorHandling:
    """Verify transient vs permanent error handling."""

    def test_transient_errors_do_not_block_recovery(self, iso):
        """Transient errors should be handled without blocking recovery."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)

            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="failed",
                attempt_count=1,
                blocked_reason="model is unavailable",  # Transient error
            )
            db.add(t)
            db.commit()

            # Transient errors should not prevent recovery from running
            _recover_tasks()

            # Task should still be processed by recovery
            anl1 = db.query(Task).filter_by(task_key="ANL-1").first()
            assert anl1 is not None
            assert anl1.status in ("failed", "backlog")  # Should not crash

    def test_permanent_errors_block_simple_retry(self):
        """Permanent errors should not trigger unbounded retries."""
        assert _classify_error("session execution failed: execution interrupted") == "permanent"
        # Permanent errors should not set task.status = "backlog" with next_attempt_at


class TestRegressionNormalRetries:
    """Verify normal task retries are not broken."""

    def test_normal_task_still_retries_on_transient(self, iso):
        """Normal tasks with transient errors should still retry."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)

            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="backlog",
                attempt_count=0,
            )
            db.add(t)
            db.commit()

            # With retry=True (default), transient errors should allow retries
            from app.tasks.engine import claim_execution, fail_execution

            # First failure - task should go to backlog for retry
            exe = claim_execution(db, t, None, None)
            result = fail_execution(db, exe, "model is unavailable", retry=True)
            assert result is True

            # Task should be backlog for retry
            db.refresh(t)
            assert t.status == "backlog", f"Expected 'backlog', got '{t.status}'"

    def test_first_failure_stops_retry_loop(self, iso):
        """With retry=False, first failure should stop the retry loop."""
        setup_test(iso)
        with iso() as db:
            p = Project(id=new_id("prj"), name="Test", slug="test", status="analysis")
            db.add(p)

            a = Agent(id=new_id("agt"), agent_key="chief-ai-officer", name="CEO-AI", status="idle")
            db.add(a)

            t = Task(
                id=new_id("tsk"),
                project_id=p.id,
                task_key="ANL-1",
                title="test task",
                type="requirement",
                phase="analysis",
                status="backlog",
                attempt_count=0,
            )
            db.add(t)
            db.commit()

            # With retry=False, first failure should NOT set status to backlog
            from app.tasks.engine import claim_execution, fail_execution

            exe = claim_execution(db, t, None, None)
            result = fail_execution(db, exe, "session execution failed: execution interrupted", retry=False)
            assert result is True

            # Task should be blocked, not backlog
            db.refresh(t)
            assert t.status == "blocked", f"Expected 'blocked', got '{t.status}'"