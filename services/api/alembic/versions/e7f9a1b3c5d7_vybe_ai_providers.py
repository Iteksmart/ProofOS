"""Vybe: workspace AI providers and knowledge-article evidence.

Revision ID: e7f9a1b3c5d7
Revises: d6e8f0a2b4c6
"""
import sqlalchemy as sa
from alembic import op

revision = "e7f9a1b3c5d7"
down_revision = "d6e8f0a2b4c6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_provider_settings",
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_ai_provider_settings_org"), primary_key=True),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("base_url", sa.String(300), nullable=False),
        sa.Column("key_enc", sa.Text(), nullable=False),
        sa.Column("key_hint", sa.String(12), nullable=False),
        sa.Column("last_test_ok", sa.Boolean(), nullable=True),
        sa.Column("last_test_detail", sa.String(300), nullable=False),
        sa.Column("updated_by", sa.String(255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "article_evidence",
        sa.Column("article_id", sa.Integer(), sa.ForeignKey("articles.id", name="fk_article_evidence_article"), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_article_evidence_org"), nullable=False),
        sa.Column("ticket_id", sa.Integer(), sa.ForeignKey("tickets.id", name="fk_article_evidence_ticket"), nullable=True),
        sa.Column("proof", sa.Text(), nullable=False),
        sa.Column("drafted_by", sa.String(80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_article_evidence_org_id", "article_evidence", ["org_id"])
    op.create_index("ix_article_evidence_ticket_id", "article_evidence", ["ticket_id"])


def downgrade() -> None:
    op.drop_index("ix_article_evidence_ticket_id", "article_evidence")
    op.drop_index("ix_article_evidence_org_id", "article_evidence")
    op.drop_table("article_evidence")
    op.drop_table("ai_provider_settings")
