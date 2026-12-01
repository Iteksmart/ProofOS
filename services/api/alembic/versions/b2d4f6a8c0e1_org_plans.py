"""Workspace plans.

Existing workspaces keep every feature (assured); new ones follow PROOFOS_DEFAULT_PLAN.

Revision ID: b2d4f6a8c0e1
Revises: a1c3e5f7b9d2
"""
import sqlalchemy as sa
from alembic import op

revision = "b2d4f6a8c0e1"
down_revision = "a1c3e5f7b9d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("orgs") as batch:
        batch.add_column(sa.Column("plan", sa.String(20), nullable=False, server_default="assured"))


def downgrade() -> None:
    with op.batch_alter_table("orgs") as batch:
        batch.drop_column("plan")
