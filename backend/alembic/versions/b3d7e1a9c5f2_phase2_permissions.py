"""phase 2: runtime permission enforcement and file claims

Revision ID: b3d7e1a9c5f2
Revises: f7b9c2d4e6a8
Create Date: 2026-12-12 00:00:00.000000

Additive only. No existing row is changed or removed.

The upgrade is guarded: a database that an earlier ``create_all()`` start-up
already gave these objects is adopted instead of failing on a duplicate
column or table. A fresh database gets exactly the same objects.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b3d7e1a9c5f2"
down_revision: Union[str, Sequence[str], None] = "f7b9c2d4e6a8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_CLAIM_INDEXES = (
    ("ix_file_claim_project_path", ["project_id", "path", "released_at"]),
    ("ix_file_claim_task", ["task_id"]),
    ("ix_file_claim_session", ["session_id"]),
)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    task_columns = {c["name"] for c in inspector.get_columns("tasks")}
    if "write_grants" not in task_columns:
        with op.batch_alter_table("tasks", schema=None) as batch_op:
            batch_op.add_column(sa.Column("write_grants", sa.JSON(), nullable=True))

    exec_columns = {c["name"] for c in inspector.get_columns("task_executions")}
    if "modified_files" not in exec_columns:
        with op.batch_alter_table("task_executions", schema=None) as batch_op:
            batch_op.add_column(sa.Column("modified_files", sa.JSON(), nullable=True))

    if "file_claims" not in inspector.get_table_names():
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
    existing_indexes = {i["name"] for i in inspector.get_indexes("file_claims")}
    for index_name, columns in _CLAIM_INDEXES:
        if index_name not in existing_indexes:
            op.create_index(index_name, "file_claims", columns)


def downgrade() -> None:
    op.drop_index("ix_file_claim_session", table_name="file_claims")
    op.drop_index("ix_file_claim_task", table_name="file_claims")
    op.drop_index("ix_file_claim_project_path", table_name="file_claims")
    op.drop_table("file_claims")

    with op.batch_alter_table("task_executions", schema=None) as batch_op:
        batch_op.drop_column("modified_files")

    with op.batch_alter_table("tasks", schema=None) as batch_op:
        batch_op.drop_column("write_grants")
