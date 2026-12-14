from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.models import (
    Alert,
    BackupRun,
    Device,
    Patch,
    SecurityIncident,
)


def summary(db: Session, org_id: int, now: datetime | None = None) -> dict[str, Any]:
    if now is None:
        ref = datetime.now(timezone.utc)
    else:
        ref = now
    cutoff = ref - timedelta(days=7)

    devices = db.execute(
        select(Device).where(Device.org_id == org_id).order_by(Device.hostname)
    ).scalars().all()

    device_ids = [d.id for d in devices]

    pending_patch_devices: set[int] = set()
    critical_alert_devices: set[int] = set()
    high_incident_devices: set[int] = set()

    if device_ids:
        pending_patch_devices = set(
            db.execute(
                select(Patch.device_id).where(
                    Patch.org_id == org_id,
                    Patch.device_id.in_(device_ids),
                    Patch.status == "pending",
                )
            ).scalars().all()
        )
        critical_alert_devices = set(
            db.execute(
                select(Alert.device_id).where(
                    Alert.org_id == org_id,
                    Alert.device_id.in_(device_ids),
                    Alert.severity == "critical",
                    Alert.acked.is_(False),
                )
            ).scalars().all()
        )
        high_incident_devices = set(
            db.execute(
                select(SecurityIncident.device_id).where(
                    SecurityIncident.org_id == org_id,
                    SecurityIncident.device_id.in_(device_ids),
                    SecurityIncident.severity == "high",
                    SecurityIncident.status != "closed",
                )
            ).scalars().all()
        )

    updates_installed = db.execute(
        select(func.count(Patch.id)).where(
            Patch.org_id == org_id,
            Patch.status == "installed",
        )
    ).scalar() or 0

    updates_waiting = db.execute(
        select(func.count(Patch.id)).where(
            Patch.org_id == org_id,
            Patch.status.in_(["pending", "deploying"]),
        )
    ).scalar() or 0

    threats_noticed = db.execute(
        select(func.count(SecurityIncident.id)).where(
            SecurityIncident.org_id == org_id,
            SecurityIncident.created_at >= cutoff,
        )
    ).scalar() or 0

    backups_ok = db.execute(
        select(func.count(BackupRun.id)).where(
            BackupRun.org_id == org_id,
            BackupRun.status == "success",
            BackupRun.finished_at >= cutoff,
        )
    ).scalar() or 0

    backups_failed = db.execute(
        select(func.count(BackupRun.id)).where(
            BackupRun.org_id == org_id,
            BackupRun.status == "failed",
            BackupRun.finished_at >= cutoff,
        )
    ).scalar() or 0

    alerts_open = db.execute(
        select(func.count(Alert.id)).where(
            Alert.org_id == org_id,
            Alert.acked.is_(False),
        )
    ).scalar() or 0

    rank = {"good": 1, "warn": 2, "bad": 3}
    totals = {"devices": len(devices), "good": 0, "warn": 0, "bad": 0}
    people_map: dict[str, dict[str, Any]] = {}

    for d in devices:
        reasons: list[str] = []
        is_bad = False
        is_warn = False

        if d.id in high_incident_devices:
            reasons.append("An open high-severity security incident needs attention")
            is_bad = True
        if d.id in critical_alert_devices:
            reasons.append("An unacknowledged critical alert needs attention")
            is_bad = True
        if not d.agent_version:
            reasons.append("Security agent is not installed yet")
            is_warn = True
        if d.status != "online":
            reasons.append("Device is not online")
            is_warn = True
        if d.id in pending_patch_devices:
            reasons.append("Has pending updates")
            is_warn = True
        if d.reboot_required:
            reasons.append("Needs a restart")
            is_warn = True

        status = "bad" if is_bad else ("warn" if is_warn else "good")
        totals[status] += 1

        person = getattr(d, "person", "") or "Household"
        entry = people_map.get(person)
        if entry is None:
            entry = {"name": person, "status": "good", "devices": []}
            people_map[person] = entry
        entry["devices"].append(
            {
                "id": d.id,
                "name": d.hostname,
                "status": status,
                "installed": bool(d.agent_version), "os": d.os, "reasons": reasons,
            }
        )
        if rank[status] > rank[entry["status"]]:
            entry["status"] = status

    people = sorted(people_map.values(), key=lambda p: p["name"])

    digest = {
        "days": 7,
        "updates_installed": int(updates_installed),
        "updates_waiting": int(updates_waiting),
        "threats_noticed": int(threats_noticed),
        "backups_ok": int(backups_ok),
        "backups_failed": int(backups_failed),
        "alerts_open": int(alerts_open),
    }

    return {"people": people, "digest": digest, "totals": totals}
