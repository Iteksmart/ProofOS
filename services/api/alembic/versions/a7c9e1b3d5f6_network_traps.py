"""SNMP traps received from network devices.

Revision ID: a7c9e1b3d5f6
Revises: f3b5d7a9c1e4
"""
import sqlalchemy as sa
from alembic import op

revision = "a7c9e1b3d5f6"
down_revision = "f3b5d7a9c1e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "network_traps",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_network_traps_org"), nullable=False),
        sa.Column("network_device_id", sa.Integer(), sa.ForeignKey("network_devices.id", name="fk_network_traps_nd", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("summary", sa.String(300), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ("org_id", "network_device_id", "created_at"):
        op.create_index(f"ix_network_traps_{col}", "network_traps", [col])


def downgrade() -> None:
    for col in ("created_at", "network_device_id", "org_id"):
        op.drop_index(f"ix_network_traps_{col}", table_name="network_traps")
    op.drop_table("network_traps")
