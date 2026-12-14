"""home or business workspaces, and who uses a home device"""
from alembic import op
import sqlalchemy as sa

revision = "e6a8c0d2f4b7"
down_revision = "d5f7a9c1e3b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orgs", sa.Column("kind", sa.String(10), nullable=False, server_default="business"))
    op.add_column("devices", sa.Column("person", sa.String(80), nullable=False, server_default=""))
    op.add_column("devices", sa.Column("purchase_year", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("orgs", sa.Column("weekly_digest", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("orgs", sa.Column("digest_sent_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("orgs", sa.Column("watch_network", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("orgs", sa.Column("network_scanned_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("orgs", sa.Column("known_hosts", sa.Text(), nullable=False, server_default="[]"))
    op.add_column("orgs", sa.Column("emergency_contact", sa.String(500), nullable=False, server_default=""))
    op.add_column("orgs", sa.Column("utc_offset_minutes", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("orgs", sa.Column("help_token_sha256", sa.String(64), nullable=False, server_default=""))
    op.create_index("ix_orgs_help_token_sha256", "orgs", ["help_token_sha256"])
    for name in ("bedtime_start", "bedtime_end"):
        op.add_column("devices", sa.Column(name, sa.Integer(), nullable=False, server_default="-1"))
    for name in ("bedtime_sent_at", "bedtime_snooze_until"):
        op.add_column("devices", sa.Column(name, sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "estate_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("notes", sa.String(1000), nullable=False, server_default=""),
    )
    op.create_index("ix_estate_items_org_id", "estate_items", ["org_id"])


def downgrade() -> None:
    op.drop_table("estate_items")
    for name in ("bedtime_snooze_until", "bedtime_sent_at", "bedtime_end", "bedtime_start"):
        op.drop_column("devices", name)
    op.drop_index("ix_orgs_help_token_sha256", "orgs")
    op.drop_column("orgs", "help_token_sha256")
    op.drop_column("orgs", "utc_offset_minutes")
    for column in ("emergency_contact", "known_hosts", "network_scanned_at", "watch_network", "digest_sent_at", "weekly_digest"):
        op.drop_column("orgs", column)
    op.drop_column("devices", "purchase_year")
    op.drop_column("devices", "person")
    op.drop_column("orgs", "kind")
