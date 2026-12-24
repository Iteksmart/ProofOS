"""SCIM: the identity provider connection of a workspace, its groups, and what it manages on each person.

Revision ID: c7e9a1b3d5f8
Revises: a3c5e7f9b1d4
"""
import sqlalchemy as sa
from alembic import op

revision = "c7e9a1b3d5f8"
down_revision = "a3c5e7f9b1d4"
branch_labels = None
depends_on = None

NAMES = (("display_name", 255), ("given_name", 120), ("family_name", 120), ("scim_external_id", 255), ("scim_state", 10))


def upgrade() -> None:
    for name, size in NAMES:
        op.add_column("users", sa.Column(name, sa.String(size), nullable=False, server_default=""))
    op.add_column("users", sa.Column("role_from_groups", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "scim_connections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("token_sha256", sa.String(64), nullable=False),
        sa.Column("default_role", sa.String(50), nullable=False, server_default="viewer"),
        sa.Column("created_by", sa.String(255), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("problem", sa.String(500), nullable=False, server_default=""),
        sa.Column("problem_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_scim_connections_org_id", "scim_connections", ["org_id"], unique=True)
    op.create_index("ix_scim_connections_token_sha256", "scim_connections", ["token_sha256"], unique=True)
    op.create_table(
        "scim_groups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("external_id", sa.String(255), nullable=False, server_default=""),
        sa.Column("display_name", sa.String(255), nullable=False),
        sa.Column("role", sa.String(50), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_scim_groups_org_id", "scim_groups", ["org_id"])
    op.create_table(
        "scim_group_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("group_id", sa.Integer(), sa.ForeignKey("scim_groups.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.UniqueConstraint("group_id", "user_id", name="uq_scim_group_member"),
    )
    op.create_index("ix_scim_group_members_group_id", "scim_group_members", ["group_id"])
    op.create_index("ix_scim_group_members_user_id", "scim_group_members", ["user_id"])


def downgrade() -> None:
    op.drop_table("scim_group_members")
    op.drop_table("scim_groups")
    op.drop_table("scim_connections")
    op.drop_column("users", "role_from_groups")
    for name, _ in reversed(NAMES):
        op.drop_column("users", name)
