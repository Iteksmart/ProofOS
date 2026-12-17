"""How many people use a service.

Revision ID: e8a0c2d4f6b9
Revises: d7f9b1c3e5a8
"""
import sqlalchemy as sa
from alembic import op

revision = "e8a0c2d4f6b9"
down_revision = "d7f9b1c3e5a8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("service_nodes") as t:
        t.add_column(sa.Column("people", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("service_nodes") as t:
        t.drop_column("people")
