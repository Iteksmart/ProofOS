"""Per-client AI autonomy setting.

Revision ID: c0e2a4b6d8f1
Revises: b9d1f3a5c7e0
"""
import sqlalchemy as sa
from alembic import op

revision = "c0e2a4b6d8f1"
down_revision = "b9d1f3a5c7e0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("customers", sa.Column("ai_autonomy", sa.String(10), nullable=False, server_default="default"))


def downgrade() -> None:
    op.drop_column("customers", "ai_autonomy")
