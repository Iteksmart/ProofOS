"""Separate approvals for desktop and files; sessions remember their approval and end with it.

Revision ID: e2a4c6d8f0b3
Revises: d1f3b5c7e9a2
"""
import sqlalchemy as sa
from alembic import op

revision = "e2a4c6d8f0b3"
down_revision = "d1f3b5c7e9a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("access_grants", sa.Column("ticket_id", sa.Integer(), nullable=True))
    op.add_column("remote_sessions", sa.Column("grant_id", sa.Integer(), nullable=True))
    op.add_column("remote_sessions", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("remote_sessions", sa.Column("checksums", sa.Text(), nullable=False, server_default="[]"))


def downgrade() -> None:
    op.drop_column("remote_sessions", "checksums")
    op.drop_column("remote_sessions", "expires_at")
    op.drop_column("remote_sessions", "grant_id")
    op.drop_column("access_grants", "ticket_id")
