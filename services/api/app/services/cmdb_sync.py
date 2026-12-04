"""Maintain discovered endpoint CIs without overwriting manually maintained items."""
import json

from app.models.models import ConfigurationItem, Device, DeviceInventory
from app.services.status_sync import effective_status


def retire(db, dev):
    for row in db.query(ConfigurationItem).filter(ConfigurationItem.org_id == dev.org_id).all():
        try:
            attrs = json.loads(row.attributes or "{}")
        except (ValueError, TypeError):
            continue
        if isinstance(attrs, dict) and attrs.get("source") == "proofos_device" and attrs.get("device_id") == dev.id:
            row.status = "retired"


def sync(db, org_id, device_id=None):
    device_query = db.query(Device).filter(Device.org_id == org_id)
    if device_id is not None:
        device_query = device_query.filter(Device.id == device_id)
    # Serialize CI discovery for each endpoint across enrollment, inventory, and manual sync.
    devices = device_query.order_by(Device.id).with_for_update().all()
    if not devices:
        return {"created": 0, "updated": 0}
    rows = db.query(ConfigurationItem).filter(ConfigurationItem.org_id == org_id).all()
    discovered = {}
    for row in rows:
        try:
            attrs = json.loads(row.attributes or "{}")
        except (ValueError, TypeError):
            continue
        if isinstance(attrs, dict) and attrs.get("source") == "proofos_device":
            discovered[attrs.get("device_id")] = row
    inventory_query = db.query(DeviceInventory).filter(DeviceInventory.org_id == org_id)
    if device_id is not None:
        inventory_query = inventory_query.filter(DeviceInventory.device_id == device_id)
    snapshots = {s.device_id: s for s in inventory_query.all()}
    created = updated = 0
    for dev in devices:
        state = effective_status(dev)
        status = {"online": "operational", "stale": "degraded", "offline": "offline", "retired": "retired"}.get(state, "unknown")
        snap = snapshots.get(dev.id)
        inventory = json.loads(snap.payload or "{}") if snap else {}
        attrs = json.dumps({"source": "proofos_device", "device_id": dev.id, "os": dev.os, "ip": dev.ip,
            "agent_version": dev.agent_version, "hardware": inventory.get("hardware", {}),
            "software_count": len(inventory.get("software", [])), "inventory_collected_at": str(snap.collected_at) if snap else None}, sort_keys=True)
        row = discovered.get(dev.id)
        if row is None:
            row = ConfigurationItem(org_id=org_id, name=dev.hostname, ci_type="server" if dev.device_type == "server" else "other",
                status=status, description="Automatically discovered from a registered ProofOS endpoint.", attributes=attrs)
            db.add(row)
            created += 1
        elif (row.name, row.status, row.attributes) != (dev.hostname, status, attrs):
            row.name, row.status, row.attributes = dev.hostname, status, attrs
            updated += 1
    db.flush()
    return {"created": created, "updated": updated}


def backfill(db):
    """Reconcile existing endpoint CIs once per scheduler startup, including inactive agents."""
    org_ids = db.query(Device.org_id).distinct().order_by(Device.org_id).all()
    for org_id, in org_ids:
        sync(db, org_id)
        db.commit()
