"""Phase 3 M1: durable checkpoint persistence

Revision ID: e7c3d1a9b5f2
Revises: d6b2c9e4a8f1
Create Date: 2026-12-14 00:00:00.000000

Additive only. Adds the ``task_checkpoints`` table and the two checkpoint
link columns on ``task_executions``. No row is deleted or rewritten.

The upgrade is guarded: a database that an earlier ``create_all()`` start-up
already gave these objects is adopted instead of failing. A fresh database
gets exactly the same schema.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e7c3d1a9b5f2"
down_revision: Union[str, Sequence[str], None] = "d6b2c9e4a8f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_NEW_EXECUTION_COLUMNS = (
    ("checkpoint_id", sa.String(40)),
    ("checkpoint_state", sa.String(20)),
)


def _create_checkpoint_table() -> None:
    op.create_table(
        "task_checkpoints",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("task_id", sa.String(40),
                  sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("execution_id", sa.String(40),
                  sa.ForeignKey("task_executions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("project_id", sa.String(40), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("manifest_path", sa.Text(), nullable=False),
        sa.Column("file_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("workspace_path", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("invalidated_at", sa.Integer(), nullable=True),
        sa.Column("invalid_reason", sa.String(200), nullable=True),
        sa.UniqueConstraint("execution_id", "seq", name="uq_checkpoint_exec_seq"),
    )


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    if "task_executions" in set(inspector.get_table_names()):
        columns = {c["name"] for c in inspector.get_columns("task_executions")}
        missing = [(name, type_) for name, type_ in _NEW_EXECUTION_COLUMNS
                   if name not in columns]
        if missing:
            with op.batch_alter_table("task_executions", schema=None) as batch_op:
                for name, type_ in missing:
                    batch_op.add_column(sa.Column(name, type_, nullable=True))

    tables = set(inspector.get_table_names())
    if "task_checkpoints" not in tables:
        _create_checkpoint_table()
        inspector = sa.inspect(op.get_bind())
        tables = set(inspector.get_table_names())

    if "task_checkpoints" in tables:
        indexes = {i["name"] for i in inspector.get_indexes("task_checkpoints")}
        if "ix_checkpoint_task" not in indexes:
            op.create_index("ix_checkpoint_task", "task_checkpoints",
                            ["task_id", "created_at"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "task_checkpoints" in tables:
        indexes = {i["name"] for i in inspector.get_indexes("task_checkpoints")}
        if "ix_checkpoint_task" in indexes:
            op.drop_index("ix_checkpoint_task", table_name="task_checkpoints")
        op.drop_table("task_checkpoints")

    if "task_executions" in tables:
        columns = {c["name"] for c in inspector.get_columns("task_executions")}
        present = [name for name, _ in _NEW_EXECUTION_COLUMNS if name in columns]
        if present:
            with op.batch_alter_table("task_executions", schema=None) as batch_op:
                for name in present:
                    batch_op.drop_column(name)
