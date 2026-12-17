"""Client documentation linked to computers and services.

Revision ID: d4f6a8c0e2b3
Revises: f9b1d3e5a7c0
"""
import sqlalchemy as sa
from alembic import op

revision = "d4f6a8c0e2b3"
down_revision = "f9b1d3e5a7c0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "client_doc_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False, index=True),
        sa.Column("doc_id", sa.Integer(), sa.ForeignKey("client_docs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id", ondelete="CASCADE"), nullable=True, index=True),
        sa.Column("node_id", sa.Integer(), sa.ForeignKey("service_nodes.id", ondelete="CASCADE"), nullable=True, index=True),
    )


def downgrade() -> None:
    op.drop_table("client_doc_links")
