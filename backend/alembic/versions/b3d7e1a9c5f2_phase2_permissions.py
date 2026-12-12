"""phase 2: runtime permission enforcement and file claims

Revision ID: b3d7e1a9c5f2
Revises: f7b9c2d4e6a8
Create Date: 2026-12-12 00:00:00.000000

Additive only. No existing row is changed or removed.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b3d7e1a9c5f2"
down_revision: Union[str, Sequence[str], None] = "f7b9c2d4e6a8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("tasks", schema=None) as batch_op:
        batch_op.add_column(sa.Column("write_grants", sa.JSON(), nullable=True))

    with op.batch_alter_table("task_executions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("modified_files", sa.JSON(), nullable=True))

    op.create_table(
        "file_claims",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("projects.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("task_id", sa.String(40), sa.ForeignKey("tasks.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("agent_id", sa.String(40), nullable=True),
        sa.Column("session_id", sa.String(60), nullable=True),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=True),
        sa.Column("heartbeat_at", sa.Integer(), nullable=True),
        sa.Column("released_at", sa.Integer(), nullable=True),
        sa.Column("release_reason", sa.String(80), nullable=True),
    )
    op.create_index("ix_file_claim_project_path", "file_claims",
                    ["project_id", "path", "released_at"])
    op.create_index("ix_file_claim_task", "file_claims", ["task_id"])
    op.create_index("ix_file_claim_session", "file_claims", ["session_id"])


def downgrade() -> None:
    op.drop_index("ix_file_claim_session", table_name="file_claims")
    op.drop_index("ix_file_claim_task", table_name="file_claims")
    op.drop_index("ix_file_claim_project_path", table_name="file_claims")
    op.drop_table("file_claims")

    with op.batch_alter_table("task_executions", schema=None) as batch_op:
        batch_op.drop_column("modified_files")

    with op.batch_alter_table("tasks", schema=None) as batch_op:
        batch_op.drop_column("write_grants")
