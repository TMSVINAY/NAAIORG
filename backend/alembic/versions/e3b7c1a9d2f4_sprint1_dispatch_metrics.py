"""sprint 1 dispatch scheduling and execution metrics

Revision ID: e3b7c1a9d2f4
Revises: d8a3f1b7c9e4
Create Date: 2026-12-05 12:00:00.000000

Additive only: retry scheduling, per-task model override, and per-execution
latency/queue-wait/token facts used to measure dispatcher efficiency.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e3b7c1a9d2f4"
down_revision: Union[str, None] = "d8a3f1b7c9e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("tasks", schema=None) as batch_op:
        batch_op.add_column(sa.Column("next_attempt_at", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("model_override", sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column("ready_at", sa.Integer(), nullable=True))

    with op.batch_alter_table("task_executions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("model_used", sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column("queue_wait_ms", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("latency_ms", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("tokens_in", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("tokens_out", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("cost_usd", sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("task_executions", schema=None) as batch_op:
        batch_op.drop_column("cost_usd")
        batch_op.drop_column("tokens_out")
        batch_op.drop_column("tokens_in")
        batch_op.drop_column("latency_ms")
        batch_op.drop_column("queue_wait_ms")
        batch_op.drop_column("model_used")

    with op.batch_alter_table("tasks", schema=None) as batch_op:
        batch_op.drop_column("ready_at")
        batch_op.drop_column("model_override")
        batch_op.drop_column("next_attempt_at")
