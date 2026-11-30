"""Endpoint security posture: evaluate agent-reported facts against required checks and enforce on enclaves.

Checks (status pass | fail | unknown | not_applicable):
  disk_encryption  BitLocker / FileVault / LUKS on the system volume            required
  firewall         host firewall enabled on every profile                       required
  antivirus        real-time protection (Windows: Defender or registered AV,     required where applicable
                   macOS: Gatekeeper)
  os_updates       no pending critical or important patches                     required
  reboot           no reboot pending to finish updates                          advisory
  agent_current    agent at the latest published version                        advisory
  check_in         heartbeat within the last 24 hours                           advisory

A device is compliant when no required check fails. Unknown is not a failure, so a device is not punished
for facts the agent cannot read, but the score shows what is unproven. Secure workspaces (enclaves) on a
non-compliant device are suspended automatically and resumed when it is compliant again.
"""
from __future__ import annotations

import datetime as dt
import json

from sqlalchemy.orm import Session

from app.models.models import Device, DeviceInventory, DevicePosture, EnclaveEvent, Patch, SecureEnclave

REQUIRED = ("disk_encryption", "firewall", "antivirus", "os_updates")
LABELS = {
    "disk_encryption": "Disk encryption", "firewall": "Firewall", "antivirus": "Antivirus / platform protection",
    "os_updates": "Critical updates installed", "reboot": "No pending reboot", "agent_current": "Agent up to date",
    "check_in": "Checked in within 24 h",
}
ENFORCEMENT_SOURCE = "posture-enforcement"


def _version(v: str) -> tuple[int, ...]:
    try:
        return tuple(int(p) for p in (v or "").split("."))
    except ValueError:
        return ()


def _fact(value) -> str:
    return {"on": "pass", "off": "fail", "not_applicable": "not_applicable"}.get(str(value or "unknown"), "unknown")


def evaluate(db: Session, device: Device) -> DevicePosture:
    from app.services import agent_jobs

    snap = db.query(DeviceInventory).filter(DeviceInventory.device_id == device.id).first()
    facts = json.loads(snap.payload or "{}").get("posture", {}) if snap else {}
    now = dt.datetime.now(dt.timezone.utc)
    pending = db.query(Patch).filter(Patch.device_id == device.id, Patch.status.in_(["pending", "approved", "failed"]),
                                     Patch.severity.in_(["critical", "important"])).count()
    release = agent_jobs.release()
    seen = device.last_seen if device.last_seen is None or device.last_seen.tzinfo else device.last_seen.replace(tzinfo=dt.timezone.utc)
    statuses = {
        "disk_encryption": _fact(facts.get("disk_encryption")),
        "firewall": _fact(facts.get("firewall")),
        "antivirus": _fact(facts.get("antivirus")),
        "os_updates": "fail" if pending else ("pass" if snap else "unknown"),
        "reboot": "unknown" if device.reboot_required is None else ("fail" if device.reboot_required else "pass"),
        "agent_current": "unknown" if not (device.agent_version and release) else
            ("pass" if _version(device.agent_version) >= _version(release["version"]) else "fail"),
        "check_in": "unknown" if seen is None else ("pass" if now - seen < dt.timedelta(hours=24) else "fail"),
    }
    details = {"os_updates": f"{pending} critical/important patch(es) outstanding" if pending else "",
               "antivirus": str(facts.get("antivirus_products") or ""),
               "agent_current": f"agent {device.agent_version or '?'} / latest {release['version'] if release else '?'}"}
    results = [{"check": k, "label": LABELS[k], "status": v, "required": k in REQUIRED, "detail": details.get(k, "")}
               for k, v in statuses.items()]
    applicable = [r for r in results if r["status"] in ("pass", "fail", "unknown")]
    passed = sum(r["status"] == "pass" for r in applicable)
    score = round(100 * passed / len(applicable)) if applicable else 0
    compliant = not any(r["required"] and r["status"] == "fail" for r in results)

    row = db.query(DevicePosture).filter(DevicePosture.device_id == device.id).first()
    previously = row.compliant if row else None
    if row is None:
        row = DevicePosture(org_id=device.org_id, device_id=device.id)
        db.add(row)
    row.facts, row.results, row.score, row.compliant, row.evaluated_at = json.dumps(facts), json.dumps(results), score, compliant, now
    db.flush()
    _enforce(db, device, compliant, [r["label"] for r in results if r["required"] and r["status"] == "fail"])
    db.commit()
    if previously is not None and previously != compliant:
        from app.core.proof import emit

        emit(db, "device.posture.changed", {"device_id": device.id, "compliant": compliant, "score": score,
             "failing": [r["check"] for r in results if r["status"] == "fail"]},
             {"actor_id": "system:posture", "actor_type": "system"}, {"org_id": device.org_id, "device_id": device.id},
             {"reason": "endpoint security posture"})
    return row


def _enforce(db: Session, device: Device, compliant: bool, failing: list[str]) -> None:
    """Suspend active enclaves on non-compliant devices; resume those this policy suspended once compliant."""
    from app.core.proof import emit

    enclaves = db.query(SecureEnclave).filter(SecureEnclave.device_id == device.id).all()
    for e in enclaves:
        last = db.query(EnclaveEvent).filter(EnclaveEvent.enclave_id == e.id).order_by(EnclaveEvent.id.desc()).first()
        suspended_by_policy = last is not None and last.source == ENFORCEMENT_SOURCE and last.kind == "posture_suspended"
        if not compliant and e.status == "active":
            e.status = "suspended"
            db.add(EnclaveEvent(org_id=e.org_id, enclave_id=e.id, device_id=device.id, kind="posture_suspended", severity="critical",
                                detail="Suspended: device failed required posture checks: " + ", ".join(failing), source=ENFORCEMENT_SOURCE))
            db.flush()
            emit(db, "enclave.suspended", {"enclave_id": e.id, "failing": failing}, {"actor_id": "system:posture", "actor_type": "system"},
                 {"org_id": e.org_id, "device_id": device.id}, {"reason": "conditional access: device not compliant"})
        elif compliant and e.status == "suspended" and suspended_by_policy:
            e.status = "active"
            db.add(EnclaveEvent(org_id=e.org_id, enclave_id=e.id, device_id=device.id, kind="posture_resumed", severity="info",
                                detail="Resumed: device meets all required posture checks", source=ENFORCEMENT_SOURCE))
            db.flush()
            emit(db, "enclave.active", {"enclave_id": e.id}, {"actor_id": "system:posture", "actor_type": "system"},
                 {"org_id": e.org_id, "device_id": device.id}, {"reason": "conditional access: device compliant again"})


def out(row: DevicePosture | None, device: Device) -> dict:
    if row is None:
        return {"device_id": device.id, "hostname": device.hostname, "evaluated": False, "compliant": None, "score": None, "checks": []}
    return {"device_id": device.id, "hostname": device.hostname, "evaluated": True, "compliant": row.compliant, "score": row.score,
            "checks": json.loads(row.results or "[]"), "facts": json.loads(row.facts or "{}"), "evaluated_at": row.evaluated_at}
