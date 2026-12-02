"""Web Push for the phone app.

Revision ID: a2b4c6d8e0f2
Revises: f1a3c5e7b9d1
"""
import sqlalchemy as sa
from alembic import op

revision = "a2b4c6d8e0f2"
down_revision = "f1a3c5e7b9d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("web_push_keys", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("private_key_enc", sa.Text(), nullable=False),
                    sa.Column("public_key", sa.String(200), nullable=False))
    op.create_table(
        "web_push_subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_web_push_subs_org"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", name="fk_web_push_subs_user", ondelete="CASCADE"), nullable=False),
        sa.Column("endpoint", sa.String(1000), nullable=False, unique=True),
        sa.Column("p256dh", sa.String(200), nullable=False),
        sa.Column("auth", sa.String(100), nullable=False),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_ok_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_web_push_subscriptions_org_id", "web_push_subscriptions", ["org_id"])
    op.create_index("ix_web_push_subscriptions_user_id", "web_push_subscriptions", ["user_id"])
    op.create_table("web_push_state",
                    sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_web_push_state_org"), primary_key=True),
                    sa.Column("last_alert_id", sa.Integer(), nullable=False), sa.Column("last_approval_id", sa.Integer(), nullable=False))


def downgrade() -> None:
    op.drop_table("web_push_state")
    op.drop_index("ix_web_push_subscriptions_user_id", "web_push_subscriptions")
    op.drop_index("ix_web_push_subscriptions_org_id", "web_push_subscriptions")
    op.drop_table("web_push_subscriptions")
    op.drop_table("web_push_keys")
