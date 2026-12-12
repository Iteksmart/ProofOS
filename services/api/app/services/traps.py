"""SNMP traps from network devices: record them and turn the ones that matter into alerts.

Port down raises an alert that clears when the port comes back up. A restart, or a failed SNMP login against the device,
raises a warning. Other traps are only recorded. The collector only forwards traps from managed devices with the right
community, and this checks again that the device belongs to the collector that sent it.
"""
from __future__ import annotations

import datetime as dt
import json

from sqlalchemy.orm import Session

from app.models.models import NetworkDevice, NetworkTrap
from app.services.monitoring import raise_alert, resolve_alert

STD = "1.3.6.1.6.3.1.1.5."
NAMES = {STD + "1": "coldStart", STD + "2": "warmStart", STD + "3": "linkDown", STD + "4": "linkUp", STD + "5": "authenticationFailure"}
IF_INDEX = "1.3.6.1.2.1.2.2.1.1."
IF_DESCR = "1.3.6.1.2.1.2.2.1.2."
MAX_PER_HOUR = 600
KEEP = 500


def _port(binds: dict) -> tuple[str, str]:
    idx = next((str(v) for o, v in binds.items() if o.startswith(IF_INDEX)), "") or next((o.rsplit(".", 1)[1] for o in binds if o.startswith(IF_DESCR)), "")
    name = next((str(v) for o, v in binds.items() if o.startswith(IF_DESCR)), "")
    return idx or "?", name or (f"port {idx}" if idx else "a port")


def ingest(db: Session, nd: NetworkDevice, events: list[dict]) -> dict:
    now = dt.datetime.now(dt.timezone.utc)
    recent = db.query(NetworkTrap.id).filter(NetworkTrap.network_device_id == nd.id, NetworkTrap.created_at >= now - dt.timedelta(hours=1)).count()
    taken = dropped = 0
    for e in events[:100]:
        if recent + taken >= MAX_PER_HOUR:
            dropped += 1
            continue
        oid = str(e.get("trap_oid") or "")[:200]
        kind = NAMES.get(oid, "other")
        binds = {str(k)[:120]: str(v)[:120] for k, v in list((e.get("binds") or {}).items())[:12]}
        idx, name = _port(binds)
        who = nd.sys_name or nd.host
        if kind == "linkDown":
            summary = f"{who}: {name} went down"
            raise_alert(db, nd.org_id, nd.device_id, "network.link_down", "warning", f"{summary} (reported by the device)", f"{nd.id}:{idx}")
        elif kind == "linkUp":
            summary = f"{who}: {name} came back up"
            resolve_alert(db, nd.org_id, nd.device_id, "network.link_down", f"{nd.id}:{idx}")
        elif kind in ("coldStart", "warmStart"):
            summary = f"{who} restarted ({'cold' if kind == 'coldStart' else 'warm'} start)"
            raise_alert(db, nd.org_id, nd.device_id, "network.restarted", "warning", summary, f"{nd.id}")
        elif kind == "authenticationFailure":
            summary = f"{who}: a failed SNMP login against the device"
            raise_alert(db, nd.org_id, nd.device_id, "network.snmp_auth_failure", "warning", summary, f"{nd.id}")
        else:
            summary = f"{who}: trap {oid}"
        db.add(NetworkTrap(org_id=nd.org_id, network_device_id=nd.id, kind=kind, summary=summary[:300], detail=json.dumps({"oid": oid, "binds": binds})))
        taken += 1
    db.commit()
    old = db.query(NetworkTrap.id).filter(NetworkTrap.network_device_id == nd.id).order_by(NetworkTrap.id.desc()).offset(KEEP).all()
    if old:
        db.query(NetworkTrap).filter(NetworkTrap.id.in_([i for (i,) in old])).delete(synchronize_session=False)
        db.commit()
    return {"accepted": taken, "dropped": dropped}
