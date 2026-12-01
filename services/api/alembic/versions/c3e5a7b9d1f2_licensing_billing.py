"""License and billing fields on workspaces.

Revision ID: c3e5a7b9d1f2
Revises: b2d4f6a8c0e1
"""
import sqlalchemy as sa
from alembic import op

revision = "c3e5a7b9d1f2"
down_revision = "b2d4f6a8c0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("orgs") as batch:
        batch.add_column(sa.Column("license_token", sa.Text(), nullable=False, server_default=""))
        batch.add_column(sa.Column("license_key", sa.String(40), nullable=False, server_default=""))
        batch.add_column(sa.Column("license_expires_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("licensed_endpoints", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("billing_status", sa.String(20), nullable=False, server_default=""))
        batch.add_column(sa.Column("stripe_customer_id", sa.String(80), nullable=False, server_default=""))
        batch.add_column(sa.Column("stripe_subscription_id", sa.String(80), nullable=False, server_default=""))
        batch.create_index("ix_orgs_stripe_subscription_id", ["stripe_subscription_id"])


def downgrade() -> None:
    with op.batch_alter_table("orgs") as batch:
        batch.drop_index("ix_orgs_stripe_subscription_id")
        for col in ("stripe_subscription_id", "stripe_customer_id", "billing_status", "licensed_endpoints",
                    "license_expires_at", "license_key", "license_token"):
            batch.drop_column(col)
