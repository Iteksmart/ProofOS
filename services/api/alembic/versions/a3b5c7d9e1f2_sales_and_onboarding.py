"""Sales leads, approval-gated sales emails, and once-only onboarding emails.

Revision ID: a3b5c7d9e1f2
Revises: f2a4c6e8b0d1
"""
import sqlalchemy as sa
from alembic import op

revision = "a3b5c7d9e1f2"
down_revision = "f2a4c6e8b0d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sales_leads",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("company", sa.String(200), nullable=False, server_default=""),
        sa.Column("website", sa.String(255), nullable=False, server_default=""),
        sa.Column("role", sa.String(120), nullable=False, server_default=""),
        sa.Column("company_type", sa.String(40), nullable=False, server_default=""),
        sa.Column("endpoints_estimate", sa.Integer(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("source", sa.String(40), nullable=False, server_default="website"),
        sa.Column("consent", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(20), nullable=False, server_default="new"),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("score_reasons", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("ai_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("auto_followup", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sequence_step", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_contacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unsubscribe_token", sa.String(64), nullable=False),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_sales_leads_org"), nullable=True),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sales_leads_email", "sales_leads", ["email"])
    op.create_index("ix_sales_leads_status", "sales_leads", ["status"])
    op.create_index("ix_sales_leads_unsubscribe_token", "sales_leads", ["unsubscribe_token"], unique=True)
    op.create_table(
        "sales_emails",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("lead_id", sa.Integer(), sa.ForeignKey("sales_leads.id", name="fk_sales_emails_lead"), nullable=False),
        sa.Column("step", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("body_sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("drafted_by", sa.String(80), nullable=False, server_default=""),
        sa.Column("approved_by", sa.String(255), nullable=False, server_default=""),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sales_emails_lead_id", "sales_emails", ["lead_id"])
    op.create_index("ix_sales_emails_status", "sales_emails", ["status"])
    op.create_table(
        "onboarding_emails",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_onboarding_emails_org"), nullable=False),
        sa.Column("template", sa.String(40), nullable=False),
        sa.Column("to_email", sa.String(255), nullable=False, server_default=""),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("org_id", "template", name="uq_onboarding_emails_org_template"),
    )
    op.create_index("ix_onboarding_emails_org_id", "onboarding_emails", ["org_id"])


def downgrade() -> None:
    op.drop_index("ix_onboarding_emails_org_id", "onboarding_emails")
    op.drop_table("onboarding_emails")
    op.drop_index("ix_sales_emails_status", "sales_emails")
    op.drop_index("ix_sales_emails_lead_id", "sales_emails")
    op.drop_table("sales_emails")
    op.drop_index("ix_sales_leads_unsubscribe_token", "sales_leads")
    op.drop_index("ix_sales_leads_status", "sales_leads")
    op.drop_index("ix_sales_leads_email", "sales_leads")
    op.drop_table("sales_leads")
