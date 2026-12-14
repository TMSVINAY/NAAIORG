"""phase 3 M1: durable execution state, transition history and dispatcher lease

Revision ID: c5a1e8b3d7f2
Revises: b3d7e1a9c5f2
Create Date: 2026-12-12 00:00:00.000000

Additive only. No existing row is deleted and no historical column is rewritten.
`task_executions.status` keeps its meaning; the new `state` column is backfilled
once and then written in parallel.

The upgrade is guarded: a database that an earlier ``create_all()`` start-up
already gave the new tables is adopted instead of failing on a duplicate table.
A fresh database gets exactly the same objects.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c5a1e8b3d7f2"
down_revision: Union[str, Sequence[str], None] = "b3d7e1a9c5f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Legacy status -> durable state. `interrupted` and `rejected_duplicate` are
# terminal in the new vocabulary; the old status text stays untouched.
_BACKFILL = (
    ("running", "running"),
    ("succeeded", "completed"),
    ("failed", "failed"),
    ("interrupted", "failed"),
    ("rejected_duplicate", "cancelled"),
)

_NEW_EXECUTION_COLUMNS = (
    ("state", sa.String(20)),
    ("state_changed_at", sa.Integer()),
    ("instance_id", sa.String(60)),
    ("ownership_epoch", sa.Integer()),
    ("cancel_requested_at", sa.Integer()),
    ("cancel_reason", sa.String(120)),
)

_TRANSITION_INDEXES = (
    ("ix_tst_task", ["task_id", "created_at"]),
    ("ix_tst_exec", ["execution_id", "created_at"]),
    ("ix_tst_project", ["project_id", "created_at"]),
    ("ix_task_state_transitions_created_at", ["created_at"]),
)


def _create_transition_table() -> None:
    op.create_table(
        "task_state_transitions",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("task_id", sa.String(40),
                  sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("execution_id", sa.String(40),
                  sa.ForeignKey("task_executions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("project_id", sa.String(40), nullable=True),
        sa.Column("from_state", sa.String(20), nullable=True),
        sa.Column("to_state", sa.String(20), nullable=False),
        sa.Column("reason_code", sa.String(60), nullable=False, server_default=""),
        sa.Column("actor", sa.String(80), nullable=False, server_default="orchestrator"),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=True),
    )


def _create_lease_table() -> None:
    op.create_table(
        "orchestrator_leases",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("instance_id", sa.String(60), nullable=False),
        sa.Column("host", sa.String(120), nullable=False, server_default=""),
        sa.Column("pid", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.Integer(), nullable=False),
        sa.Column("heartbeat_at", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
    )


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    execution_columns = {c["name"] for c in inspector.get_columns("task_executions")}
    missing = [(name, type_) for name, type_ in _NEW_EXECUTION_COLUMNS
               if name not in execution_columns]
    if missing:
        with op.batch_alter_table("task_executions", schema=None) as batch_op:
            for name, type_ in missing:
                batch_op.add_column(sa.Column(name, type_, nullable=True))

    bind = op.get_bind()
    for legacy, state in _BACKFILL:
        bind.execute(
            sa.text(
                "UPDATE task_executions SET state = :state, "
                "state_changed_at = COALESCE(finished_at, updated_at, created_at, locked_at), "
                "ownership_epoch = COALESCE(ownership_epoch, 0) "
                "WHERE state IS NULL AND status = :legacy"
            ),
            {"state": state, "legacy": legacy},
        )
    # Any remaining row (an unknown legacy status) stays NULL on purpose: it is
    # readable history, and the lifecycle code treats NULL as "legacy, terminal".
    bind.execute(
        sa.text(
            "UPDATE task_executions SET ownership_epoch = 0 "
            "WHERE ownership_epoch IS NULL"
        )
    )

    inspector = sa.inspect(op.get_bind())
    execution_indexes = {i["name"] for i in inspector.get_indexes("task_executions")}
    if "ix_task_executions_state" not in execution_indexes:
        op.create_index("ix_task_executions_state", "task_executions", ["state"])
    # One live row per task, enforced by the database itself.
    if "uq_active_exec" not in execution_indexes:
        op.create_index(
            "uq_active_exec",
            "task_executions",
            ["task_id"],
            unique=True,
            sqlite_where=sa.text(
                "state IN ('dispatching', 'running', 'waiting')"
            ),
        )

    tables = set(inspector.get_table_names())
    if "task_state_transitions" not in tables:
        _create_transition_table()
    transition_indexes = (
        {i["name"] for i in inspector.get_indexes("task_state_transitions")}
        if "task_state_transitions" in tables
        else set()
    )
    for index_name, columns in _TRANSITION_INDEXES:
        if index_name not in transition_indexes:
            op.create_index(index_name, "task_state_transitions", columns)

    if "orchestrator_leases" not in tables:
        _create_lease_table()


def downgrade() -> None:
    op.drop_table("orchestrator_leases")
    op.drop_index("ix_task_state_transitions_created_at", table_name="task_state_transitions")
    op.drop_index("ix_tst_project", table_name="task_state_transitions")
    op.drop_index("ix_tst_exec", table_name="task_state_transitions")
    op.drop_index("ix_tst_task", table_name="task_state_transitions")
    op.drop_table("task_state_transitions")

    op.drop_index("uq_active_exec", table_name="task_executions")
    op.drop_index("ix_task_executions_state", table_name="task_executions")

    with op.batch_alter_table("task_executions", schema=None) as batch_op:
        batch_op.drop_column("cancel_reason")
        batch_op.drop_column("cancel_requested_at")
        batch_op.drop_column("ownership_epoch")
        batch_op.drop_column("instance_id")
        batch_op.drop_column("state_changed_at")
        batch_op.drop_column("state")
