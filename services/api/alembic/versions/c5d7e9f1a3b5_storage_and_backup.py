"""Storage history per volume, and backup repositories, policies, assignments and runs.

Revision ID: c5d7e9f1a3b5
Revises: b4c6d8e0f2a3
"""
import sqlalchemy as sa
from alembic import op

revision = "c5d7e9f1a3b5"
down_revision = "b4c6d8e0f2a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "storage_samples",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_storage_samples_org"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_storage_samples_device"), nullable=False),
        sa.Column("mountpoint", sa.String(1024), nullable=False),
        sa.Column("total_bytes", sa.BigInteger(), nullable=False),
        sa.Column("used_bytes", sa.BigInteger(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_storage_samples_device_mount_at", "storage_samples", ["device_id", "mountpoint", "at"])
    op.create_index("ix_storage_samples_org_id", "storage_samples", ["org_id"])
    op.create_table(
        "backup_repositories",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_backup_repositories_org"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("location", sa.String(500), nullable=False),
        sa.Column("secret_enc", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_backup_repositories_org_id", "backup_repositories", ["org_id"])
    op.create_table(
        "backup_policies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_backup_policies_org"), nullable=False),
        sa.Column("repository_id", sa.Integer(), sa.ForeignKey("backup_repositories.id", name="fk_backup_policies_repo"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("paths", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("excludes", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("interval_hours", sa.Integer(), nullable=False, server_default="24"),
        sa.Column("keep_daily", sa.Integer(), nullable=False, server_default="7"),
        sa.Column("keep_weekly", sa.Integer(), nullable=False, server_default="4"),
        sa.Column("keep_monthly", sa.Integer(), nullable=False, server_default="6"),
        sa.Column("restore_test_days", sa.Integer(), nullable=False, server_default="7"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_backup_policies_org_id", "backup_policies", ["org_id"])
    op.create_table(
        "backup_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_backup_assignments_org"), nullable=False),
        sa.Column("policy_id", sa.Integer(), sa.ForeignKey("backup_policies.id", name="fk_backup_assignments_policy"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_backup_assignments_device"), nullable=False),
        sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_restore_test_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(20), nullable=False, server_default="never"),
        sa.Column("last_snapshot", sa.String(80), nullable=False, server_default=""),
        sa.Column("last_restore_test_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_restore_test_status", sa.String(20), nullable=False, server_default="never"),
        sa.UniqueConstraint("policy_id", "device_id", name="uq_backup_assignments_policy_device"),
    )
    op.create_index("ix_backup_assignments_device_id", "backup_assignments", ["device_id"])
    op.create_table(
        "backup_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_backup_runs_org"), nullable=False),
        sa.Column("assignment_id", sa.Integer(), sa.ForeignKey("backup_assignments.id", name="fk_backup_runs_assignment"), nullable=False),
        sa.Column("device_id", sa.Integer(), sa.ForeignKey("devices.id", name="fk_backup_runs_device"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("requested_by", sa.String(255), nullable=False, server_default=""),
        sa.Column("snapshot_id", sa.String(80), nullable=False, server_default=""),
        sa.Column("include", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("target", sa.String(1024), nullable=False, server_default=""),
        sa.Column("stats", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("error", sa.String(1000), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_backup_runs_device_id", "backup_runs", ["device_id"])
    op.create_index("ix_backup_runs_org_id", "backup_runs", ["org_id"])


def downgrade() -> None:
    for idx, table in (("ix_backup_runs_org_id", "backup_runs"), ("ix_backup_runs_device_id", "backup_runs")):
        op.drop_index(idx, table)
    op.drop_table("backup_runs")
    op.drop_index("ix_backup_assignments_device_id", "backup_assignments")
    op.drop_table("backup_assignments")
    op.drop_index("ix_backup_policies_org_id", "backup_policies")
    op.drop_table("backup_policies")
    op.drop_index("ix_backup_repositories_org_id", "backup_repositories")
    op.drop_table("backup_repositories")
    op.drop_index("ix_storage_samples_org_id", "storage_samples")
    op.drop_index("ix_storage_samples_device_mount_at", "storage_samples")
    op.drop_table("storage_samples")
