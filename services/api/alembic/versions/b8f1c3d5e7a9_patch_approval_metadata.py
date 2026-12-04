"""Record patch approval provenance and the rollback behaviour shown before deployment.

Revision ID: b8f1c3d5e7a9
Revises: d5e7f9a1b3c6
"""
import sqlalchemy as sa
from alembic import op

revision = "b8f1c3d5e7a9"
down_revision = "d5e7f9a1b3c6"
branch_labels = None
depends_on = None

DEFAULT_ROLLBACK_BEHAVIOR = (
    "No automatic rollback. A failed install leaves the current package version "
    "in place; no automatic reboot is scheduled."
)


def upgrade() -> None:
    with op.batch_alter_table("patches") as batch:
        batch.add_column(sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("approved_by", sa.String(255), nullable=False, server_default=""))
        batch.add_column(sa.Column("rollback_behavior", sa.Text(), nullable=False,
                                   server_default=DEFAULT_ROLLBACK_BEHAVIOR))


def downgrade() -> None:
    with op.batch_alter_table("patches") as batch:
        batch.drop_column("rollback_behavior")
        batch.drop_column("approved_by")
        batch.drop_column("approved_at")
