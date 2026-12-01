"""Agentless network devices: switches, routers, firewalls, printers and access points, polled by a collector agent."""
from __future__ import annotations

import ipaddress
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Device, NetworkDevice, Script, ScriptRun
from app.services import discovery, network_devices as nds

router = APIRouter()
HOST = re.compile(r"^[A-Za-z0-9.\-:_]{1,255}$")


def _writer(user):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


def _collector(db: Session, user, collector_id: int) -> Device:
    c = db.query(Device).filter(Device.id == collector_id, Device.org_id == user.org_id).first()
    if c is None or c.device_type == "network" or not c.agent_version:
        raise HTTPException(status_code=422, detail="choose an endpoint that runs the ProofOS agent on the same network as the device")
    return c


def _own(db: Session, user, nd_id: int) -> NetworkDevice:
    nd = db.query(NetworkDevice).filter(NetworkDevice.id == nd_id, NetworkDevice.org_id == user.org_id).first()
    if nd is None:
        raise HTTPException(status_code=404, detail="network device not found")
    return nd


class SnmpIn(BaseModel):
    version: str = Field(default="2c", pattern="^(none|2c|3)$")
    community: str = Field(default="", max_length=120)
    user: str = Field(default="", max_length=120)
    auth_protocol: str = Field(default="SHA256", pattern="^(SHA|SHA256)$")
    auth_password: str = Field(default="", max_length=200)
    priv_protocol: str = Field(default="AES", pattern="^(AES|none)$")
    priv_password: str = Field(default="", max_length=200)


class HostIn(BaseModel):
    host: str = Field(min_length=1, max_length=255)
    name: str = Field(default="", max_length=255)


class AddIn(BaseModel):
    collector_id: int
    devices: list[HostIn] = Field(min_length=1, max_length=200)
    port: int = Field(default=161, ge=1, le=65535)
    snmp: SnmpIn = Field(default_factory=SnmpIn)
    poll_interval_s: int = Field(default=300, ge=60, le=86400)


@router.get("")
def list_network_devices(db: Session = Depends(get_db), user=Depends(get_current_user)):
    rows = db.query(NetworkDevice).filter(NetworkDevice.org_id == user.org_id).order_by(NetworkDevice.id).all()
    collectors = db.query(Device).filter(Device.org_id == user.org_id, Device.device_type != "network", Device.agent_version.isnot(None),
                                         Device.agent_version != "").all()
    return {"devices": [nds.out(db, nd) for nd in rows],
            "collectors": [{"id": c.id, "hostname": c.hostname, "os": c.os, "online": c.status == "online"} for c in collectors]}


@router.get("/discovered")
def discovered(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Hosts found by recent network scans that are not managed yet, with the agent that found them."""
    managed = {nd.host for nd in db.query(NetworkDevice).filter(NetworkDevice.org_id == user.org_id).all()}
    managed |= {d.ip for d in db.query(Device).filter(Device.org_id == user.org_id).all() if d.ip}
    runs = db.query(ScriptRun).join(Script, Script.id == ScriptRun.script_id).filter(
        ScriptRun.org_id == user.org_id, Script.name == discovery.SWEEP_SCRIPT, ScriptRun.status == "completed").order_by(ScriptRun.id.desc()).limit(20).all()
    hosts = {d.id: d.hostname for d in db.query(Device).filter(Device.org_id == user.org_id).all()}
    seen = {}
    for r in runs:
        for row in discovery.parse_sweep(r.output or ""):
            if row["ip"] not in managed and row["ip"] not in seen:
                seen[row["ip"]] = {**row, "collector_id": r.device_id, "collector": hosts.get(r.device_id, "?"),
                                   "suggested": row["kind"] in {"printer", "web device", "unknown"} or 161 in row["open_ports"] or 22 in row["open_ports"]}
    return {"hosts": sorted(seen.values(), key=lambda x: tuple(int(p) for p in x["ip"].split(".")) if "." in x["ip"] else (0,))}


@router.post("", status_code=201)
def add(payload: AddIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Add one or many network devices, polled by the chosen collector. Each counts as an endpoint."""
    from app.services.plans import require_endpoint_capacity

    _writer(user)
    collector = _collector(db, user, payload.collector_id)
    for h in payload.devices:
        if not HOST.fullmatch(h.host.strip()):
            raise HTTPException(status_code=422, detail=f"{h.host!r} is not a valid address or host name")
        try:
            if ipaddress.ip_address(h.host.strip()).is_loopback:
                raise HTTPException(status_code=422, detail="a loopback address cannot be polled by a collector")
        except ValueError:
            pass  # a host name
    require_endpoint_capacity(db, user.org_id, adding=len(payload.devices))
    created = []
    for h in payload.devices:
        host = h.host.strip()
        dev = Device(org_id=user.org_id, hostname=(h.name.strip() or host)[:255], os="network device", ip=host[:50] if re.fullmatch(r"[0-9a-fA-F.:]+", host) else "",
                     device_type="network", status="unknown")
        db.add(dev)
        db.flush()
        nd = NetworkDevice(org_id=user.org_id, device_id=dev.id, collector_id=collector.id, host=host, port=payload.port,
                           poll_interval_s=payload.poll_interval_s)
        try:
            nds.set_credentials(nd, payload.snmp.model_dump())
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        db.add(nd)
        db.flush()
        created.append(nd)
    db.commit()
    emit(db, "network.devices.added", {"hosts": [n.host for n in created], "collector_id": collector.id, "snmp_version": payload.snmp.version},
         actor_of(user), {"org_id": user.org_id}, {"reason": "agentless network monitoring"})
    return {"added": [nds.out(db, n) for n in created]}


@router.get("/{nd_id}")
def detail(nd_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return nds.out(db, _own(db, user, nd_id), detail=True)


class UpdateIn(BaseModel):
    snmp: SnmpIn | None = None
    collector_id: int | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    poll_interval_s: int | None = Field(default=None, ge=60, le=86400)
    name: str | None = Field(default=None, max_length=255)


@router.put("/{nd_id}")
def update(nd_id: int, payload: UpdateIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    nd = _own(db, user, nd_id)
    if payload.snmp is not None:
        try:
            nds.set_credentials(nd, payload.snmp.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if payload.collector_id is not None:
        nd.collector_id = _collector(db, user, payload.collector_id).id
    if payload.port is not None:
        nd.port = payload.port
    if payload.poll_interval_s is not None:
        nd.poll_interval_s = payload.poll_interval_s
    if payload.name:
        db.get(Device, nd.device_id).hostname = payload.name[:255]
    nd.next_poll_at = None  # poll again soon with the new settings
    db.commit()
    emit(db, "network.device.updated", {"network_device_id": nd.id, "changed": [k for k, v in payload.model_dump().items() if v is not None]},
         actor_of(user), {"org_id": user.org_id, "device_id": nd.device_id}, {"reason": "settings changed"})
    return nds.out(db, nd, detail=True)


@router.post("/{nd_id}/poll-now")
def poll_now(nd_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    nd = _own(db, user, nd_id)
    nd.next_poll_at = None
    db.commit()
    return {"queued": True, "note": "The collector polls it within about 30 seconds."}


@router.delete("/{nd_id}", status_code=204)
def remove(nd_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    nd = _own(db, user, nd_id)
    dev = db.get(Device, nd.device_id)
    host = nd.host
    db.delete(nd)
    db.flush()
    if dev:
        dev.status, dev.device_type = "retired", "network"
    db.commit()
    emit(db, "network.device.removed", {"host": host}, actor_of(user), {"org_id": user.org_id}, {"reason": "no longer monitored"})
