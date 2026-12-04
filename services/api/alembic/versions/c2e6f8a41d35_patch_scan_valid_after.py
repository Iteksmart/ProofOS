"""Keep patch assessments scoped to the current boot and enrollment.

Revision ID: c2e6f8a41d35
Revises: a6d4c9b21e52
"""

import datetime as dt
import json

import sqlalchemy as sa
from alembic import op

revision = "c2e6f8a41d35"
down_revision = "a6d4c9b21e52"
branch_labels = None
depends_on = None


def _utc(value):
    return value.astimezone(dt.timezone.utc) if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def upgrade() -> None:
    op.add_column("devices", sa.Column("patch_scan_valid_after", sa.DateTime(timezone=True), nullable=True))
    if op.get_context().as_sql:
        return
    snapshots = sa.table("device_inventory", sa.column("device_id", sa.Integer), sa.column("org_id", sa.Integer),
                         sa.column("payload", sa.Text), sa.column("collected_at", sa.DateTime(timezone=True)))
    devices = sa.table("devices", sa.column("id", sa.Integer), sa.column("org_id", sa.Integer),
                       sa.column("patch_scan_valid_after", sa.DateTime(timezone=True)))
    update = devices.update().where(devices.c.id == sa.bindparam("endpoint_id"),
                                    devices.c.org_id == sa.bindparam("workspace_id"))
    connection = op.get_bind()
    for batch in connection.execute(sa.select(snapshots)).partitions(200):
        values = []
        for snapshot in batch:
            try:
                raw_boot = json.loads(snapshot.payload)["hardware"]["boot_time"]
                boot = _utc(dt.datetime.fromisoformat(raw_boot))
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if snapshot.collected_at and boot <= _utc(snapshot.collected_at):
                values.append({"endpoint_id": snapshot.device_id, "workspace_id": snapshot.org_id, "patch_scan_valid_after": boot})
        if values:
            connection.execute(update, values)


def downgrade() -> None:
    with op.batch_alter_table("devices") as batch:
        batch.drop_column("patch_scan_valid_after")
