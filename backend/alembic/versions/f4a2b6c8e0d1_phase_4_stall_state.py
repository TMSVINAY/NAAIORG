"""phase 4: persisted stall-recovery state

Revision ID: f4a2b6c8e0d1
Revises: e3b7c1a9d2f4
Create Date: 2026-12-06 00:00:00.000000

Additive only: a nullable timestamp recording when the orchestrator first
observed the current project stall, so stall detection survives a restart.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f4a2b6c8e0d1"
down_revision: Union[str, None] = "e3b7c1a9d2f4"
branch_labels: Union[Sequence[str], None] = None
depends_on: Union[Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.add_column(sa.Column("stall_first_seen_at", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.drop_column("stall_first_seen_at")