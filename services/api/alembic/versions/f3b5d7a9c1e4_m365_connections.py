"""Microsoft 365 backup connections.

Revision ID: f3b5d7a9c1e4
Revises: e9a1b3c5d7f2
"""
import sqlalchemy as sa
from alembic import op

revision = "f3b5d7a9c1e4"
down_revision = "e9a1b3c5d7f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "m365_connections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_m365_connections_org"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("tenant_id", sa.String(120), nullable=False),
        sa.Column("client_id", sa.String(80), nullable=False),
        sa.Column("secret_enc", sa.Text(), nullable=False),
        sa.Column("policy_id", sa.Integer(), sa.ForeignKey("backup_policies.id", name="fk_m365_connections_policy", ondelete="SET NULL"), nullable=True),
        sa.Column("users_found", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_check", sa.String(300), nullable=False, server_default=""),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_m365_connections_org_id", "m365_connections", ["org_id"])
    op.create_index("ix_m365_connections_policy_id", "m365_connections", ["policy_id"])


def downgrade() -> None:
    op.drop_index("ix_m365_connections_policy_id", table_name="m365_connections")
    op.drop_index("ix_m365_connections_org_id", table_name="m365_connections")
    op.drop_table("m365_connections")
