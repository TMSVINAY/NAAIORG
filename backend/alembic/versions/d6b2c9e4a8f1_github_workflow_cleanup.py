"""GitHub workflow: remove obsolete upload columns from projects

Revision ID: d6b2c9e4a8f1
Revises: c5a1e8b3d7f2
Create Date: 2026-12-12 00:00:00.000000

GitHub is now the single source of truth for project documentation.
Projects no longer store uploaded requirement document paths, hashes,
or processing status — all documentation lives in the configured GitHub
repository at a pinned commit.

Historical documents table (project_documents) is kept intact; only
the Project intake-upload columns are removed.

The upgrade drops only the columns that are still present, so a database
that never had them is adopted instead of failing.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d6b2c9e4a8f1"
down_revision: Union[str, Sequence[str], None] = "c5a1e8b3d7f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_OBSOLETE_COLUMNS = (
    "requirement_doc_path",
    "requirement_doc_name",
    "requirement_doc_hash",
    "requirement_processing_status",
    "requirement_summary",
)


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    project_columns = {c["name"] for c in inspector.get_columns("projects")}
    obsolete = [name for name in _OBSOLETE_COLUMNS if name in project_columns]
    if obsolete:
        with op.batch_alter_table("projects", schema=None) as batch_op:
            for name in obsolete:
                batch_op.drop_column(name)


def downgrade() -> None:
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.add_column(sa.Column("requirement_doc_path", sa.String(500), nullable=True))
        batch_op.add_column(sa.Column("requirement_doc_name", sa.String(255), nullable=True))
        batch_op.add_column(sa.Column("requirement_doc_hash", sa.String(64), nullable=True))
        batch_op.add_column(sa.Column("requirement_processing_status", sa.String(30), nullable=True))
        batch_op.add_column(sa.Column("requirement_summary", sa.Text(), nullable=True))
