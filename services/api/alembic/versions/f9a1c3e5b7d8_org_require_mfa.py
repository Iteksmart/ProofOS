"""orgs: require multi-factor sign-in"""
import sqlalchemy as sa
from alembic import op

revision = "f9a1c3e5b7d8"
down_revision = "f7b9d1a3c5e8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "require_mfa" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("orgs")}:
        op.add_column("orgs", sa.Column("require_mfa", sa.Boolean, nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("orgs", "require_mfa")
