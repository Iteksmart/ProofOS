"""Keep the household help link, encrypted, so it can be copied again.

Revision ID: f7b9d1e3a5c8
Revises: e6a8c0d2f4b7
"""
from alembic import op
import sqlalchemy as sa

revision = "f7b9d1e3a5c8"
down_revision = "e6a8c0d2f4b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orgs", sa.Column("help_token_enc", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("orgs", "help_token_enc")
