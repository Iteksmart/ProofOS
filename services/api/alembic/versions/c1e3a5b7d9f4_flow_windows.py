"""flow windows: NetFlow/IPFIX totals per network device"""
import sqlalchemy as sa
from alembic import op

revision = "c1e3a5b7d9f4"
down_revision = "b9d1f3a5c7e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "flow_windows" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "flow_windows",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, sa.ForeignKey("orgs.id", name="fk_flow_windows_org"), nullable=False),
        sa.Column("network_device_id", sa.Integer, sa.ForeignKey("network_devices.id", name="fk_flow_windows_nd", ondelete="CASCADE"), nullable=False),
        sa.Column("bytes", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("flows", sa.Integer, nullable=False, server_default="0"),
        sa.Column("top", sa.Text, nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    for col in ("org_id", "network_device_id", "created_at"):
        op.create_index(f"ix_flow_windows_{col}", "flow_windows", [col])


def downgrade() -> None:
    op.drop_table("flow_windows")
