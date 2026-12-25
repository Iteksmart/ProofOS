"""Agent v2 protocol: signed jobs, push channel, run lifecycle and releases."""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import hmac
import json
import os

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import SessionLocal, get_db
from app.core.proof import emit, public_key_hex
from app.core.security import agent_actor, get_current_user, require_agent, verify_agent
from app.core.workspace import bind
from app.models.models import Device, MonitorDefinition, ScriptRun
from app.services import agent_jobs, monitoring, probes

router = APIRouter()


class OutputIn(BaseModel):
    chunk: str = Field(max_length=65536)


def _run_for_agent(db: Session, request: Request, run_id: int) -> ScriptRun:
    run = db.get(ScriptRun, run_id, with_for_update=True)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    verify_agent(request, db, run.device_id)
    return run


@router.get("/server-key")
def server_key():
    """Public. Agents pin this key at enrollment and verify every job against it."""
    import os

    # The address agents on other machines use to reach this server (e.g. through a tunnel); empty = same as the console.
    return {"algorithm": "ed25519", "key_id": "ed25519:proofos-1", "public_key": public_key_hex(),
            "job_purpose": agent_jobs.JOB_PURPOSE, "agent_url": os.getenv("PROOFOS_AGENT_URL", "").rstrip("/")}


@router.get("/jobs")
def jobs(device_id: int, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    return {"jobs": agent_jobs.pending_jobs(db, device_id), "push_connected": agent_jobs.hub.connected(device_id)}


@router.post("/runs/{run_id}/start")
def start(run_id: int, request: Request, db: Session = Depends(get_db)):
    run = _run_for_agent(db, request, run_id)
    if run.status in {"cancelled", "expired"}:
        raise HTTPException(status_code=409, detail=f"run {run.status}")
    if run.status == "pending":
        run.status, run.started_at = "running", dt.datetime.now(dt.timezone.utc)
        db.commit()
        from app.core.pubsub import publish

        publish({"type": "run.status", "org_id": run.org_id, "run_id": run.id, "device_id": run.device_id, "status": "running"})
    elif run.status not in {"running", "cancelling"}:
        raise HTTPException(status_code=409, detail="run already finished")
    return {"run_id": run.id, "status": run.status}


@router.post("/runs/{run_id}/output")
def output(run_id: int, payload: OutputIn, request: Request, db: Session = Depends(get_db)):
    run = _run_for_agent(db, request, run_id)
    if run.status not in {"running", "cancelling"}:
        raise HTTPException(status_code=409, detail="run is not running")
    agent_jobs.append_output(db, run, payload.chunk)
    return {"cancel": run.status == "cancelling"}


class MonitorResultIn(BaseModel):
    status: str = Field(pattern=r"^(ok|critical|unknown)$")
    latency_ms: float = Field(default=0, ge=0, le=600000)
    detail: str = Field(default="", max_length=300)
    value: str | None = Field(default=None, max_length=300)


@router.get("/monitors")
def agent_monitors(device_id: int, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    """Due monitors this endpoint runs, signed so a forged list cannot make it probe a network."""
    now = dt.datetime.now(dt.timezone.utc)
    items = []
    for m in db.query(MonitorDefinition).filter(MonitorDefinition.device_id == device_id,
            MonitorDefinition.run_from == "agent", MonitorDefinition.enabled.is_(True)).all():
        last = m.last_run_at if m.last_run_at is None or m.last_run_at.tzinfo else m.last_run_at.replace(tzinfo=dt.timezone.utc)
        if last is None or (now - last).total_seconds() >= max(30, m.interval_s):
            items.append({"id": m.id, "kind": m.kind, "host": m.host, "port": m.port, "url": m.url,
                          "expect_status": m.expect_status, "snmp_oid": m.snmp_oid, "snmp_community": m.snmp_community})
    env = {"purpose": agent_jobs.MONITORS_PURPOSE, "device_id": device_id, "monitors": items,
           "issued_at": now.isoformat(), "expires_at": (now + dt.timedelta(minutes=5)).isoformat()}
    return {"envelope": env, "signature": agent_jobs.sign(env)}


@router.post("/monitors/{monitor_id}/result")
def agent_monitor_result(monitor_id: int, payload: MonitorResultIn, request: Request, db: Session = Depends(get_db)):
    m = db.get(MonitorDefinition, monitor_id)
    if not m or m.run_from != "agent":
        raise HTTPException(status_code=404, detail="monitor not found")
    verify_agent(request, db, m.device_id)
    return monitoring.apply_result(db, m, probes.ProbeResult(payload.status, payload.latency_ms, payload.detail, payload.value))


@router.get("/release")
def release():
    info = agent_jobs.release()
    if not info:
        raise HTTPException(status_code=404, detail="no agent build is published on this server")
    return info


@router.get("/download")
def download():
    if not agent_jobs.DIST.exists():
        raise HTTPException(status_code=404, detail="no agent build is published on this server")
    return FileResponse(agent_jobs.DIST, media_type="application/zip", filename="proofos-agent.pyz")


@router.get("/release/windows-exe")
def release_windows():
    info = agent_jobs.release_binary()
    if not info:
        raise HTTPException(status_code=404, detail="the one-file build is not published on this server")
    return info


@router.get("/download/windows-exe")
def download_windows():
    if not agent_jobs.EXE.exists():
        raise HTTPException(status_code=404, detail="the one-file build is not published on this server")
    return FileResponse(agent_jobs.EXE, media_type="application/octet-stream", filename="proofos-agent.exe")


def _token_valid(db: Session, device_id: int, token: str) -> bool:
    dev = db.query(Device).filter(Device.id == device_id).first()
    if not dev or not dev.secret_hash or not token:
        return False
    return hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), dev.secret_hash)


def _ws_output(device_id: int, run_id: int, chunk: str) -> None:
    with SessionLocal() as db:
        dev = db.get(Device, device_id)
        if dev is None:
            return
        bind(db, dev.org_id)
        run = db.get(ScriptRun, run_id, with_for_update=True)
        if run and run.device_id == device_id and run.status in {"running", "cancelling"}:
            agent_jobs.append_output(db, run, chunk)


def _ws_hello(device_id: int, info: dict) -> None:
    with SessionLocal() as db:
        dev = db.get(Device, device_id)
        if dev:
            bind(db, dev.org_id)
            dev.agent_version = str(info.get("version", ""))[:50] or dev.agent_version
            dev.status, dev.last_seen = "online", dt.datetime.now(dt.timezone.utc)
            from app.models.models import Alert

            db.query(Alert).filter(Alert.org_id == dev.org_id, Alert.device_id == dev.id,
                Alert.kind.in_(["device_stale", "device_offline"]), Alert.acked.is_(False)).update({"acked": True}, synchronize_session=False)
            db.commit()
            emit(db, "agent.connected", {"device_id": device_id, "version": dev.agent_version,
                "capabilities": [str(c)[:40] for c in info.get("capabilities", [])][:20]},
                agent_actor(device_id), {"org_id": dev.org_id, "device_id": device_id}, {"reason": "agent push channel opened"})


@router.websocket("/ws")
async def agent_socket(ws: WebSocket):
    """Push channel. The server sends {type: jobs|cancel}; the agent streams output and pings."""
    try:
        device_id = int(ws.query_params.get("device_id", "0"))
    except ValueError:
        device_id = 0
    token = ws.headers.get("x-agent-token", "")
    with SessionLocal() as db:
        ok = device_id > 0 and _token_valid(db, device_id, token)
    if not ok:
        await ws.close(code=1008)
        return
    await ws.accept()
    agent_jobs.hub.attach(device_id, ws, asyncio.get_running_loop())
    try:
        await ws.send_text(json.dumps({"type": "jobs"}))  # pick up anything queued while offline
        while True:
            raw = await ws.receive_text()
            if len(raw) > 70000:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            kind = msg.get("type")
            if kind == "hello":
                await asyncio.to_thread(_ws_hello, device_id, msg)
            elif kind == "output" and isinstance(msg.get("run_id"), int) and isinstance(msg.get("chunk"), str):
                await asyncio.to_thread(_ws_output, device_id, msg["run_id"], msg["chunk"][:65536])
            elif kind in ("term.output", "term.exit"):
                from app.api import terminal

                await terminal.from_agent(device_id, msg)
            elif kind == "ping":
                agent_jobs.push_bridge.mark_present(device_id)
                await ws.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        pass
    finally:
        agent_jobs.hub.detach(device_id, ws)


class EnrollIn(BaseModel):
    enroll_key: str = Field(min_length=20, max_length=200)
    hostname: str = Field(min_length=1, max_length=255)
    os: str = Field(default="", max_length=255)
    device_type: str = Field(default="workstation", max_length=30)


@router.post("/enroll", status_code=201)
def self_enroll(payload: EnrollIn, request: Request, db: Session = Depends(get_db)):
    """Bulk deployment: an agent with the workspace enrollment key registers itself and gets its own secret.

    The key only creates endpoints; it cannot read anything or run jobs. Each endpoint then authenticates
    with its own secret. Plan limits apply (a paid plan grows; Community stops at 25). An endpoint that is
    already listed without an agent (imported from Active Directory or a cloud account) is claimed; one
    that already has an agent secret is never taken over: the key sits on every deployed machine, so
    allowing that would let one machine impersonate another. Re-enroll those from the console."""
    import secrets as _secrets

    from app.core.security import _login_rate_limit_key, enroll_failure_limiter, rate_limit_enroll
    from app.models.models import Org
    from app.services.cmdb_sync import sync as sync_cmdb
    from app.services.plans import require_endpoint_capacity

    rate_limit_enroll(request)
    digest = hashlib.sha256(payload.enroll_key.encode()).hexdigest()
    org = db.query(Org).filter(Org.enroll_key_sha256 == digest).first() if payload.enroll_key.startswith("pek_") else None
    if org is None or not hmac.compare_digest(org.enroll_key_sha256, digest):
        if not enroll_failure_limiter.allow(_login_rate_limit_key(request)):
            raise HTTPException(status_code=429, detail="too many failed enrollments, try again later")
        raise HTTPException(status_code=401, detail="enrollment key is not valid (it may have been replaced)")
    bind(db, org.id)
    hostname = payload.hostname.strip()[:255]
    secret = _secrets.token_urlsafe(24)
    same_name = db.query(Device).filter(Device.org_id == org.id, Device.hostname == hostname).limit(2).all()
    if len(same_name) > 1:  # two clients can use one name; never guess which machine this is
        raise HTTPException(status_code=409, detail=f"More than one endpoint is named {hostname}. Use Get install command on the right one in ProofOS.")
    dev = same_name[0] if same_name else None
    if dev is not None and dev.secret_hash:
        raise HTTPException(status_code=409, detail=f"{hostname} is already enrolled. To move it to this machine, use Get install command on the endpoint in ProofOS.")
    created = dev is None
    if created:
        require_endpoint_capacity(db, org.id)
        device_type = payload.device_type if payload.device_type in {"workstation", "server", "laptop", "vm", "network"} else "workstation"
        dev = Device(org_id=org.id, hostname=hostname, os=payload.os[:255], device_type=device_type)
        db.add(dev)
    dev.secret_hash = hashlib.sha256(secret.encode()).hexdigest()
    db.flush()
    sync_cmdb(db, org.id, dev.id)
    db.commit()
    db.refresh(dev)
    emit(db, "device.enrolled" if created else "device.claimed", {"hostname": hostname, "id": dev.id, "os": payload.os[:80]},
         {"actor_id": "enrollment-key", "actor_type": "agent"}, {"org_id": org.id, "device_id": dev.id},
         {"reason": "bulk deployment with the workspace enrollment key"})
    return {"device_id": dev.id, "token": secret, "created": created}



@router.get("/enrollment-key")
def enrollment_key_status(db: Session = Depends(get_db), user=Depends(get_current_user)):
    from app.models.models import Org

    org = db.get(Org, user.org_id)
    return {"active": bool(org.enroll_key_sha256), "created_at": org.enroll_key_created_at,
            "agent_url": os.getenv("PROOFOS_AGENT_URL", "").rstrip("/")}


@router.post("/enrollment-key", status_code=201)
def enrollment_key_create(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Create or replace the workspace enrollment key. Shown once; only its hash is kept. Replacing it stops the old one."""
    import secrets as _secrets

    from app.core.security import actor_of
    from app.models.models import Org

    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    org = db.get(Org, user.org_id)
    replaced = bool(org.enroll_key_sha256)
    key = "pek_" + _secrets.token_urlsafe(32)
    org.enroll_key_sha256, org.enroll_key_created_at = hashlib.sha256(key.encode()).hexdigest(), dt.datetime.now(dt.timezone.utc)
    db.commit()
    emit(db, "agent.enrollment_key.replaced" if replaced else "agent.enrollment_key.created", {"replaced": replaced}, actor_of(user),
         {"org_id": org.id}, {"reason": "bulk agent deployment"})
    return {"enroll_key": key, "created_at": org.enroll_key_created_at, "replaced": replaced}


@router.delete("/enrollment-key", status_code=204)
def enrollment_key_revoke(db: Session = Depends(get_db), user=Depends(get_current_user)):
    from app.core.security import actor_of
    from app.models.models import Org

    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    org = db.get(Org, user.org_id)
    org.enroll_key_sha256, org.enroll_key_created_at = "", None
    db.commit()
    emit(db, "agent.enrollment_key.revoked", {}, actor_of(user), {"org_id": org.id}, {"reason": "bulk agent deployment"})


NETPOLL_PURPOSE = "proofos.netpoll.v1"


@router.get("/netpolls")
def agent_netpolls(device_id: int, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    """Network devices this collector should poll now, with their SNMP credentials, signed so a forged list cannot
    make it probe a network. Sent only to the authenticated collector, over TLS."""
    from app.services import network_devices as nds

    dev = db.get(Device, device_id)
    items = [{"id": nd.id, "host": nd.host, "port": nd.port, "snmp": nds.credentials(nd)} for nd in nds.due_for(db, device_id, dev.org_id)] if dev else []
    now = dt.datetime.now(dt.timezone.utc)
    env = {"purpose": NETPOLL_PURPOSE, "device_id": device_id, "devices": items,
           "issued_at": now.isoformat(), "expires_at": (now + dt.timedelta(minutes=5)).isoformat()}
    return {"envelope": env, "signature": agent_jobs.sign(env)}


@router.post("/netpolls/{nd_id}/result")
def agent_netpoll_result(nd_id: int, device_id: int, payload: dict, request: Request, db: Session = Depends(get_db)):
    from app.models.models import NetworkDevice
    from app.services import network_devices as nds

    verify_agent(request, db, device_id)
    nd = db.get(NetworkDevice, nd_id)
    if nd is None or nd.collector_id != device_id:
        raise HTTPException(status_code=404, detail="network device not assigned to this collector")
    return nds.apply_result(db, nd, payload)


BACKUP_PURPOSE = "proofos.backup.v1"


@router.get("/security-policy")
def security_policy(device_id: int, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    """The workspace's endpoint security settings, signed so a hijacked connection cannot switch detailed capture on."""
    from app.api.defence import policy_for

    dev = db.get(Device, device_id)
    p = policy_for(db, dev.org_id) if dev else None
    env = {"purpose": "proofos.secpolicy.v1", "device_id": device_id, "enabled": bool(p and p.enabled), "detail": bool(p and p.detail),
           "logins": bool(p is None or p.logins), "watch_paths": json.loads(p.watch_paths) if p else [],
           "expires_at": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=10)).isoformat()}
    return {"envelope": env, "signature": agent_jobs.sign(env)}


class SecurityEventsIn(BaseModel):
    events: list[dict] = Field(default_factory=list, max_length=200)


@router.post("/security-events")
def security_events(device_id: int, payload: SecurityEventsIn, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    """Facts from an agent. Stored (bounded and rate-limited), judged by the detection rules, grouped into incidents."""
    from app.services import secdetect

    dev = db.get(Device, device_id)
    if dev is None:
        raise HTTPException(status_code=404, detail="unknown device")
    return secdetect.ingest(db, dev, payload.events)


@router.get("/defence-tasks")
def defence_tasks(device_id: int, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    """Signed containment steps for this endpoint (approved by a person, or automatic under every guardrail)."""
    from app.services import secrespond

    dev = db.get(Device, device_id)
    tasks = secrespond.tasks_for(db, dev) if dev else []
    env = {"purpose": "proofos.defence.v1", "device_id": device_id, "tasks": tasks,
           "expires_at": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)).isoformat()}
    return {"envelope": env, "signature": agent_jobs.sign(env)}


class DefenceResult(BaseModel):
    status: str = Field(pattern="^(success|failed)$")
    detail: str = Field(default="", max_length=500)
    error: str = Field(default="", max_length=500)


@router.post("/defence-tasks/{task_id}/result")
def defence_result(task_id: int, device_id: int, payload: DefenceResult, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    from app.models.models import SecurityResponse
    from app.services import secrespond

    r = db.get(SecurityResponse, task_id)
    if r is None or r.device_id != device_id or r.status != "running":
        raise HTTPException(status_code=404, detail="task not found for this endpoint")
    return {"status": secrespond.apply_result(db, r, payload.model_dump()).status}


@router.get("/power-tasks")
def power_tasks(device_id: int, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    """Signed list of power actions for this collector (controller credentials included, sent only here)."""
    from app.services import power

    dev = db.get(Device, device_id)
    tasks = power.tasks_for(db, dev) if dev else []
    env = {"purpose": "proofos.power.v1", "device_id": device_id, "tasks": tasks,
           "expires_at": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)).isoformat()}
    return {"envelope": env, "signature": agent_jobs.sign(env)}


class PowerResult(BaseModel):
    status: str = Field(pattern="^(success|failed)$")
    power_state: str = Field(default="", max_length=60)
    detail: str = Field(default="", max_length=500)
    error: str = Field(default="", max_length=500)


@router.post("/power-tasks/{task_id}/result")
def power_result(task_id: int, device_id: int, payload: PowerResult, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    from app.models.models import PowerAction, PowerTarget
    from app.services import power

    a = db.get(PowerAction, task_id)
    t = db.get(PowerTarget, a.target_id) if a else None
    if a is None or t is None or t.collector_id != device_id or a.status != "running":
        raise HTTPException(status_code=404, detail="task not found for this collector")
    a = power.apply_result(db, a, payload.model_dump())
    return {"status": a.status}


@router.get("/netconfig-tasks")
def netconfig_tasks(device_id: int, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    """Signed list of network configuration backups for this collector (includes the workspace SSH key)."""
    from app.services import netconfig

    dev = db.get(Device, device_id)
    tasks = netconfig.tasks_for(db, dev) if dev else []
    env = {"purpose": "proofos.netconfig.v1", "device_id": device_id, "tasks": tasks,
           "expires_at": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=10)).isoformat()}
    return {"envelope": env, "signature": agent_jobs.sign(env)}


class NetconfigResult(BaseModel):
    status: str = Field(pattern="^(success|failed)$")
    config: str = Field(default="", max_length=2_000_000)
    error: str = Field(default="", max_length=1000)
    host_key: str = Field(default="", max_length=4000)
    seconds: float | None = None


@router.post("/netconfig-tasks/{task_id}/result")
def netconfig_result(task_id: int, device_id: int, payload: NetconfigResult, db: Session = Depends(get_db),
                     agent: None = Depends(require_agent)):
    from app.models.models import NetworkConfig, NetworkDevice
    from app.services import netconfig

    row = db.get(NetworkConfig, task_id)
    nd = db.get(NetworkDevice, row.network_device_id) if row else None
    if row is None or nd is None or nd.collector_id != device_id or row.status != "running":
        raise HTTPException(status_code=404, detail="task not found for this collector")
    row = netconfig.apply_result(db, row, payload.model_dump())
    return {"status": row.status}


@router.get("/backup-tasks")
def agent_backup_tasks(device_id: int, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    """The next backup task for this endpoint, signed, with the repository's credentials (sent only here, over TLS)."""
    from app.services import backups as bk

    dev = db.get(Device, device_id)
    tasks = bk.next_task(db, dev) if dev else []
    now = dt.datetime.now(dt.timezone.utc)
    env = {"purpose": BACKUP_PURPOSE, "device_id": device_id, "tasks": tasks,
           "issued_at": now.isoformat(), "expires_at": (now + dt.timedelta(minutes=10)).isoformat()}
    return {"envelope": env, "signature": agent_jobs.sign(env)}


@router.post("/backup-tasks/{run_id}/result")
def agent_backup_result(run_id: int, device_id: int, payload: dict, request: Request, db: Session = Depends(get_db)):
    from app.models.models import BackupRun
    from app.services import backups as bk

    verify_agent(request, db, device_id)
    run = db.get(BackupRun, run_id)
    if run is None or run.device_id != device_id or run.status != "running":
        raise HTTPException(status_code=404, detail="no such running backup task for this endpoint")
    return bk.apply_result(db, run, payload)


TRAPS_PURPOSE = "proofos.traps.v1"


@router.get("/trap-config")
def trap_config(device_id: int, db: Session = Depends(get_db), agent: None = Depends(require_agent)):
    """The network devices whose SNMP traps this collector may accept, signed. For v2c the community is the shared
    secret; for v3 the same user and passwords used to poll the device."""
    from app.models.models import NetworkDevice
    from app.services import network_devices as nds

    items = []
    for nd in db.query(NetworkDevice).filter(NetworkDevice.collector_id == device_id).all():
        c = nds.credentials(nd)
        if c.get("version") == "2c" and c.get("community"):
            items.append({"id": nd.id, "host": nd.host, "community": c["community"]})
        elif c.get("version") == "3" and c.get("user") and c.get("auth_password"):
            items.append({"id": nd.id, "host": nd.host, **{k: c.get(k, "") for k in ("user", "auth_protocol", "auth_password", "priv_protocol", "priv_password")}})
    now = dt.datetime.now(dt.timezone.utc)
    flow_sources = [{"id": nd.id, "host": nd.host} for nd in db.query(NetworkDevice).filter(NetworkDevice.collector_id == device_id).limit(500).all()]
    env = {"purpose": TRAPS_PURPOSE, "device_id": device_id, "devices": items, "flow_sources": flow_sources, "issued_at": now.isoformat(),
           "expires_at": (now + dt.timedelta(minutes=10)).isoformat()}
    return {"envelope": env, "signature": agent_jobs.sign(env)}


@router.post("/network-traps")
def network_traps(device_id: int, payload: dict, request: Request, db: Session = Depends(get_db)):
    from app.models.models import NetworkDevice
    from app.services import traps as trap_svc

    verify_agent(request, db, device_id)
    events = payload.get("events")
    if not isinstance(events, list):
        raise HTTPException(status_code=422, detail="events must be a list")
    out = {"accepted": 0, "dropped": 0}
    by_nd: dict[int, list[dict]] = {}
    for e in events[:200]:
        if isinstance(e, dict) and isinstance(e.get("nd_id"), int):
            by_nd.setdefault(e["nd_id"], []).append(e)
    for nd_id, evs in by_nd.items():
        nd = db.get(NetworkDevice, nd_id)
        if nd is None or nd.collector_id != device_id:
            continue  # only the collector that manages a device may report its traps
        r = trap_svc.ingest(db, nd, evs)
        out["accepted"] += r["accepted"]
        out["dropped"] += r["dropped"]
    return out


@router.post("/network-flows")
def network_flows(device_id: int, payload: dict, request: Request, db: Session = Depends(get_db)):
    from app.models.models import NetworkDevice
    from app.services import flows

    verify_agent(request, db, device_id)
    summaries = payload.get("summaries")
    if not isinstance(summaries, list):
        raise HTTPException(status_code=422, detail="summaries must be a list")
    accepted = 0
    for s in summaries[:500]:
        nd = db.get(NetworkDevice, s["nd_id"]) if isinstance(s, dict) and isinstance(s.get("nd_id"), int) else None
        if nd is None or nd.collector_id != device_id:
            continue  # only the collector that manages a device may report its traffic
        accepted += flows.ingest(db, nd, s)
    db.commit()
    return {"accepted": accepted}
