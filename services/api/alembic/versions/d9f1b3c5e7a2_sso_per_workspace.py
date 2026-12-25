"""Single sign-on per workspace: each has its own identity provider, addresses and sign-in requests.

Revision ID: d9f1b3c5e7a2
Revises: c7e9a1b3d5f8
"""
import uuid

import sqlalchemy as sa
from alembic import op

revision = "d9f1b3c5e7a2"
down_revision = "c7e9a1b3d5f8"
branch_labels = None
depends_on = None

TEXTS = (("key", 32), ("sso_url", 1000), ("tested_by", 255), ("problem", 500))
TIMES = ("metadata_at", "tested_at", "last_used_at", "problem_at")


def upgrade() -> None:
    for name, size in TEXTS:
        op.add_column("sso_configs", sa.Column(name, sa.String(size), nullable=False, server_default=""))
    op.add_column("sso_configs", sa.Column("certificates", sa.Text(), nullable=False, server_default="[]"))
    op.add_column("sso_configs", sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.false()))
    for name in TIMES:
        op.add_column("sso_configs", sa.Column(name, sa.DateTime(timezone=True), nullable=True))
    op.drop_column("sso_configs", "provider")
    # A setting saved before this change held no certificate, so it could never sign anyone in. It starts as not tested and off.
    configs = sa.table("sso_configs", sa.column("id"), sa.column("key"), sa.column("enabled"))
    for (row_id,) in op.get_bind().execute(sa.select(configs.c.id)).fetchall():
        op.execute(configs.update().where(configs.c.id == row_id).values(key=uuid.uuid4().hex, enabled=False))
    op.create_index("ix_sso_configs_key", "sso_configs", ["key"], unique=True)
    op.create_table(
        "sso_logins",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("browser_sha256", sa.String(64), nullable=False, server_default=""),
        sa.Column("state", sa.String(10), nullable=False, server_default="started"),
        sa.Column("tester_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_sso_logins_org_id", "sso_logins", ["org_id"])
    op.create_index("ix_sso_logins_created_at", "sso_logins", ["created_at"])


def downgrade() -> None:
    op.drop_table("sso_logins")
    op.drop_index("ix_sso_configs_key", table_name="sso_configs")
    op.add_column("sso_configs", sa.Column("provider", sa.String(50), nullable=False, server_default="saml"))
    for name in (*TIMES, "required", "certificates", *(n for n, _ in TEXTS)):
        op.drop_column("sso_configs", name)
