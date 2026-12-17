"""Incidents that group related alerts.

Revision ID: b5d7f9a1c3e6
Revises: a4c6e8f0b2d5
"""
import sqlalchemy as sa
from alembic import op

revision = "b5d7f9a1c3e6"
down_revision = "a4c6e8f0b2d5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "alert_incidents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("scope", sa.String(60), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("assigned_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("acked_by", sa.String(255), nullable=False, server_default=""),
        sa.Column("acked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_alert_incidents_org_id", "alert_incidents", ["org_id"])
    op.create_index("ix_alert_incidents_status", "alert_incidents", ["status"])
    with op.batch_alter_table("alerts") as t:
        t.add_column(sa.Column("incident_id", sa.Integer(), nullable=True))
        t.add_column(sa.Column("no_group", sa.Boolean(), nullable=False, server_default=sa.false()))
        t.create_foreign_key("fk_alerts_incident", "alert_incidents", ["incident_id"], ["id"], ondelete="SET NULL")
        t.create_index("ix_alerts_incident_id", ["incident_id"])


def downgrade() -> None:
    with op.batch_alter_table("alerts") as t:
        t.drop_index("ix_alerts_incident_id")
        t.drop_constraint("fk_alerts_incident", type_="foreignkey")
        t.drop_column("no_group")
        t.drop_column("incident_id")
    op.drop_table("alert_incidents")
