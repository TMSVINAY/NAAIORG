"""phase 5: requirement registry and coverage matrix

Revision ID: a1b2c3d4e5f6
Revises: f4a2b6c8e0d1
Create Date: 2026-12-06 00:00:00.000000

Additive only: requirements and requirement_coverage tables for requirement
traceability from intake through delivery.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, None] = "f4a2b6c8e0d1"
branch_labels: Union[Sequence[str], None] = None
depends_on: Union[Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "requirements",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("req_key", sa.String(40), nullable=False),
        sa.Column("title", sa.String(300), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category", sa.String(40), nullable=False, server_default="functional"),
        sa.Column("priority", sa.String(20), nullable=False, server_default="medium"),
        sa.Column("acceptance_criteria", sa.JSON(), nullable=True),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("phase_id", sa.String(40), sa.ForeignKey("project_phases.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.Integer(), nullable=True),
        sa.UniqueConstraint("project_id", "req_key", name="uq_requirement_key"),
    )
    op.create_index("ix_requirement_project", "requirements", ["project_id"])
    op.create_index("ix_requirement_status", "requirements", ["status"])

    op.create_table(
        "requirement_coverage",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("requirement_id", sa.String(40), sa.ForeignKey("requirements.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("task_id", sa.String(40), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("deliverable_id", sa.String(40), sa.ForeignKey("task_deliverables.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.Integer(), nullable=True),
    )
    op.create_index("ix_reqcov_project", "requirement_coverage", ["project_id"])
    op.create_index("ix_reqcov_requirement", "requirement_coverage", ["requirement_id"])


def downgrade() -> None:
    op.drop_index("ix_reqcov_requirement", table_name="requirement_coverage")
    op.drop_index("ix_reqcov_project", table_name="requirement_coverage")
    op.drop_table("requirement_coverage")
    op.drop_index("ix_requirement_status", table_name="requirements")
    op.drop_index("ix_requirement_project", table_name="requirements")
    op.drop_table("requirements")