"""completion evidence model

Revision ID: h2b3c4d5e6f7
Revises: g1a2b3c4d5e6
Create Date: 2026-12-16 00:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "h2b3c4d5e6f7"
down_revision: Union[str, Sequence[str], None] = "g1a2b3c4d5e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "completion_evidence",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("phase_number", sa.Integer(), nullable=True),
        sa.Column("phase_key", sa.String(60), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("valid", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("validation_errors", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.String(120), nullable=False, server_default="system"),
        sa.Column("created_at", sa.Integer(), nullable=True),
    )
    op.create_index("ix_completion_evidence_project_id", "completion_evidence", ["project_id"])
    op.create_index("ix_completion_evidence_project", "completion_evidence", ["project_id", "phase_number"])


def downgrade() -> None:
    op.drop_index("ix_completion_evidence_project", table_name="completion_evidence")
    op.drop_index("ix_completion_evidence_project_id", table_name="completion_evidence")
    op.drop_table("completion_evidence")
