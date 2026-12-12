"""schema alignment: tables and columns that create_all() used to add on its own

Revision ID: f7b9c2d4e6a8
Revises: c6e8f0a2b4d7
Create Date: 2026-12-12 00:00:00.000000

The application used to create missing tables and columns at start-up. This
revision makes the migration chain complete, so Alembic is the only schema
definition and the ORM models match it exactly. Additive only.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f7b9c2d4e6a8"
down_revision: Union[str, Sequence[str], None] = "c6e8f0a2b4d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Project phases extracted from the requirement document at intake.
    op.create_table(
        "project_phases",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("phase_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("phase_key", sa.String(60), nullable=False, server_default=""),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("requirements", sa.JSON(), nullable=True),
        sa.Column("acceptance_criteria", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="planned"),
        sa.Column("progress_pct", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.Integer(), nullable=True),
        sa.Column("completed_at", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.Integer(), nullable=True),
        sa.UniqueConstraint("project_id", "phase_number", name="uq_project_phase_number"),
    )
    op.create_index("ix_project_phase_project", "project_phases", ["project_id"])
    op.create_index("ix_project_phases_project_id", "project_phases", ["project_id"])

    # GitHub repository activity recorded per project.
    op.create_table(
        "github_activity",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(60), nullable=False),
        sa.Column("branch_name", sa.String(200), nullable=True),
        sa.Column("commit_sha", sa.String(80), nullable=True),
        sa.Column("pull_request_number", sa.Integer(), nullable=True),
        sa.Column("pull_request_url", sa.Text(), nullable=True),
        sa.Column("event_status", sa.String(40), nullable=False, server_default="recorded"),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=True),
    )
    op.create_index("ix_github_activity_project", "github_activity", ["project_id", "created_at"])
    op.create_index("ix_github_activity_project_id", "github_activity", ["project_id"])

    # Git provider credentials, encrypted at rest.
    op.create_table(
        "git_credentials",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("provider", sa.String(40), nullable=False, server_default="github"),
        sa.Column("auth_method", sa.String(20), nullable=False, server_default="https_token"),
        sa.Column("username", sa.String(160), nullable=True),
        sa.Column("repository_url", sa.Text(), nullable=True),
        sa.Column("token_ciphertext", sa.Text(), nullable=True),
        sa.Column("ssh_key_ciphertext", sa.Text(), nullable=True),
        sa.Column("git_name", sa.String(160), nullable=True),
        sa.Column("git_email", sa.String(200), nullable=True),
        sa.Column("project_ids", sa.JSON(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("connection_status", sa.String(40), nullable=True),
        sa.Column("last_tested_at", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.String(120), nullable=False, server_default="system"),
        sa.Column("revoked_at", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.Integer(), nullable=True),
    )
    op.create_index("ix_gitcred_default", "git_credentials", ["is_default"])
    op.create_index("ix_gitcred_provider", "git_credentials", ["provider"])

    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.add_column(sa.Column("github_repo_url", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("github_repo_owner", sa.String(120), nullable=True))
        batch_op.add_column(sa.Column("github_repo_name", sa.String(200), nullable=True))
        batch_op.add_column(sa.Column("github_default_branch", sa.String(120), nullable=True))
        batch_op.add_column(sa.Column("github_working_branch", sa.String(120), nullable=True))
        batch_op.add_column(sa.Column("github_connection_status", sa.String(40), nullable=True))
        batch_op.add_column(sa.Column("github_last_sync_at", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("requirement_processing_status", sa.String(40), nullable=True))
        batch_op.add_column(sa.Column("requirement_summary", sa.Text(), nullable=True))

    with op.batch_alter_table("project_documents", schema=None) as batch_op:
        batch_op.add_column(sa.Column("original_filename", sa.String(300), nullable=True))
        batch_op.add_column(sa.Column("file_type", sa.String(40), nullable=True))
        batch_op.add_column(sa.Column("extracted_text_path", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("processing_status", sa.String(40), nullable=True))

    with op.batch_alter_table("task_executions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("repository_id", sa.String(40), nullable=True))
        batch_op.add_column(sa.Column("branch_name", sa.String(120), nullable=True))
        batch_op.add_column(sa.Column("workspace_path", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("task_executions", schema=None) as batch_op:
        batch_op.drop_column("workspace_path")
        batch_op.drop_column("branch_name")
        batch_op.drop_column("repository_id")

    with op.batch_alter_table("project_documents", schema=None) as batch_op:
        batch_op.drop_column("processing_status")
        batch_op.drop_column("extracted_text_path")
        batch_op.drop_column("file_type")
        batch_op.drop_column("original_filename")

    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.drop_column("requirement_summary")
        batch_op.drop_column("requirement_processing_status")
        batch_op.drop_column("github_last_sync_at")
        batch_op.drop_column("github_connection_status")
        batch_op.drop_column("github_working_branch")
        batch_op.drop_column("github_default_branch")
        batch_op.drop_column("github_repo_name")
        batch_op.drop_column("github_repo_owner")
        batch_op.drop_column("github_repo_url")

    op.drop_index("ix_gitcred_provider", table_name="git_credentials")
    op.drop_index("ix_gitcred_default", table_name="git_credentials")
    op.drop_table("git_credentials")

    op.drop_index("ix_github_activity_project_id", table_name="github_activity")
    op.drop_index("ix_github_activity_project", table_name="github_activity")
    op.drop_table("github_activity")

    op.drop_index("ix_project_phases_project_id", table_name="project_phases")
    op.drop_index("ix_project_phase_project", table_name="project_phases")
    op.drop_table("project_phases")
