"""on-call shifts, quotes and invoice payment tracking"""
from alembic import op
import sqlalchemy as sa

revision = "d5f7a9c1e3b6"
down_revision = "c4e6a8b0d2f5"
branch_labels = None
depends_on = None


def _ts(name, nullable=False):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.add_column("orgs", sa.Column("payment_link", sa.String(500), nullable=False, server_default=""))
    op.add_column("orgs", sa.Column("payment_instructions", sa.String(1000), nullable=False, server_default=""))
    op.add_column("invoices", _ts("paid_at", nullable=True))
    op.add_column("invoices", sa.Column("paid_note", sa.String(255), nullable=False, server_default=""))
    op.add_column("orgs", sa.Column("auto_invoice", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("orgs", sa.Column("reminder_after_days", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("orgs", sa.Column("prorate_devices", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("orgs", _ts("trial_ends_at", nullable=True))
    op.add_column("invoices", sa.Column("reminders_sent", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("invoices", _ts("last_reminder_at", nullable=True))
    op.create_table(
        "quotes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("lines", sa.Text(), nullable=False),
        sa.Column("total", sa.Float(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        _ts("created_at"),
        _ts("decided_at", nullable=True),
        sa.Column("decided_by", sa.String(255), nullable=False, server_default=""),
    )
    op.create_index("ix_quotes_org_id", "quotes", ["org_id"])
    op.create_index("ix_quotes_customer_id", "quotes", ["customer_id"])
    op.create_table(
        "oncall_shifts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        _ts("starts_at"),
        _ts("ends_at"),
    )
    op.create_index("ix_oncall_shifts_org_id", "oncall_shifts", ["org_id"])
    op.create_index("ix_oncall_shifts_user_id", "oncall_shifts", ["user_id"])


def downgrade() -> None:
    op.drop_table("oncall_shifts")
    op.drop_table("quotes")
    for column in ("last_reminder_at", "reminders_sent"):
        op.drop_column("invoices", column)
    for column in ("trial_ends_at", "prorate_devices", "reminder_after_days", "auto_invoice"):
        op.drop_column("orgs", column)
    op.drop_column("invoices", "paid_note")
    op.drop_column("invoices", "paid_at")
    op.drop_column("orgs", "payment_instructions")
    op.drop_column("orgs", "payment_link")
