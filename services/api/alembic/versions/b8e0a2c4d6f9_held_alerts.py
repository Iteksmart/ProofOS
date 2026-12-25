"""alerts held back by a maintenance window, raised when it ends"""
import sqlalchemy as sa
from alembic import op

revision = "b8e0a2c4d6f9"
down_revision = "a7d9f1c3e5b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "held_alerts" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "held_alerts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id"), nullable=True),
        sa.Column("mute_id", sa.Integer(), sa.ForeignKey("alert_mutes.id"), nullable=False),
        sa.Column("kind", sa.String(50), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("occurrences", sa.Integer(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("org_id", "fingerprint", name="uq_held_alert"),
    )
    op.create_index("ix_held_alerts_device_id", "held_alerts", ["device_id"])
    op.create_index("ix_held_alerts_mute_id", "held_alerts", ["mute_id"])


def downgrade() -> None:
    op.drop_table("held_alerts")
