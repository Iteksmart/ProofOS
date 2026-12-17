"""Time approval, and which invoice each time entry was billed on.

Revision ID: c6e8a0b2d4f7
Revises: b5d7f9a1c3e6
"""
import datetime as dt

import sqlalchemy as sa
from alembic import op

revision = "c6e8a0b2d4f7"
down_revision = "b5d7f9a1c3e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("orgs") as t:
        t.add_column(sa.Column("require_time_approval", sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table("time_entries") as t:
        t.add_column(sa.Column("approval", sa.String(12), nullable=False, server_default="pending"))
        t.add_column(sa.Column("decided_by", sa.String(255), nullable=False, server_default=""))
        t.add_column(sa.Column("invoice_id", sa.Integer(), nullable=True))
        t.create_foreign_key("fk_time_entries_invoice", "invoices", ["invoice_id"], ["id"], ondelete="SET NULL")
        t.create_index("ix_time_entries_invoice_id", ["invoice_id"])

    # Link time that existing invoices already billed: same client, same month, logged before the invoice was issued.
    db = op.get_bind()
    invoices = sa.table("invoices", sa.column("id", sa.Integer), sa.column("org_id", sa.Integer), sa.column("customer_id", sa.Integer),
                        sa.column("period", sa.String), sa.column("created_at", sa.DateTime(timezone=True)))
    tickets = sa.table("tickets", sa.column("id", sa.Integer), sa.column("customer_id", sa.Integer))
    entries = sa.table("time_entries", sa.column("id", sa.Integer), sa.column("org_id", sa.Integer), sa.column("ticket_id", sa.Integer),
                       sa.column("billable", sa.Boolean), sa.column("invoice_id", sa.Integer), sa.column("created_at", sa.DateTime(timezone=True)))
    for inv in db.execute(sa.select(invoices)).all():
        year, month = int(inv.period[:4]), int(inv.period[5:7])
        start = dt.datetime(year, month, 1, tzinfo=dt.timezone.utc)
        end = dt.datetime(year + month // 12, month % 12 + 1, 1, tzinfo=dt.timezone.utc)
        db.execute(entries.update().where(
            entries.c.org_id == inv.org_id, entries.c.billable.is_(True), entries.c.invoice_id.is_(None),
            entries.c.created_at >= start, entries.c.created_at < end, entries.c.created_at <= inv.created_at,
            entries.c.ticket_id.in_(sa.select(tickets.c.id).where(tickets.c.customer_id == inv.customer_id)),
        ).values(invoice_id=inv.id))


def downgrade() -> None:
    with op.batch_alter_table("time_entries") as t:
        t.drop_index("ix_time_entries_invoice_id")
        t.drop_constraint("fk_time_entries_invoice", type_="foreignkey")
        t.drop_column("invoice_id")
        t.drop_column("decided_by")
        t.drop_column("approval")
    with op.batch_alter_table("orgs") as t:
        t.drop_column("require_time_approval")
