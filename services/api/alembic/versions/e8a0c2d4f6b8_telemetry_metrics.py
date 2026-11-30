"""OTLP metrics storage.

Revision ID: e8a0c2d4f6b8
Revises: d7f9b1c3e5a7
"""
import sqlalchemy as sa
from alembic import op

revision = "e8a0c2d4f6b8"
down_revision = "d7f9b1c3e5a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "telemetry_metrics",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_telemetry_metrics_org"), nullable=False),
        sa.Column("service", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False, server_default="gauge"),
        sa.Column("unit", sa.String(40), nullable=False, server_default=""),
        sa.Column("value", sa.Float(), nullable=False, server_default="0"),
        sa.Column("attributes", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_telemetry_metrics_lookup", "telemetry_metrics", ["org_id", "name", "observed_at"])
    op.create_index("ix_telemetry_metrics_received_at", "telemetry_metrics", ["received_at"])
    op.create_index("ix_telemetry_events_org_observed", "telemetry_events", ["org_id", "observed_at"])


def downgrade() -> None:
    op.drop_index("ix_telemetry_events_org_observed", table_name="telemetry_events")
    op.drop_index("ix_telemetry_metrics_received_at", table_name="telemetry_metrics")
    op.drop_index("ix_telemetry_metrics_lookup", table_name="telemetry_metrics")
    op.drop_table("telemetry_metrics")
