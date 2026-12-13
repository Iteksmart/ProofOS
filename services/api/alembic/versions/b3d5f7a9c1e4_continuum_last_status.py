"""continuum services: remember readiness, to notice when it drops"""
import sqlalchemy as sa
from alembic import op

revision = "b3d5f7a9c1e4"
down_revision = "f9a1c3e5b7d8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "last_status" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("continuum_services")}:
        op.add_column("continuum_services", sa.Column("last_status", sa.String(12), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("continuum_services", "last_status")
