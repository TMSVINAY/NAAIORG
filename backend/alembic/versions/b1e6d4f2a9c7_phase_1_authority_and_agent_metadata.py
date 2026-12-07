"""phase 1 authority and agent metadata

Revision ID: b1e6d4f2a9c7
Revises: 9cb250367ffb
Create Date: 2026-12-03 15:10:00.000000

Additive only: no existing agent, department, task or audit data is rewritten.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b1e6d4f2a9c7"
down_revision: Union[str, None] = "9cb250367ffb"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


AGENT_COLUMNS = (
    ("authority_level", sa.String(length=40)),
    ("decision_rights", sa.JSON()),
    ("escalation_path", sa.JSON()),
    ("kpis", sa.JSON()),
    ("knowledge_scopes", sa.JSON()),
    ("integration_scopes", sa.JSON()),
    ("cost_center", sa.String(length=80)),
    ("max_parallel_tasks", sa.Integer()),
    ("review_required_for", sa.JSON()),
    ("executive_role", sa.String(length=80)),
)


def upgrade() -> None:
    with op.batch_alter_table("agents", schema=None) as batch_op:
        for name, column_type in AGENT_COLUMNS:
            batch_op.add_column(sa.Column(name, column_type, nullable=True))

    op.create_table(
        "authority_rules",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("scope", sa.String(length=40), nullable=False),
        sa.Column("subject", sa.String(length=80), nullable=False),
        sa.Column("decision_level", sa.String(length=30), nullable=False,
                  server_default="human_ceo"),
        sa.Column("allowed_roles", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("requires_reason", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("max_amount", sa.Integer(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("protected", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope", "subject", name="uq_authority_scope_subject"),
    )
    with op.batch_alter_table("authority_rules", schema=None) as batch_op:
        batch_op.create_index("ix_authority_scope_subject", ["scope", "subject"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("authority_rules", schema=None) as batch_op:
        batch_op.drop_index("ix_authority_scope_subject")
    op.drop_table("authority_rules")

    with op.batch_alter_table("agents", schema=None) as batch_op:
        for name, _ in reversed(AGENT_COLUMNS):
            batch_op.drop_column(name)
