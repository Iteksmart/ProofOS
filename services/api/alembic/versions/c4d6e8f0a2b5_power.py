"""Remote power: Redfish (iDRAC/iLO), Wake-on-LAN, PoE.

Revision ID: c4d6e8f0a2b5
Revises: b3c5d7e9f1a4
"""
import sqlalchemy as sa
from alembic import op

revision = "c4d6e8f0a2b5"
down_revision = "b3c5d7e9f1a4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "power_targets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_power_targets_org"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("method", sa.String(10), nullable=False),
        sa.Column("collector_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_power_targets_collector"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_power_targets_device"), nullable=True),
        sa.Column("network_device_id", sa.Integer(), sa.ForeignKey("network_devices.id", name="fk_power_targets_nd", ondelete="CASCADE"), nullable=True),
        sa.Column("host", sa.String(255), nullable=False),
        sa.Column("mac", sa.String(32), nullable=False),
        sa.Column("broadcast", sa.String(64), nullable=False),
        sa.Column("poe_index", sa.String(20), nullable=False),
        sa.Column("secret_enc", sa.Text(), nullable=False),
        sa.Column("keep_on", sa.Boolean(), nullable=False),
        sa.Column("last_state", sa.String(40), nullable=False),
        sa.Column("last_detail", sa.String(300), nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_power_targets_org_id", "power_targets", ["org_id"])
    op.create_index("ix_power_targets_collector_id", "power_targets", ["collector_id"])
    op.create_table(
        "power_actions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_power_actions_org"), nullable=False),
        sa.Column("target_id", sa.Integer(), sa.ForeignKey("power_targets.id", name="fk_power_actions_target", ondelete="CASCADE"), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("requested_by", sa.String(255), nullable=False),
        sa.Column("approval_id", sa.Integer(), nullable=True),
        sa.Column("result", sa.String(400), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    for col in ("org_id", "target_id", "status", "created_at"):
        op.create_index(f"ix_power_actions_{col}", "power_actions", [col])


def downgrade() -> None:
    for col in ("org_id", "target_id", "status", "created_at"):
        op.drop_index(f"ix_power_actions_{col}", "power_actions")
    op.drop_table("power_actions")
    op.drop_index("ix_power_targets_collector_id", "power_targets")
    op.drop_index("ix_power_targets_org_id", "power_targets")
    op.drop_table("power_targets")
