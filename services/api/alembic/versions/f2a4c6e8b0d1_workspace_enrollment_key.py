"""Workspace enrollment key: agents deployed in bulk (Group Policy, Intune, MDM, scripts) register themselves.

Revision ID: f2a4c6e8b0d1
Revises: e7b9d1f3a5c7
"""
import sqlalchemy as sa
from alembic import op

revision = "f2a4c6e8b0d1"
down_revision = "e7b9d1f3a5c7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("orgs") as batch:
        batch.add_column(sa.Column("enroll_key_sha256", sa.String(64), nullable=False, server_default=""))
        batch.add_column(sa.Column("enroll_key_created_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_orgs_enroll_key_sha256", "orgs", ["enroll_key_sha256"])


def downgrade() -> None:
    op.drop_index("ix_orgs_enroll_key_sha256", "orgs")
    with op.batch_alter_table("orgs") as batch:
        batch.drop_column("enroll_key_created_at")
        batch.drop_column("enroll_key_sha256")
