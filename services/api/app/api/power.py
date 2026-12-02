"""Remote power targets and actions (Redfish/iDRAC/iLO, Wake-on-LAN, PoE)."""
from __future__ import annotations

import ipaddress
import json
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Device, DeviceInventory, NetworkDevice, PowerTarget
from app.services import power as pw
from app.services import vault

router = APIRouter()
MAC = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")


def _writer(user):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


def _target(db: Session, user, tid: int) -> PowerTarget:
    t = db.query(PowerTarget).filter(PowerTarget.id == tid, PowerTarget.org_id == user.org_id).first()
    if t is None:
        raise HTTPException(status_code=404, detail="not found")
    return t


@router.get("")
def overview(db: Session = Depends(get_db), user=Depends(get_current_user)):
    rows = db.query(PowerTarget).filter(PowerTarget.org_id == user.org_id).order_by(PowerTarget.name).all()
    return {"targets": [pw.out(db, t) for t in rows], "actions": {k: {"label": v[0], "approval": v[1]} for k, v in pw.ACTIONS.items()}}


@router.get("/macs/{device_id}")
def macs(device_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Network card addresses the agent reported for an endpoint, for Wake-on-LAN."""
    dev = db.query(Device).filter(Device.id == device_id, Device.org_id == user.org_id).first()
    inv = db.query(DeviceInventory).filter(DeviceInventory.device_id == device_id).first() if dev else None
    nets = json.loads(inv.payload or "{}").get("networks", []) if inv else []
    found = sorted({(n.get("name", ""), n["address"].lower().replace("-", ":")) for n in nets if MAC.match(str(n.get("address", "")))
                    and not n["address"].startswith(("00:00:00", "00-00-00"))})
    return {"macs": [{"interface": i, "mac": m} for i, m in found]}


class TargetIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    method: str = Field(pattern="^(redfish|wol|poe)$")
    collector_id: int
    device_id: int | None = None
    host: str = Field(default="", max_length=255)
    username: str = Field(default="", max_length=120)
    password: str = Field(default="", max_length=200)
    mac: str = Field(default="", max_length=32)
    broadcast: str = Field(default="", max_length=64)
    network_device_id: int | None = None
    poe_index: str = Field(default="", max_length=20)
    keep_on: bool = False


def _validate(db: Session, user, p: TargetIn, existing: PowerTarget | None = None) -> None:
    col = db.query(Device).filter(Device.id == p.collector_id, Device.org_id == user.org_id).first()
    if col is None or not col.agent_version or col.device_type == "network":
        raise HTTPException(status_code=422, detail="the collector must be an endpoint running the ProofOS agent at the same site")
    if p.device_id and not db.query(Device.id).filter(Device.id == p.device_id, Device.org_id == user.org_id).first():
        raise HTTPException(status_code=422, detail="endpoint not found")
    if p.method == "redfish":
        if not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]{3,255}", p.host or ""):
            raise HTTPException(status_code=422, detail="enter the management controller's address (iDRAC, iLO…)")
        if not p.username or not (p.password or (existing and existing.secret_enc)):
            raise HTTPException(status_code=422, detail="enter the controller's username and password (a user with power rights)")
    if p.method == "wol":
        if not MAC.match(p.mac or ""):
            raise HTTPException(status_code=422, detail="enter the network card's MAC address, like 00:1a:2b:3c:4d:5e")
        if p.broadcast:
            try:
                ipaddress.IPv4Address(p.broadcast)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="broadcast must be an IPv4 address, like 192.168.1.255") from exc
    if p.method == "poe":
        nd = db.query(NetworkDevice).filter(NetworkDevice.id == p.network_device_id, NetworkDevice.org_id == user.org_id).first() if p.network_device_id else None
        if nd is None:
            raise HTTPException(status_code=422, detail="choose the switch (add it under Network devices with SNMP first)")
        if not re.fullmatch(r"\d+\.\d+", p.poe_index or ""):
            raise HTTPException(status_code=422, detail="enter the PoE port as group.port, for example 1.12 (port 12 on switch 1)")


def _apply(t: PowerTarget, p: TargetIn) -> None:
    t.name, t.method, t.collector_id, t.device_id = p.name.strip(), p.method, p.collector_id, p.device_id
    t.host, t.mac, t.broadcast = p.host.strip(), p.mac.lower().replace("-", ":"), p.broadcast
    t.network_device_id, t.poe_index, t.keep_on = (p.network_device_id if p.method == "poe" else None), p.poe_index, p.keep_on
    if p.method == "redfish" and p.password:
        t.secret_enc = vault.encrypt(json.dumps({"username": p.username, "password": p.password}))


@router.post("/targets", status_code=201)
def add_target(payload: TargetIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    _validate(db, user, payload)
    t = PowerTarget(org_id=user.org_id)
    _apply(t, payload)
    db.add(t)
    db.commit()
    emit(db, "power.target.added", {"target_id": t.id, "name": t.name, "method": t.method, "keep_on": t.keep_on}, actor_of(user),
         {"org_id": user.org_id, "device_id": t.device_id}, {"reason": "remote power"})
    if t.method != "wol":
        pw.request(db, t, "status", user.email, actor_of(user))
    return pw.out(db, t)


@router.put("/targets/{tid}")
def update_target(tid: int, payload: TargetIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    t = _target(db, user, tid)
    _validate(db, user, payload, t)
    _apply(t, payload)
    db.commit()
    emit(db, "power.target.updated", {"target_id": t.id, "keep_on": t.keep_on}, actor_of(user), {"org_id": user.org_id}, {"reason": "remote power"})
    return pw.out(db, t)


@router.delete("/targets/{tid}", status_code=204)
def delete_target(tid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    t = _target(db, user, tid)
    db.delete(t)
    db.commit()
    emit(db, "power.target.removed", {"target_id": tid}, actor_of(user), {"org_id": user.org_id}, {"reason": "remote power"})


class ActionIn(BaseModel):
    action: str = Field(pattern="^(status|on|off|force_off|restart|force_restart|cycle|restore_policy_on)$")


@router.post("/targets/{tid}/action", status_code=202)
def act(tid: int, payload: ActionIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Power on and status run at once (admins and managers); off, restart and power cycle need an approval."""
    _writer(user)
    t = _target(db, user, tid)
    try:
        a = pw.request(db, t, payload.action, user.email, actor_of(user))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"action_id": a.id, "status": a.status, "approval_id": a.approval_id,
            "note": "Waiting for approval." if a.status == "awaiting_approval" else "The collector does it within about 30 seconds."}
