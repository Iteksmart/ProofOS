"""Staged rollouts.

Revision ID: a1c3e5f7b9d2
Revises: f9b1d3e5a7c9
"""
import sqlalchemy as sa
from alembic import op

revision = "a1c3e5f7b9d2"
down_revision = "f9b1d3e5a7c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rollouts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_rollouts_org"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("app_key", sa.String(40), nullable=False, server_default=""),
        sa.Column("action", sa.String(12), nullable=False, server_default="update"),
        sa.Column("patch_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("reboot", sa.String(20), nullable=False, server_default="if_required"),
        sa.Column("rings", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("ring_percents", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("runs", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("current_ring", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failure_threshold", sa.Float(), nullable=False, server_default="5"),
        sa.Column("soak_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("status", sa.String(12), nullable=False, server_default="draft"),
        sa.Column("note", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("ring_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_rollouts_org_id", "rollouts", ["org_id"])
    op.create_index("ix_rollouts_status", "rollouts", ["status"])


def downgrade() -> None:
    op.drop_index("ix_rollouts_status", table_name="rollouts")
    op.drop_index("ix_rollouts_org_id", table_name="rollouts")
    op.drop_table("rollouts")
