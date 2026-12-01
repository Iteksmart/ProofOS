"""Agentless network devices (switches, routers, firewalls, printers) polled by a collector agent.

Revision ID: b4c6d8e0f2a3
Revises: a3b5c7d9e1f2
"""
import sqlalchemy as sa
from alembic import op

revision = "b4c6d8e0f2a3"
down_revision = "a3b5c7d9e1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "network_devices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_network_devices_org"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_network_devices_device"), nullable=False),
        sa.Column("collector_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_network_devices_collector"), nullable=False),
        sa.Column("host", sa.String(255), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False, server_default="161"),
        sa.Column("snmp_version", sa.String(4), nullable=False, server_default="none"),
        sa.Column("snmp_secret_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("poll_interval_s", sa.Integer(), nullable=False, server_default="300"),
        sa.Column("vendor", sa.String(80), nullable=False, server_default=""),
        sa.Column("model", sa.String(255), nullable=False, server_default=""),
        sa.Column("sys_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("sys_descr", sa.Text(), nullable=False, server_default=""),
        sa.Column("sys_object_id", sa.String(200), nullable=False, server_default=""),
        sa.Column("location", sa.String(255), nullable=False, server_default=""),
        sa.Column("contact", sa.String(255), nullable=False, server_default=""),
        sa.Column("uptime_s", sa.Integer(), nullable=True),
        sa.Column("interfaces", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("if_up", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("if_down", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reachable", sa.Boolean(), nullable=True),
        sa.Column("snmp_ok", sa.Boolean(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("last_error", sa.String(300), nullable=False, server_default=""),
        sa.Column("last_polled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_poll_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("device_id", name="uq_network_devices_device"),
    )
    op.create_index("ix_network_devices_org_id", "network_devices", ["org_id"])
    op.create_index("ix_network_devices_collector_id", "network_devices", ["collector_id"])


def downgrade() -> None:
    op.drop_index("ix_network_devices_collector_id", "network_devices")
    op.drop_index("ix_network_devices_org_id", "network_devices")
    op.drop_table("network_devices")
