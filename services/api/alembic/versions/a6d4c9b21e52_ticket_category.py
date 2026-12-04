"""Add a category to service tickets.

Revision ID: a6d4c9b21e52
Revises: e2c8b4f6a109
"""

import sqlalchemy as sa
from alembic import op

revision = "a6d4c9b21e52"
down_revision = "e2c8b4f6a109"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tickets", sa.Column("category", sa.String(20), nullable=False, server_default="general"))


def downgrade() -> None:
    with op.batch_alter_table("tickets") as batch:
        batch.drop_column("category")
