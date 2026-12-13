"""playbooks: reusable steps drafted from resolved tickets"""
import sqlalchemy as sa
from alembic import op

revision = "b9d1f3a5c7e2"
down_revision = "a7c9e1b3d5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "playbooks" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "playbooks",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, sa.ForeignKey("orgs.id", name="fk_playbooks_org"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("problem", sa.Text, nullable=False, server_default=""),
        sa.Column("steps", sa.Text, nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("drafted_by", sa.String(20), nullable=False, server_default="person"),
        sa.Column("source_ticket_id", sa.Integer, sa.ForeignKey("tickets.id", name="fk_playbooks_ticket", ondelete="SET NULL"), nullable=True),
        sa.Column("proof_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("approved_by", sa.String(255), nullable=False, server_default=""),
        sa.Column("uses", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_playbooks_org_id", "playbooks", ["org_id"])


def downgrade() -> None:
    op.drop_table("playbooks")
