"""phase 4 decision intelligence fields

Revision ID: i3c4d5e6f7g8
Revises: h2b3c4d5e6f7
Create Date: 2026-12-16 00:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "i3c4d5e6f7g8"
down_revision: Union[str, Sequence[str], None] = "h2b3c4d5e6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("decisions", sa.Column("phase", sa.String(40), nullable=True))
    op.add_column("decisions", sa.Column("confidence", sa.String(20), nullable=True))
    op.add_column("decisions", sa.Column("impact", sa.String(20), nullable=True))
    op.add_column("decisions", sa.Column("result", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("decisions", "result")
    op.drop_column("decisions", "impact")
    op.drop_column("decisions", "confidence")
    op.drop_column("decisions", "phase")
