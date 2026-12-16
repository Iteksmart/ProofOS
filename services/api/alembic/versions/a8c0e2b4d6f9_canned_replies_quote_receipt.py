"""Canned ticket replies, and the signed record behind a client's quote decision.

Revision ID: a8c0e2b4d6f9
Revises: f7b9d1e3a5c8
"""
from alembic import op
import sqlalchemy as sa

revision = "a8c0e2b4d6f9"
down_revision = "f7b9d1e3a5c8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("quotes", sa.Column("proof_id", sa.String(32), nullable=False, server_default=""))
    op.create_table(
        "canned_replies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
    )
    op.create_index("ix_canned_replies_org_id", "canned_replies", ["org_id"])


def downgrade() -> None:
    op.drop_index("ix_canned_replies_org_id", table_name="canned_replies")
    op.drop_table("canned_replies")
    op.drop_column("quotes", "proof_id")
