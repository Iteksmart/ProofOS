"""Remote power: switch servers and devices on (and, with approval, off) through the site's collector agent.

Methods: Redfish (iDRAC, iLO, Supermicro, Lenovo XCC and other management controllers), Wake-on-LAN, and PoE
switch ports (standard POWER-ETHERNET-MIB over SNMP). Turning something ON runs straight away; anything that cuts
power (off, restart, power cycle) needs a person's approval. "Keep on" targets are checked every few minutes and
switched back on if they are found off, for example after a power cut.
"""
from __future__ import annotations

import datetime as dt
import json

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Approval, Device, NetworkDevice, PowerAction, PowerTarget
from app.services import vault
from app.services.monitoring import raise_alert, resolve_alert

ACTIONS = {
    "status": ("Check power state", False),
    "on": ("Power on", False),
    "off": ("Shut down (graceful)", True),
    "force_off": ("Power off (hard)", True),
    "restart": ("Restart (graceful)", True),
    "force_restart": ("Reset (hard)", True),
    "cycle": ("Power cycle", True),
    "restore_policy_on": ("Turn on automatically after a power cut", False),
}
METHOD_ACTIONS = {"redfish": set(ACTIONS), "wol": {"on"}, "poe": {"status", "on", "off", "cycle"}}
STATUS_EVERY = dt.timedelta(minutes=5)
KEEP_ON_GAP = dt.timedelta(minutes=15)
STUCK = dt.timedelta(minutes=10)
SYSTEM = {"actor_id": "proofos-power", "actor_type": "system"}


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def aware(t):
    return t.replace(tzinfo=dt.timezone.utc) if t is not None and t.tzinfo is None else t


def needs_approval(action: str) -> bool:
    return ACTIONS[action][1]


def request(db: Session, t: PowerTarget, action: str, who: str, actor: dict) -> PowerAction:
    """Queue an action; actions that cut power become an approval request instead."""
    if action not in METHOD_ACTIONS[t.method]:
        raise ValueError(f"{ACTIONS.get(action, (action,))[0]} is not possible with {t.method}")
    a = PowerAction(org_id=t.org_id, target_id=t.id, action=action, requested_by=who,
                    status="awaiting_approval" if needs_approval(action) else "queued")
    db.add(a)
    db.flush()
    if a.status == "awaiting_approval":
        ap = Approval(org_id=t.org_id, requester_id=who, requester_kind="user", kind="power", target_type="power_target", target_id=t.id,
                      description=f"{ACTIONS[action][0]}: {t.name}", payload=json.dumps({"power_action_id": a.id}))
        db.add(ap)
        db.flush()
        a.approval_id = ap.id
    db.commit()
    emit(db, "power.requested", {"target_id": t.id, "name": t.name, "action": action, "method": t.method, "approval_id": a.approval_id},
         actor, {"org_id": t.org_id, "device_id": t.device_id}, {"reason": "remote power"})
    return a


def approved(db: Session, approval: Approval) -> dict:
    a = db.get(PowerAction, json.loads(approval.payload or "{}").get("power_action_id"))
    if a is None or a.status != "awaiting_approval":
        return {"skipped": "power action not waiting"}
    a.status = "queued"
    db.commit()
    return {"power_action_id": a.id, "queued": True}


def denied(db: Session, approval: Approval) -> None:
    a = db.get(PowerAction, json.loads(approval.payload or "{}").get("power_action_id"))
    if a is not None and a.status == "awaiting_approval":
        a.status, a.finished_at, a.result = "denied", _now(), f"denied by {approval.decided_by or 'a person'}"
        db.commit()


def _task(db: Session, t: PowerTarget, a: PowerAction) -> dict:
    task = {"task_id": a.id, "method": t.method, "action": a.action}
    if t.method == "redfish":
        creds = json.loads(vault.decrypt(t.secret_enc)) if t.secret_enc else {}
        task.update(host=t.host, username=creds.get("username", ""), password=creds.get("password", ""))
    elif t.method == "wol":
        task.update(mac=t.mac, broadcast=t.broadcast)
    elif t.method == "poe":
        from app.services import network_devices as nds

        nd = db.get(NetworkDevice, t.network_device_id)
        task.update(host=nd.host if nd else "", port=nd.port if nd else 161, poe_index=t.poe_index, snmp=nds.credentials(nd) if nd else {})
    return task


def tasks_for(db: Session, collector: Device) -> list[dict]:
    """Queued actions for this collector, plus routine status checks and keep-on recovery."""
    now = _now()
    targets = db.query(PowerTarget).filter(PowerTarget.collector_id == collector.id).all()
    for t in targets:
        busy = db.query(PowerAction).filter(PowerAction.target_id == t.id, PowerAction.status.in_(("queued", "running"))).all()
        for b in busy:
            if b.status == "running" and now - aware(b.created_at) > STUCK:
                b.status, b.result, b.finished_at = "failed", "the collector did not report back", now
        if any(b.status in ("queued", "running") for b in busy):
            continue
        if t.method in ("redfish", "poe") and (t.last_checked_at is None or now - aware(t.last_checked_at) > STATUS_EVERY):
            db.add(PowerAction(org_id=t.org_id, target_id=t.id, action="status", requested_by="schedule", status="queued"))
    db.flush()
    out = []
    for t in targets:
        for a in db.query(PowerAction).filter(PowerAction.target_id == t.id, PowerAction.status == "queued").order_by(PowerAction.id).limit(2):
            a.status, a.created_at = "running", now
            out.append(_task(db, t, a))
    db.commit()
    return out


OFF = {"off", "disabled", "searching"}


def apply_result(db: Session, a: PowerAction, r: dict) -> PowerAction:
    t = db.get(PowerTarget, a.target_id)
    now = _now()
    a.finished_at = now
    a.status = "success" if r.get("status") == "success" else "failed"
    a.result = str(r.get("error") or r.get("detail") or "")[:400]
    key = f"power:{t.id}"
    if a.status == "success":
        t.last_state, t.last_detail, t.last_checked_at = str(r.get("power_state") or "")[:40], str(r.get("detail") or "")[:300], now
        if t.keep_on and t.last_state in OFF and a.action == "status":
            recent = db.query(PowerAction.id).filter(PowerAction.target_id == t.id, PowerAction.action == "on", PowerAction.requested_by == "keep-on",
                                                     PowerAction.created_at >= now - KEEP_ON_GAP).first()
            if not recent:  # found off: switch it back on (at most every 15 minutes)
                db.add(PowerAction(org_id=t.org_id, target_id=t.id, action="on", requested_by="keep-on", status="queued"))
                raise_alert(db, t.org_id, t.device_id, "power.off", "critical", f"{t.name} was found off; ProofOS is switching it back on.", key)
        elif t.last_state not in OFF:
            resolve_alert(db, t.org_id, t.device_id, "power.off", key)
    elif a.action != "status":
        raise_alert(db, t.org_id, t.device_id, "power.failed", "warning", f"{ACTIONS[a.action][0]} for {t.name} failed: {a.result}", f"powerfail:{t.id}")
    db.commit()
    if a.action != "status" or a.status == "failed":
        emit(db, f"power.{a.status}", {"target_id": t.id, "name": t.name, "action": a.action, "state": t.last_state, "result": a.result},
             SYSTEM, {"org_id": t.org_id, "device_id": t.device_id}, {"reason": "collector result"})
    return a


def out(db: Session, t: PowerTarget) -> dict:
    names = {d.id: d.hostname for d in db.query(Device.id, Device.hostname).filter(Device.id.in_([x for x in (t.collector_id, t.device_id) if x]))}
    recent = db.query(PowerAction).filter(PowerAction.target_id == t.id, PowerAction.action != "status").order_by(PowerAction.id.desc()).limit(5).all()
    return {"id": t.id, "name": t.name, "method": t.method, "collector": names.get(t.collector_id, ""), "collector_id": t.collector_id,
            "device_id": t.device_id, "device": names.get(t.device_id, ""), "host": t.host, "mac": t.mac, "poe_index": t.poe_index,
            "network_device_id": t.network_device_id, "keep_on": t.keep_on, "state": t.last_state, "detail": t.last_detail,
            "checked": aware(t.last_checked_at), "actions": sorted(METHOD_ACTIONS[t.method], key=list(ACTIONS).index),
            "recent": [{"id": a.id, "action": a.action, "label": ACTIONS[a.action][0], "status": a.status, "result": a.result, "by": a.requested_by,
                        "at": aware(a.created_at)} for a in recent]}
