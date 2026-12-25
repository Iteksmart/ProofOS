"""Home: one computer scans the home network once a day; anything not seen before raises an alert."""
from __future__ import annotations

import datetime as dt
import ipaddress
import json

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Alert, Device, Org, Script, ScriptRun
from app.services import discovery, kill_switch, monitoring

MAX_KNOWN = 1000


def _aware(value):
    return value if value is None or value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def _queue_scan(db: Session, org: Org) -> bool:
    for device in db.query(Device).filter(Device.org_id == org.id, Device.status == "online", Device.agent_exec_enabled.is_(True)).all():
        try:
            network = ipaddress.ip_network(f"{device.ip}/24", strict=False)
            body = discovery.sweep_command(str(network))  # refuses anything that is not a private network
        except ValueError:
            continue
        script = Script(org_id=org.id, name=discovery.SWEEP_SCRIPT, body=body, version="1.0.0")
        db.add(script)
        db.flush()
        db.add(ScriptRun(org_id=org.id, device_id=device.id, script_id=script.id, status="pending"))
        emit(db, "home.network.scan", {"device_id": device.id}, {"actor_id": "home", "actor_type": "system"},
             {"org_id": org.id, "device_id": device.id}, {"reason": "daily Wi-Fi watch"})
        return True
    return False


def check(db: Session, org: Org) -> int:
    """Compare the newest finished scan with what has been seen before. The first scan only learns."""
    run = db.query(ScriptRun).join(Script, Script.id == ScriptRun.script_id).filter(
        ScriptRun.org_id == org.id, Script.name == discovery.SWEEP_SCRIPT, ScriptRun.status == "completed").order_by(ScriptRun.id.desc()).first()
    if not run:
        return 0
    found = {(row.get("mac") or row["ip"]).lower(): row for row in discovery.parse_sweep(run.output or "")}
    if not found:
        return 0
    known = json.loads(org.known_hosts or "[]")
    new = [key for key in found if key not in set(known)]
    if not new:
        return 0
    if known:
        for key in new[:10]:
            row = found[key]
            fp = f"newdev:{key}"[:64]
            message = f"A new device joined your network: {row.get('hostname') or row['ip']} ({row['ip']}). If you do not recognise it, check your Wi-Fi password."
            if not monitoring.held_back(db, org.id, None, "home.new_device", "warning", message, fp):
                db.add(Alert(org_id=org.id, kind="home.new_device", severity="warning", fingerprint=fp, message=message))
    org.known_hosts = json.dumps((known + new)[-MAX_KNOWN:])
    db.commit()
    return len(new) if known else 0


def sweep(db: Session, now: dt.datetime | None = None) -> None:
    now = now or dt.datetime.now(dt.timezone.utc)
    for org in db.query(Org).filter(Org.kind == "home", Org.watch_network.is_(True)).all():
        check(db, org)
        last = _aware(org.network_scanned_at)
        if (last is None or now - last >= dt.timedelta(days=1)) and not kill_switch.engaged(db, org.id) and _queue_scan(db, org):
            org.network_scanned_at = now
            db.commit()
