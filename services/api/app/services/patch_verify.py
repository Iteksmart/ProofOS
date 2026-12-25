"""What happened to a patch after the install command ran.

A zero exit code only says the installer finished. The patch is confirmed when a complete scan,
started after the install, no longer offers it.

  verification: ""                 no install recorded under this check (older records, or not installed)
                "awaiting_rescan"  installer finished, waiting for a scan
                "reboot_pending"   installer finished, the computer must restart to complete it
                "confirmed"        a later complete scan no longer offers it
                "still_offered"    a later complete scan still offers it; status becomes failed
"""
from __future__ import annotations

import datetime as dt
import logging
import re

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Device, Patch, Script, ScriptRun

log = logging.getLogger("proofos")
_REBOOT = re.compile(r"reboot required:\s*true|(reboot|restart) (is )?(required|pending)|pending (reboot|restart)|\b3010\b", re.I)
SUCCESS_NEEDS_REBOOT = 3010  # Windows Installer: succeeded, restart required
UNVERIFIED = ("awaiting_rescan", "reboot_pending")
_SYSTEM = {"actor_id": "patch-verification", "actor_type": "system"}


def record_install(patches: list[Patch], exit_code: int, output: str) -> None:
    for p in patches:
        p.verified_at = None
        if exit_code in (0, SUCCESS_NEEDS_REBOOT):
            p.status = "installed"
            p.verification = "reboot_pending" if exit_code == SUCCESS_NEEDS_REBOOT or _REBOOT.search(re.sub(r"(?i)reboot required:\s*false", "", output or "")) else "awaiting_rescan"
        else:
            p.status = "failed"
            p.verification = ""


def apply_scan(db: Session, run: ScriptRun, rows: list[dict]) -> tuple[list[dict], dict]:
    """Settle installed patches against a complete scan. Returns (rows for the normal inventory update, counts)."""
    waiting = db.query(Patch).filter(Patch.org_id == run.org_id, Patch.device_id == run.device_id,
        Patch.status == "installed", Patch.verification.in_(UNVERIFIED)).all()
    if not waiting:
        return rows, {}
    device = db.get(Device, run.device_id)
    offered = {row["name"] for row in rows}
    held: set[str] = set()
    counts = {"confirmed": 0, "still_offered": 0, "reboot_pending": 0}
    for p in waiting:
        if p.name not in offered:
            p.verification, p.verified_at = "confirmed", dt.datetime.now(dt.timezone.utc)
        elif device is not None and device.reboot_required:
            p.verification = "reboot_pending"
            held.add(p.name)  # expected until the restart; do not list it again as a new patch
        else:
            p.status, p.verification = "failed", "still_offered"
        counts[p.verification] += 1
    db.flush()  # the inventory update that follows must see patches just marked failed
    return [row for row in rows if row["name"] not in held], counts


def request_scan(db: Session, device: Device, reason: str) -> int | None:
    """Queue a scan unless one is already waiting to start. Returns the new run id."""
    from app.api.patches import queue_patch_scan
    from app.services import kill_switch

    if not device.agent_exec_enabled or kill_switch.engaged(db, device.org_id):
        return None
    queued = (db.query(ScriptRun.id).join(Script, Script.id == ScriptRun.script_id)
              .filter(ScriptRun.device_id == device.id, Script.name == "patch-scan", ScriptRun.status == "pending").first())
    if queued:
        return None
    return queue_patch_scan(db, device, {**_SYSTEM, "actor_id": f"patch-verification:{reason}"})["run_id"]


def sweep(db: Session) -> int:
    """After a restart clears the pending-reboot flag, scan to confirm the patches it was holding."""
    rows = (db.query(Patch, Device).join(Device, Device.id == Patch.device_id)
            .filter(Patch.status == "installed", Patch.verification == "reboot_pending", Device.reboot_required.is_(False))
            .limit(500).all())
    devices: dict[int, Device] = {}
    for p, device in rows:
        updated = p.updated_at if p.updated_at.tzinfo else p.updated_at.replace(tzinfo=dt.timezone.utc)
        seen = device.patch_scan_valid_after
        if seen is None:
            continue
        seen = seen if seen.tzinfo else seen.replace(tzinfo=dt.timezone.utc)
        if seen <= updated:  # no boot recorded since the install
            continue
        p.verification = "awaiting_rescan"
        devices[device.id] = device
    for device in devices.values():
        request_scan(db, device, "after-restart")
    db.commit()
    return len(devices)
