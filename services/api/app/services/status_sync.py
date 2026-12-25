"""Device alive/status sync — derives online/stale/offline from heartbeat recency.

On transition to stale/offline it creates an alert (deduped) and fires the
configured notification channels (Slack / email / webhook). A maintenance window holds the
alert back; a computer still silent when the window ends is alerted then.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy.orm import Session

from app.core.pubsub import publish
from app.models.models import Alert, AlertMute, Device, DeviceMetric
from app.services import automation_engine, monitoring
from app.services.notifier import send_alert

ONLINE_AFTER_S = 180   # heartbeat within 3 min → online
STALE_AFTER_S = 600    # heartbeat within 10 min → stale


def _desired_status(dev: Device, now: dt.datetime) -> str:
    last = dev.last_seen
    if last is None:
        return "unknown"
    try:
        age = (now - last).total_seconds()
    except TypeError:
        age = (now.replace(tzinfo=None) - last).total_seconds()
    if age > STALE_AFTER_S:
        return "offline"
    if age > ONLINE_AFTER_S:
        return "stale"
    return "online"


def effective_status(dev: Device, now: dt.datetime | None = None) -> str:
    if dev.status in {"maintenance", "retired"}:
        return dev.status
    if not dev.agent_version:
        if dev.cloud_provider or dev.device_type == "network":
            return dev.status or "unknown"  # provider / collector observations, not agent heartbeats
        return "awaiting_agent"
    return _desired_status(dev, now or dt.datetime.now(dt.timezone.utc))


def _utc(t: dt.datetime) -> dt.datetime:
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _held_back(db: Session, dev: Device, kind: str, now: dt.datetime) -> bool:
    """True when this silence started under a maintenance window that has now ended and nobody was ever told."""
    if dev.last_seen is None:
        return False
    last = _utc(dev.last_seen)
    ended = any(last <= _utc(m.ends_at) < now and monitoring.covers(m, dev.id, kind)
                for m in db.query(AlertMute).filter(AlertMute.org_id == dev.org_id).all())
    if not ended:
        return False
    return db.query(Alert.id).filter(Alert.org_id == dev.org_id, Alert.device_id == dev.id, Alert.kind == kind,
                                     Alert.created_at >= last).first() is None


def sync_device_statuses(db: Session, org_id: int | None = None) -> dict:
    """Mark stale/offline devices and raise alerts + notifications. Returns counts."""
    q = db.query(Device)
    if org_id is not None:
        q = q.filter(Device.org_id == org_id)
    devices = q.all()
    now = dt.datetime.now(dt.timezone.utc)

    changed = 0
    new_alerts: list[Alert] = []
    went_offline: list[Device] = []
    # Only consider devices that have heartbeated at least once (agent enrolled). One query, not one per device.
    reporting = {i for (i,) in db.query(DeviceMetric.device_id).filter(DeviceMetric.device_id.in_([d.id for d in devices])).distinct().all()} if devices else set()
    for dev in devices:
        if not dev.agent_version and (dev.cloud_provider or dev.device_type == "network"):
            continue
        if dev.id not in reporting and not dev.agent_version:
            if dev.status not in {"maintenance", "retired", "awaiting_agent"}:
                dev.status = "awaiting_agent"
                changed += 1
            continue
        if dev.status in {"maintenance", "retired"}:
            continue
        desired = _desired_status(dev, now)
        if desired == "online":
            db.query(Alert).filter(Alert.org_id == dev.org_id, Alert.device_id == dev.id,
                Alert.kind.in_(["device_stale", "device_offline"]), Alert.acked.is_(False)).update({"acked": True}, synchronize_session=False)
            if dev.status != "online":
                automation_engine.device_came_back(db, dev.org_id, dev.id)
        moved = desired != dev.status
        if not moved and not (desired in {"stale", "offline"} and _held_back(db, dev, f"device_{desired}", now)):
            continue
        dev.status = desired
        changed += moved
        if desired in {"stale", "offline"}:
            exists = (
                db.query(Alert.id)
                .filter(Alert.org_id == dev.org_id, Alert.device_id == dev.id, Alert.kind == f"device_{desired}", Alert.acked.is_(False))
                .first()
            )
            mute = None if exists else monitoring.active_mute(db, dev.org_id, dev.id, f"device_{desired}")
            if mute is not None:
                mute.suppressed += moved
            elif not exists:
                severity = "critical" if desired == "offline" else "warning"
                alert = Alert(org_id=dev.org_id, device_id=dev.id, kind=f"device_{desired}", severity=severity, message=f"{dev.hostname} is {desired}")
                db.add(alert)
                new_alerts.append(alert)
            if desired == "offline" and mute is None:
                went_offline.append(dev)
        publish({"type": "device", "device_id": dev.id, "hostname": dev.hostname, "status": dev.status, "org_id": dev.org_id})

    db.commit()
    for alert in new_alerts:
        db.refresh(alert)
        send_alert({"id": alert.id, "org_id": alert.org_id, "device_id": alert.device_id, "kind": alert.kind, "severity": alert.severity, "message": alert.message}, db)
    for dev in went_offline:
        automation_engine.device_went_offline(db, dev)

    return {"changed": changed, "alerts": len(new_alerts)}
