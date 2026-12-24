"""Ending a person's access: session number, turned-off and removed dates.

Revision ID: a3c5e7f9b1d4
Revises: e0a2c4d6f8b3
"""
import sqlalchemy as sa
from alembic import op

revision = "a3c5e7f9b1d4"
down_revision = "e0a2c4d6f8b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("session_epoch", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("users", sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "removed_at")
    op.drop_column("users", "disabled_at")
    op.drop_column("users", "session_epoch")
