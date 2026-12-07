"""phase 2 decision log

Revision ID: c2f5a8b4d6e1
Revises: b1e6d4f2a9c7
Create Date: 2026-12-04 11:30:00.000000

Additive only: creates the permanent project decision log. No existing rows
are rewritten, and no existing agent configuration is changed.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c2f5a8b4d6e1"
down_revision: Union[str, None] = "b1e6d4f2a9c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "decisions",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("project_id", sa.String(length=40), nullable=True),
        sa.Column("seq", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("kind", sa.String(length=40), nullable=False, server_default="technical"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="proposed"),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("requested_by_agent_id", sa.String(length=40), nullable=True),
        sa.Column("source_question_id", sa.String(length=40), nullable=True),
        sa.Column("source_task_id", sa.String(length=40), nullable=True),
        sa.Column("authority_level", sa.String(length=40), nullable=False,
                  server_default="ai_executive"),
        sa.Column("decision_level", sa.String(length=30), nullable=False,
                  server_default="ai_executive"),
        sa.Column("selected_decision", sa.Text(), nullable=False, server_default=""),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column("alternatives", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("risk_assessment", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("instructions", sa.Text(), nullable=False, server_default=""),
        sa.Column("supersedes_id", sa.String(length=40), nullable=True),
        sa.Column("decided_by", sa.String(length=80), nullable=True),
        sa.Column("decided_at", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("decisions", schema=None) as batch_op:
        batch_op.create_index("ix_decision_project_seq", ["project_id", "seq"], unique=False)
        batch_op.create_index("ix_decision_status", ["status"], unique=False)
        batch_op.create_index("ix_decisions_project_id", ["project_id"], unique=False)


def downgrade() -> None:
    op.drop_table("decisions")
