"""users: authenticator-app second factor"""
import sqlalchemy as sa
from alembic import op

revision = "f7b9d1a3c5e8"
down_revision = "e5a7c9d1f3b8"
branch_labels = None
depends_on = None

COLUMNS = (("totp_secret_enc", sa.Text, ""), ("totp_enabled", sa.Boolean, sa.false()), ("totp_last_step", sa.Integer, "0"), ("totp_recovery", sa.Text, "[]"))


def upgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("users")}
    for name, kind, default in COLUMNS:
        if name not in have:
            op.add_column("users", sa.Column(name, kind, nullable=False, server_default=default))


def downgrade() -> None:
    for name, _, _ in reversed(COLUMNS):
        op.drop_column("users", name)
