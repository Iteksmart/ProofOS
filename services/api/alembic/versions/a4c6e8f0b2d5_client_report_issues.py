"""Issued monthly client reports.

Revision ID: a4c6e8f0b2d5
Revises: f3b5d7e9a1c4
"""
import sqlalchemy as sa
from alembic import op

revision = "a4c6e8f0b2d5"
down_revision = "f3b5d7e9a1c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "client_report_issues",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("month", sa.String(7), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("proof_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(255), nullable=False, server_default=""),
        sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_client_report_issues_org_id", "client_report_issues", ["org_id"])
    op.create_index("ix_client_report_issues_customer_id", "client_report_issues", ["customer_id"])
    op.create_index("ix_client_report_issues_token_hash", "client_report_issues", ["token_hash"], unique=True)


def downgrade() -> None:
    op.drop_table("client_report_issues")
