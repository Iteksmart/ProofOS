"""Rollback for staged rollouts (pre-update versions) and round-the-clock security review history.

Revision ID: e7b9d1f3a5c7
Revises: d4f6b8c0e2a3
"""
import sqlalchemy as sa
from alembic import op

revision = "e7b9d1f3a5c7"
down_revision = "d4f6b8c0e2a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("rollouts") as batch:
        batch.add_column(sa.Column("before", sa.Text(), nullable=False, server_default="{}"))
        batch.add_column(sa.Column("rollback_of", sa.Integer(), nullable=True))
    op.create_table(
        "security_reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_security_reviews_org"), nullable=False),
        sa.Column("trigger", sa.String(20), nullable=False, server_default="scheduled"),
        sa.Column("engine", sa.String(80), nullable=False, server_default=""),
        sa.Column("model", sa.String(120), nullable=False, server_default=""),
        sa.Column("risk_level", sa.String(10), nullable=False, server_default="low"),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("findings", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("signals", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("new_signals", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("facts_sha256", sa.String(64), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_security_reviews_org_id", "security_reviews", ["org_id"])
    op.create_index("ix_security_reviews_created_at", "security_reviews", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_security_reviews_created_at", "security_reviews")
    op.drop_index("ix_security_reviews_org_id", "security_reviews")
    op.drop_table("security_reviews")
    with op.batch_alter_table("rollouts") as batch:
        batch.drop_column("rollback_of")
        batch.drop_column("before")
