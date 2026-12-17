"""The check that runs after a change is carried out.

Revision ID: f9b1d3e5a7c0
Revises: e8a0c2d4f6b9
"""
import sqlalchemy as sa
from alembic import op

revision = "f9b1d3e5a7c0"
down_revision = "e8a0c2d4f6b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("change_requests") as t:
        t.add_column(sa.Column("postcheck_status", sa.String(12), nullable=False, server_default=""))
        t.add_column(sa.Column("postcheck_at", sa.DateTime(timezone=True), nullable=True))
        t.add_column(sa.Column("postcheck_detail", sa.Text(), nullable=False, server_default="{}"))


def downgrade() -> None:
    with op.batch_alter_table("change_requests") as t:
        t.drop_column("postcheck_detail")
        t.drop_column("postcheck_at")
        t.drop_column("postcheck_status")
