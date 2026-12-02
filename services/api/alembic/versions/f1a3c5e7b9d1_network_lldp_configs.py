"""Network: LLDP neighbours, SSH config backups.

Revision ID: f1a3c5e7b9d1
Revises: e7f9a1b3c5d7
"""
import sqlalchemy as sa
from alembic import op

revision = "f1a3c5e7b9d1"
down_revision = "e7f9a1b3c5d7"
branch_labels = None
depends_on = None

COLS = [("neighbors", sa.Text(), "[]"), ("ssh_username", sa.String(80), ""), ("ssh_port", sa.Integer(), "22"),
        ("ssh_host_key", sa.Text(), ""), ("config_platform", sa.String(20), "")]


def upgrade() -> None:
    for name, typ, default in COLS:
        op.add_column("network_devices", sa.Column(name, typ, nullable=False, server_default=default))
    op.create_table(
        "network_ssh_keys",
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_network_ssh_keys_org"), primary_key=True),
        sa.Column("public_key", sa.Text(), nullable=False),
        sa.Column("private_key_enc", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "network_configs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_network_configs_org"), nullable=False),
        sa.Column("network_device_id", sa.Integer(), sa.ForeignKey("network_devices.id", name="fk_network_configs_nd", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("config", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("lines_added", sa.Integer(), nullable=False),
        sa.Column("lines_removed", sa.Integer(), nullable=False),
        sa.Column("error", sa.String(400), nullable=False),
        sa.Column("requested_by", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    for col in ("org_id", "network_device_id", "status", "created_at"):
        op.create_index(f"ix_network_configs_{col}", "network_configs", [col])


def downgrade() -> None:
    for col in ("org_id", "network_device_id", "status", "created_at"):
        op.drop_index(f"ix_network_configs_{col}", "network_configs")
    op.drop_table("network_configs")
    op.drop_table("network_ssh_keys")
    for name, _, _ in reversed(COLS):
        op.drop_column("network_devices", name)
