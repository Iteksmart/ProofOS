"""Nemotron auto-fix: settings and runs.

Revision ID: d6e8f0a2b4c6
Revises: c5d7e9f1a3b5
"""
import sqlalchemy as sa
from alembic import op

revision = "d6e8f0a2b4c6"
down_revision = "c5d7e9f1a3b5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "autofix_settings",
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_autofix_settings_org"), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("playbooks", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.String(255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "autofixes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_autofixes_org"), nullable=False),
        sa.Column("alert_id", sa.Integer(), sa.ForeignKey("alerts.id", name="fk_autofixes_alert"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_autofixes_device"), nullable=True),
        sa.Column("playbook", sa.String(40), nullable=False),
        sa.Column("mode", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("ticket_id", sa.Integer(), sa.ForeignKey("tickets.id", name="fk_autofixes_ticket"), nullable=True),
        sa.Column("run_id", sa.Integer(), nullable=True),
        sa.Column("approval_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    for col in ("org_id", "alert_id", "device_id", "status", "created_at"):
        op.create_index(f"ix_autofixes_{col}", "autofixes", [col])


def downgrade() -> None:
    for col in ("org_id", "alert_id", "device_id", "status", "created_at"):
        op.drop_index(f"ix_autofixes_{col}", "autofixes")
    op.drop_table("autofixes")
    op.drop_table("autofix_settings")
