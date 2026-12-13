"""sites under customers, and escalation of unacknowledged alerts"""
import sqlalchemy as sa
from alembic import op

revision = "c4e6a8b0d2f5"
down_revision = "b3d5f7a9c1e4"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "sites" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "sites",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
            sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id"), nullable=False),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("address", sa.String(500), nullable=False, server_default=""),
        )
        op.create_index("ix_sites_org_id", "sites", ["org_id"])
        op.create_index("ix_sites_customer_id", "sites", ["customer_id"])
    if "site_id" not in _columns("devices"):
        op.add_column("devices", sa.Column("site_id", sa.Integer(), nullable=True))
        op.create_index("ix_devices_site_id", "devices", ["site_id"])
    if "escalated_at" not in _columns("alerts"):
        op.add_column("alerts", sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True))
    if "escalate_after_minutes" not in _columns("orgs"):
        op.add_column("orgs", sa.Column("escalate_after_minutes", sa.Integer(), nullable=False, server_default="0"))
        op.add_column("orgs", sa.Column("escalate_email", sa.String(255), nullable=False, server_default=""))
        op.add_column("orgs", sa.Column("escalate_since", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for column in ("escalate_since", "escalate_email", "escalate_after_minutes"):
        op.drop_column("orgs", column)
    op.drop_column("alerts", "escalated_at")
    op.drop_index("ix_devices_site_id", "devices")
    op.drop_column("devices", "site_id")
    op.drop_table("sites")
