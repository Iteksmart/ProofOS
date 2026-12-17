"""Whether an installed patch has been confirmed by a later scan.

Revision ID: f3b5d7e9a1c4
Revises: e2a4c6d8f0b3
"""
import sqlalchemy as sa
from alembic import op

revision = "f3b5d7e9a1c4"
down_revision = "e2a4c6d8f0b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("patches", sa.Column("verification", sa.String(20), nullable=False, server_default=""))
    op.add_column("patches", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("patches", "verified_at")
    op.drop_column("patches", "verification")
