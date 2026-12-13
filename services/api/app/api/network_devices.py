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
from app.services import netconfig, vault
from app.models.models import Device, NetworkConfig, NetworkDevice, Script, ScriptRun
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


@router.get("/topology")
def topology(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Network map from LLDP: which device and port is connected to which."""
    return netconfig.topology(db, user.org_id)


@router.get("/ssh-key")
def ssh_key(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """The workspace's public SSH key for configuration backups, and how to authorise it on each platform."""
    k = netconfig.ensure_key(db, user.org_id)
    return {"public_key": k.public_key, "platforms": [{"key": key, "label": v[0], "commands": v[1], "how": netconfig.KEY_HELP.get(key, "")}
                                                     for key, v in netconfig.PLATFORMS.items()]}


class ConfigBackupIn(BaseModel):
    username: str = Field(default="", max_length=80, pattern=r"^[A-Za-z0-9._@-]*$")
    port: int = Field(default=22, ge=1, le=65535)
    platform: str = Field(default="", max_length=20)


@router.put("/{nd_id}/config-backup")
def set_config_backup(nd_id: int, payload: ConfigBackupIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Turn daily configuration backups on (username set) or off (empty username)."""
    _writer(user)
    nd = _own(db, user, nd_id)
    if payload.platform and payload.platform not in netconfig.PLATFORMS:
        raise HTTPException(status_code=422, detail="unknown platform")
    if nd.ssh_username != payload.username or nd.ssh_port != payload.port:
        nd.ssh_host_key = ""  # a different login or port: learn the host key again
    nd.ssh_username, nd.ssh_port, nd.config_platform = payload.username, payload.port, payload.platform
    db.commit()
    netconfig.ensure_key(db, user.org_id)
    emit(db, "network.config_backup.set", {"network_device_id": nd.id, "enabled": bool(payload.username), "platform": netconfig.platform_for(nd)},
         actor_of(user), {"org_id": user.org_id, "device_id": nd.device_id}, {"reason": "configuration backups"})
    return {"enabled": bool(nd.ssh_username), "platform": netconfig.platform_for(nd)}


@router.post("/{nd_id}/config-backup/run", status_code=202)
def run_config_backup(nd_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    nd = _own(db, user, nd_id)
    if not nd.ssh_username:
        raise HTTPException(status_code=409, detail="set the SSH username for configuration backups first")
    row = netconfig.queue(db, nd, user.email)
    return {"config_id": row.id, "note": "The collector picks it up within about a minute."}


@router.get("/{nd_id}/traps")
def traps(nd_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """The latest SNMP traps this device sent (port down/up, restarts, failed SNMP logins)."""
    from app.models.models import NetworkTrap

    nd = db.query(NetworkDevice).filter(NetworkDevice.id == nd_id, NetworkDevice.org_id == user.org_id).first()
    if nd is None:
        raise HTTPException(status_code=404, detail="network device not found")
    rows = db.query(NetworkTrap).filter(NetworkTrap.network_device_id == nd.id).order_by(NetworkTrap.id.desc()).limit(100).all()
    return [{"id": r.id, "kind": r.kind, "summary": r.summary, "at": r.created_at} for r in rows]


@router.get("/{nd_id}/configs")
def config_versions(nd_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    nd = _own(db, user, nd_id)
    return {"enabled": bool(nd.ssh_username), "username": nd.ssh_username, "port": nd.ssh_port, "platform": netconfig.platform_for(nd),
            "host_key_pinned": bool(nd.ssh_host_key), "versions": netconfig.versions(db, nd)}


@router.get("/{nd_id}/configs/{cid}")
def config_text(nd_id: int, cid: int, against: int | None = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """A saved configuration and what changed (admins and managers: configurations can contain password hashes)."""
    _writer(user)
    nd = _own(db, user, nd_id)
    row = db.query(NetworkConfig).filter(NetworkConfig.id == cid, NetworkConfig.network_device_id == nd.id).first()
    if row is None or not row.config:
        raise HTTPException(status_code=404, detail="version not found")
    emit(db, "network.config.viewed", {"network_device_id": nd.id, "config_id": cid}, actor_of(user), {"org_id": user.org_id},
         {"reason": "configuration viewed"})
    return {"id": row.id, "sha256": row.sha256, "config": vault.decrypt(row.config), "diff": netconfig.diff(db, nd, cid, against)}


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


@router.get("/{nd_id}/flows")
def flow_summary(nd_id: int, hours: int = 24, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Who and what is using the link, from the device's NetFlow/IPFIX export."""
    from app.services import flows

    nd = db.query(NetworkDevice).filter(NetworkDevice.id == nd_id, NetworkDevice.org_id == user.org_id).first()
    if nd is None:
        raise HTTPException(status_code=404, detail="network device not found")
    return flows.summary(db, nd, max(1, min(hours, 168)))
