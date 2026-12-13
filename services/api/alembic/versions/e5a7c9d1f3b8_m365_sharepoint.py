"""Microsoft 365: optional SharePoint backup"""
import sqlalchemy as sa
from alembic import op

revision = "e5a7c9d1f3b8"
down_revision = "d3f5b7a9c1e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "include_sharepoint" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("m365_connections")}:
        return
    op.add_column("m365_connections", sa.Column("include_sharepoint", sa.Boolean, nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("m365_connections", "include_sharepoint")
