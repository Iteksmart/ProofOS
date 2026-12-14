"""Parent mode: at bedtime a child's computer is told to shut down, with five minutes' warning."""
from __future__ import annotations

import datetime as dt

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Device, Org, Script, ScriptRun
from app.services import kill_switch

SCRIPT = "home-bedtime"
REPEAT = dt.timedelta(minutes=30)  # switched back on during bedtime: told again


def command(os_name: str) -> str:
    if "windows" in (os_name or "").lower():
        return 'shutdown /s /t 300 /c "ProofOS bedtime: this computer shuts down in 5 minutes. Save your work."'
    return 'shutdown -h +5 "ProofOS bedtime: save your work"'  # the agent runs as root


def in_window(start: int, end: int, hour: int) -> bool:
    if start < 0 or end < 0 or start == end:
        return False
    return start <= hour < end if start < end else hour >= start or hour < end


def _aware(value):
    return value if value is None or value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def sweep(db: Session, now: dt.datetime | None = None) -> int:
    now = now or dt.datetime.now(dt.timezone.utc)
    if kill_switch.engaged(db):
        return 0
    queued = 0
    rows = db.query(Device, Org).join(Org, Org.id == Device.org_id).filter(
        Org.kind == "home", Device.bedtime_start >= 0, Device.status == "online", Device.agent_exec_enabled.is_(True)).all()
    for device, org in rows:
        local = now + dt.timedelta(minutes=org.utc_offset_minutes)
        if not in_window(device.bedtime_start, device.bedtime_end, local.hour):
            continue
        for stamp in (_aware(device.bedtime_sent_at), ):
            if stamp and now - stamp < REPEAT:
                break
        else:
            snooze = _aware(device.bedtime_snooze_until)
            if snooze and snooze > now:
                continue
            script = Script(org_id=org.id, name=SCRIPT, body=command(device.os), version="1.0.0")
            db.add(script)
            db.flush()
            db.add(ScriptRun(org_id=org.id, device_id=device.id, script_id=script.id, status="pending"))
            device.bedtime_sent_at = now
            db.commit()
            emit(db, "home.bedtime.shutdown", {"device_id": device.id}, {"actor_id": "home", "actor_type": "system"},
                 {"org_id": org.id, "device_id": device.id}, {"reason": "bedtime set by the household admin"})
            queued += 1
    return queued
