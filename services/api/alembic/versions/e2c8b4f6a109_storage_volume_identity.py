"""Link storage samples to backing volumes while keeping original mount readings.

Revision ID: e2c8b4f6a109
Revises: b8f1c3d5e7a9
"""
import hashlib
import json
import re

import sqlalchemy as sa
from alembic import op

revision = "e2c8b4f6a109"
down_revision = "b8f1c3d5e7a9"
branch_labels = None
depends_on = None


def _backfill(connection) -> None:
    # The latest raw snapshot is the only historical mapping available. Preserve
    # unmatched readings and never assign a mountpoint with conflicting identities.
    for snapshot in connection.execute(sa.text("SELECT device_id, payload FROM device_inventory")):
        identities = {}
        for disk in json.loads(snapshot.payload or "{}").get("disks") or []:
            device, mount = disk.get("device") or "", disk.get("mountpoint") or ""
            if not device or not mount:
                continue
            if device.startswith("/dev/") and (disk.get("filesystem") or "").lower() == "btrfs":
                device = re.sub(r"\[/[^\]]*\]$", "", device)
            uuid = (disk.get("fs_uuid") or "").strip() or None
            key = hashlib.sha256(json.dumps(["device", device, uuid]).encode()).hexdigest()
            identities.setdefault(mount, set()).add(key)
        matches = [{"device_id": snapshot.device_id, "mountpoint": mount, "key": next(iter(keys))}
                   for mount, keys in identities.items() if len(keys) == 1]
        if matches:
            connection.execute(sa.text(
                "UPDATE storage_samples SET volume_key = :key "
                "WHERE device_id = :device_id AND mountpoint = :mountpoint AND volume_key IS NULL"
            ), matches)


def upgrade() -> None:
    op.add_column("storage_samples", sa.Column("volume_key", sa.String(64), nullable=True))
    if not op.get_context().as_sql:
        _backfill(op.get_bind())
    op.create_index("ix_storage_samples_device_volume_at", "storage_samples", ["device_id", "volume_key", "at"])


def downgrade() -> None:
    op.drop_index("ix_storage_samples_device_volume_at", table_name="storage_samples")
    with op.batch_alter_table("storage_samples") as batch:
        batch.drop_column("volume_key")
