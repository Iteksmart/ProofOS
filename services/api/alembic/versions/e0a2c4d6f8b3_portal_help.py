"""Vybe help for client staff in the portal: off per client until staff switch it on.

Revision ID: e0a2c4d6f8b3
Revises: c8e0a2d4f6b1
"""
import sqlalchemy as sa
from alembic import op

revision = "e0a2c4d6f8b3"
down_revision = "c8e0a2d4f6b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("customers", sa.Column("portal_help", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "portal_help_chats",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False, index=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("contact_email", sa.String(255), nullable=False, index=True),
        sa.Column("computer", sa.String(255), nullable=False, server_default=""),
        sa.Column("device_id", sa.Integer(), nullable=True),
        sa.Column("messages", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(12), nullable=False, server_default="open"),
        sa.Column("urgent", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("ticket_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("portal_help_chats")
    op.drop_column("customers", "portal_help")
