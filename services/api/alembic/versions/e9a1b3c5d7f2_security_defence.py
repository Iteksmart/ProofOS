"""AI-assisted defence: security policy, events, incidents, responses.

Revision ID: e9a1b3c5d7f2
Revises: c2e6f8a41d35
"""
import sqlalchemy as sa
from alembic import op

revision = "e9a1b3c5d7f2"
down_revision = "c2e6f8a41d35"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "security_policies",
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_security_policies_org"), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False), sa.Column("detail", sa.Boolean(), nullable=False),
        sa.Column("logins", sa.Boolean(), nullable=False), sa.Column("auto_response", sa.Boolean(), nullable=False),
        sa.Column("watch_paths", sa.Text(), nullable=False), sa.Column("notice_by", sa.String(255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "security_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_security_events_org"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_security_events_device", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False), sa.Column("summary", sa.String(300), nullable=False), sa.Column("data", sa.Text(), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False), sa.Column("rule", sa.String(60), nullable=False),
        sa.Column("incident_id", sa.Integer(), nullable=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ("org_id", "device_id", "kind", "severity", "incident_id", "created_at"):
        op.create_index(f"ix_security_events_{col}", "security_events", [col])
    op.create_table(
        "security_incidents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_security_incidents_org"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_security_incidents_device", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False), sa.Column("severity", sa.String(10), nullable=False), sa.Column("status", sa.String(12), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False), sa.Column("rules", sa.Text(), nullable=False), sa.Column("analysis", sa.Text(), nullable=False),
        sa.Column("analysis_engine", sa.String(40), nullable=False), sa.Column("ai_verdict", sa.String(10), nullable=False),
        sa.Column("ai_actions", sa.Text(), nullable=False), sa.Column("ticket_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_by", sa.String(255), nullable=False),
    )
    for col in ("org_id", "device_id", "severity", "status", "created_at"):
        op.create_index(f"ix_security_incidents_{col}", "security_incidents", [col])
    op.create_table(
        "security_responses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_security_responses_org"), nullable=False),
        sa.Column("incident_id", sa.Integer(), sa.ForeignKey("security_incidents.id", name="fk_security_responses_incident", ondelete="CASCADE"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_security_responses_device", ondelete="CASCADE"), nullable=False),
        sa.Column("action", sa.String(20), nullable=False), sa.Column("params", sa.Text(), nullable=False), sa.Column("mode", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False), sa.Column("approval_id", sa.Integer(), nullable=True), sa.Column("result", sa.String(400), nullable=False),
        sa.Column("requested_by", sa.String(255), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    for col in ("org_id", "incident_id", "device_id", "status", "created_at"):
        op.create_index(f"ix_security_responses_{col}", "security_responses", [col])


def downgrade() -> None:
    for col in ("org_id", "incident_id", "device_id", "status", "created_at"):
        op.drop_index(f"ix_security_responses_{col}", "security_responses")
    op.drop_table("security_responses")
    for col in ("org_id", "device_id", "severity", "status", "created_at"):
        op.drop_index(f"ix_security_incidents_{col}", "security_incidents")
    op.drop_table("security_incidents")
    for col in ("org_id", "device_id", "kind", "severity", "incident_id", "created_at"):
        op.drop_index(f"ix_security_events_{col}", "security_events")
    op.drop_table("security_events")
    op.drop_table("security_policies")
