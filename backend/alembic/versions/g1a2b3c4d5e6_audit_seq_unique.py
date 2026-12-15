"""make audit sequence unique

Revision ID: g1a2b3c4d5e6
Revises: e7c3d1a9b5f2
Create Date: 2026-12-15 00:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op


revision: str = "g1a2b3c4d5e6"
down_revision: Union[str, Sequence[str], None] = "e7c3d1a9b5f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "uq_audit_seq",
        "audit_log",
        ["seq"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_audit_seq", table_name="audit_log")
