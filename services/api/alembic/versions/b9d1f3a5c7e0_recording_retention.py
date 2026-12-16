"""How long a workspace keeps terminal recordings. 0 keeps them until someone chooses otherwise.

Revision ID: b9d1f3a5c7e0
Revises: a8c0e2b4d6f9
"""
from alembic import op
import sqlalchemy as sa

revision = "b9d1f3a5c7e0"
down_revision = "a8c0e2b4d6f9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orgs", sa.Column("recording_retention_days", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("orgs", "recording_retention_days")
