"""Remote support sessions can belong to a ticket.

Revision ID: d1f3b5c7e9a2
Revises: c0e2a4b6d8f1
"""
import sqlalchemy as sa
from alembic import op

revision = "d1f3b5c7e9a2"
down_revision = "c0e2a4b6d8f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("remote_sessions", sa.Column("ticket_id", sa.Integer(), nullable=True))
    op.add_column("remote_sessions", sa.Column("opened_by", sa.String(255), nullable=False, server_default=""))
    op.add_column("remote_sessions", sa.Column("approval", sa.String(120), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("remote_sessions", "approval")
    op.drop_column("remote_sessions", "opened_by")
    op.drop_column("remote_sessions", "ticket_id")
