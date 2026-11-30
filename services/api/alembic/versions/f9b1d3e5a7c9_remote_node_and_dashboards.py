"""MeshCentral node link on devices, and custom dashboards.

Revision ID: f9b1d3e5a7c9
Revises: e8a0c2d4f6b8
"""
import sqlalchemy as sa
from alembic import op

revision = "f9b1d3e5a7c9"
down_revision = "e8a0c2d4f6b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("devices") as batch:
        batch.add_column(sa.Column("remote_node_id", sa.String(200), nullable=False, server_default=""))
    op.create_table(
        "dashboards",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_dashboards_org"), nullable=False, index=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("panels", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("dashboards")
    with op.batch_alter_table("devices") as batch:
        batch.drop_column("remote_node_id")
