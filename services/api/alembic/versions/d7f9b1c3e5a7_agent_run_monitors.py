"""Monitors can run from an agent.

Revision ID: d7f9b1c3e5a7
Revises: c6e8a0b2d4f6
"""
import sqlalchemy as sa
from alembic import op

revision = "d7f9b1c3e5a7"
down_revision = "c6e8a0b2d4f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("monitor_definitions") as batch:
        batch.add_column(sa.Column("run_from", sa.String(10), nullable=False, server_default="server"))


def downgrade() -> None:
    with op.batch_alter_table("monitor_definitions") as batch:
        batch.drop_column("run_from")
