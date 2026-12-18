"""Client documentation can also be linked to a site.

Revision ID: c8e0a2d4f6b1
Revises: d4f6a8c0e2b3
"""
import sqlalchemy as sa
from alembic import op

revision = "c8e0a2d4f6b1"
down_revision = "d4f6a8c0e2b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("client_doc_links") as batch:
        batch.add_column(sa.Column("site_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_client_doc_links_site", "sites", ["site_id"], ["id"], ondelete="CASCADE")
        batch.create_index("ix_client_doc_links_site_id", ["site_id"])


def downgrade() -> None:
    with op.batch_alter_table("client_doc_links") as batch:
        batch.drop_index("ix_client_doc_links_site_id")
        batch.drop_constraint("fk_client_doc_links_site", type_="foreignkey")
        batch.drop_column("site_id")
