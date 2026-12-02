"""Continuum: Infrastructure DNA, recovery plans, drills.

Revision ID: b3c5d7e9f1a4
Revises: a2b4c6d8e0f2
"""
import sqlalchemy as sa
from alembic import op

revision = "b3c5d7e9f1a4"
down_revision = "a2b4c6d8e0f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dna_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_dna_snapshots_org"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_dna_snapshots_device", ondelete="CASCADE"), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("manifest", sa.Text(), nullable=False),
        sa.Column("drift", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ("org_id", "device_id", "created_at"):
        op.create_index(f"ix_dna_snapshots_{col}", "dna_snapshots", [col])
    op.create_table(
        "continuum_services",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_continuum_services_org"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("tier", sa.String(10), nullable=False),
        sa.Column("rto_s", sa.Integer(), nullable=False),
        sa.Column("rpo_s", sa.Integer(), nullable=False),
        sa.Column("device_ids", sa.Text(), nullable=False),
        sa.Column("standby_device_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_continuum_services_standby"), nullable=True),
        sa.Column("depends_on", sa.Text(), nullable=False),
        sa.Column("runbook", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_continuum_services_org_id", "continuum_services", ["org_id"])
    op.create_table(
        "continuum_drills",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_continuum_drills_org"), nullable=False),
        sa.Column("service_id", sa.Integer(), sa.ForeignKey("continuum_services.id", name="fk_continuum_drills_service", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("requested_by", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    for col in ("org_id", "service_id", "status"):
        op.create_index(f"ix_continuum_drills_{col}", "continuum_drills", [col])


def downgrade() -> None:
    for col in ("org_id", "service_id", "status"):
        op.drop_index(f"ix_continuum_drills_{col}", "continuum_drills")
    op.drop_table("continuum_drills")
    op.drop_index("ix_continuum_services_org_id", "continuum_services")
    op.drop_table("continuum_services")
    for col in ("org_id", "device_id", "created_at"):
        op.drop_index(f"ix_dna_snapshots_{col}", "dna_snapshots")
    op.drop_table("dna_snapshots")
