"""phase 6: post-deployment review and feedback ticketing

Revision ID: c6e8f0a2b4d7
Revises: a1b2c3d4e5f6, e3b7c1a9d2f4
Create Date: 2026-12-07 00:00:00.000000

Additive only: organisation scope, post-deployment reviews, tickets, ticket
history and ticket deployment records. The original project completion record
is never modified by ticket activity.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c6e8f0a2b4d7"
down_revision: Union[str, Sequence[str], None] = ("a1b2c3d4e5f6", "e3b7c1a9d2f4")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "organisations",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False, unique=True),
        sa.Column("slug", sa.String(200), nullable=False, unique=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.Integer(), nullable=True),
    )

    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.add_column(sa.Column("organisation_id", sa.String(40), nullable=True))
        batch_op.create_index("ix_projects_organisation_id", ["organisation_id"])

    op.create_table(
        "post_deployment_reviews",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("organisation_id", sa.String(40), sa.ForeignKey("organisations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("deployment_status", sa.String(30), nullable=False, server_default="unknown"),
        sa.Column("deployment_url", sa.Text(), nullable=True),
        sa.Column("production_version", sa.String(120), nullable=True),
        sa.Column("last_deployment_at", sa.Integer(), nullable=True),
        sa.Column("completion_date", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.String(120), nullable=True),
        sa.Column("reviewed_at", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.Integer(), nullable=True),
        sa.UniqueConstraint("project_id", name="uq_review_project"),
    )
    op.create_index("ix_post_deployment_reviews_organisation_id", "post_deployment_reviews", ["organisation_id"])
    op.create_index("ix_post_deployment_reviews_project_id", "post_deployment_reviews", ["project_id"])

    op.create_table(
        "tickets",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("ticket_key", sa.String(40), nullable=False, unique=True),
        sa.Column("ticket_number", sa.Integer(), nullable=False, unique=True),
        sa.Column("organisation_id", sa.String(40), sa.ForeignKey("organisations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category", sa.String(40), nullable=False, server_default="bug"),
        sa.Column("priority", sa.String(20), nullable=False, server_default="medium"),
        sa.Column("environment", sa.String(20), nullable=False, server_default="production"),
        sa.Column("steps_to_reproduce", sa.Text(), nullable=True),
        sa.Column("expected_behaviour", sa.Text(), nullable=True),
        sa.Column("actual_behaviour", sa.Text(), nullable=True),
        sa.Column("attachments", sa.JSON(), nullable=True),
        sa.Column("reported_by", sa.String(160), nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="open"),
        sa.Column("is_major", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("assigned_agent_id", sa.String(40), sa.ForeignKey("agents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("development_task_id", sa.String(40), nullable=True),
        sa.Column("branch_name", sa.String(200), nullable=True),
        sa.Column("base_branch", sa.String(200), nullable=True),
        sa.Column("base_commit", sa.String(80), nullable=True),
        sa.Column("verification", sa.JSON(), nullable=True),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("verified_at", sa.Integer(), nullable=True),
        sa.Column("resolution", sa.Text(), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.Integer(), nullable=True),
        sa.Column("closed_at", sa.Integer(), nullable=True),
        sa.Column("reopened_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("root_cause_category", sa.String(40), nullable=True),
        sa.Column("root_cause", sa.Text(), nullable=True),
        sa.Column("learning_applied", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("deployment_version", sa.String(120), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.Integer(), nullable=True),
    )
    op.create_index("ix_tickets_organisation_id", "tickets", ["organisation_id"])
    op.create_index("ix_tickets_project_id", "tickets", ["project_id"])
    op.create_index("ix_ticket_project_status", "tickets", ["project_id", "status"])
    op.create_index("ix_ticket_status", "tickets", ["status"])

    op.create_table(
        "ticket_events",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("ticket_id", sa.String(40), sa.ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("from_status", sa.String(30), nullable=True),
        sa.Column("to_status", sa.String(30), nullable=True),
        sa.Column("actor", sa.String(160), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=True),
    )
    op.create_index("ix_ticket_event_ticket", "ticket_events", ["ticket_id", "created_at"])

    op.create_table(
        "ticket_deployments",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("ticket_id", sa.String(40), sa.ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.String(120), nullable=True),
        sa.Column("branch_name", sa.String(200), nullable=True),
        sa.Column("commit_sha", sa.String(80), nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="deployed"),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("deployed_at", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=True),
    )
    op.create_index("ix_ticket_deploy_ticket", "ticket_deployments", ["ticket_id", "deployed_at"])
    op.create_index("ix_ticket_deployments_project_id", "ticket_deployments", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_ticket_deployments_project_id", table_name="ticket_deployments")
    op.drop_index("ix_ticket_deploy_ticket", table_name="ticket_deployments")
    op.drop_table("ticket_deployments")

    op.drop_index("ix_ticket_event_ticket", table_name="ticket_events")
    op.drop_table("ticket_events")

    op.drop_index("ix_ticket_status", table_name="tickets")
    op.drop_index("ix_ticket_project_status", table_name="tickets")
    op.drop_index("ix_tickets_project_id", table_name="tickets")
    op.drop_index("ix_tickets_organisation_id", table_name="tickets")
    op.drop_table("tickets")

    op.drop_index("ix_post_deployment_reviews_project_id", table_name="post_deployment_reviews")
    op.drop_index("ix_post_deployment_reviews_organisation_id", table_name="post_deployment_reviews")
    op.drop_table("post_deployment_reviews")

    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.drop_index("ix_projects_organisation_id")
        batch_op.drop_column("organisation_id")

    op.drop_table("organisations")
