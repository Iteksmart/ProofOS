"""Microsoft 365: optional mailbox backup"""
import sqlalchemy as sa
from alembic import op

revision = "d3f5b7a9c1e6"
down_revision = "c1e3a5b7d9f4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "include_mail" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("m365_connections")}:
        return
    op.add_column("m365_connections", sa.Column("include_mail", sa.Boolean, nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("m365_connections", "include_mail")
