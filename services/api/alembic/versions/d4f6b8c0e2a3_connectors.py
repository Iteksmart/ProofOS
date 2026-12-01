"""Outbound connectors, external record links and cloud identity on devices.

Revision ID: d4f6b8c0e2a3
Revises: c3e5a7b9d1f2
"""
import sqlalchemy as sa
from alembic import op

revision = "d4f6b8c0e2a3"
down_revision = "c3e5a7b9d1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "connectors",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_connectors_org"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("config", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("secret_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(20), nullable=False, server_default="never"),
        sa.Column("last_message", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_connectors_org_id", "connectors", ["org_id"])
    op.create_table(
        "external_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_external_links_org"), nullable=False),
        sa.Column("connector_id", sa.Integer(), sa.ForeignKey("connectors.id", name="fk_external_links_connector"), nullable=False),
        sa.Column("local_kind", sa.String(20), nullable=False),
        sa.Column("local_id", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.String(100), nullable=False),
        sa.Column("external_number", sa.String(60), nullable=False, server_default=""),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("connector_id", "local_kind", "local_id", name="uq_external_link_local"),
    )
    op.create_index("ix_external_links_org_id", "external_links", ["org_id"])
    op.create_index("ix_external_links_connector_id", "external_links", ["connector_id"])
    op.create_index("ix_external_links_external_id", "external_links", ["external_id"])
    with op.batch_alter_table("devices") as batch:
        batch.add_column(sa.Column("cloud_provider", sa.String(10), nullable=False, server_default=""))
        batch.add_column(sa.Column("cloud_id", sa.String(300), nullable=False, server_default=""))
        batch.add_column(sa.Column("cloud_region", sa.String(80), nullable=False, server_default=""))
        batch.create_index("ix_devices_cloud_id", ["cloud_id"])


def downgrade() -> None:
    with op.batch_alter_table("devices") as batch:
        batch.drop_index("ix_devices_cloud_id")
        batch.drop_column("cloud_region")
        batch.drop_column("cloud_id")
        batch.drop_column("cloud_provider")
    op.drop_index("ix_external_links_external_id", table_name="external_links")
    op.drop_index("ix_external_links_connector_id", table_name="external_links")
    op.drop_index("ix_external_links_org_id", table_name="external_links")
    op.drop_table("external_links")
    op.drop_index("ix_connectors_org_id", table_name="connectors")
    op.drop_table("connectors")
