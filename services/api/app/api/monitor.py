from __future__ import annotations

import datetime as dt
import socket
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Alert, Device, MonitorCheck, OnCallShift, Org, User
from app.schemas.schemas import AlertOut, CheckCreate, CheckOut
from app.services import topology
from app.services.notifier import send_alert

router = APIRouter()


def _scope(user, org_id: int) -> None:
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")


def _run_check(kind: str, target: str, timeout: float = 3.0) -> tuple[str, float]:
    """Execute a real HTTP or TCP/port check. Returns (status, latency_ms)."""
    kind = (kind or "port").lower()
    target = (target or "").strip()
    start = time.perf_counter()
    try:
        if kind == "http":
            url = target or "http://localhost/"
            r = httpx.get(url, timeout=timeout, follow_redirects=True)
            ms = (time.perf_counter() - start) * 1000
            status = "ok" if r.status_code < 400 else "warning" if r.status_code < 500 else "critical"
            return status, round(ms, 1)
        # port / tcp / snmp / ping fall back to a TCP connect.
        # "snmp" targets UDP port 161 (SNMP agent reachability; full OID polling is roadmap).
        host, _, port = target.partition(":")
        if not host:
            return "unknown", 0.0
        default_port = 161 if kind == "snmp" else 80
        port_i = int(port) if port else default_port
        with socket.create_connection((host, port_i), timeout=timeout):
            ms = (time.perf_counter() - start) * 1000
            return "ok", round(ms, 1)
    except Exception:
        return "critical", 0.0


@router.get("", response_model=list[CheckOut])
def list_checks(org_id: int, limit: int = Query(100, le=500), db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, org_id)
    return db.query(MonitorCheck).filter(MonitorCheck.org_id == org_id).order_by(MonitorCheck.created_at.desc()).limit(limit).all()


@router.post("", response_model=CheckOut, status_code=201)
def record_check(payload: CheckCreate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, payload.org_id)
    dev = db.query(Device).filter(Device.id == payload.device_id, Device.org_id == payload.org_id).first()
    if not dev:
        raise HTTPException(status_code=404, detail="device not found")
    c = MonitorCheck(
        org_id=payload.org_id,
        device_id=payload.device_id,
        kind=payload.kind,
        target=payload.target or "",
        status=payload.status,
        latency_ms=payload.latency_ms,
        threshold_ms=payload.threshold_ms,
    )
    db.add(c)
    alert = None
    from app.services import monitoring

    slow = bool(payload.threshold_ms and payload.threshold_ms > 0 and payload.latency_ms > payload.threshold_ms)
    failed = payload.status not in {"ok", "warning"}
    mute = monitoring.active_mute(db, payload.org_id, payload.device_id, payload.kind) if failed or slow else None
    if mute is not None:
        mute.suppressed += 1
    elif failed:
        alert = Alert(
            org_id=payload.org_id,
            device_id=payload.device_id,
            kind=payload.kind,
            severity="critical",
            message=f"Monitor {payload.kind}={payload.status} latency={payload.latency_ms}ms target={payload.target}",
        )
        db.add(alert)
    elif slow:
        alert = Alert(
            org_id=payload.org_id,
            device_id=payload.device_id,
            kind=payload.kind,
            severity="warning",
            message=f"Monitor {payload.kind} latency {payload.latency_ms:.1f}ms exceeded threshold {payload.threshold_ms:.1f}ms target={payload.target}",
        )
        db.add(alert)
    db.commit()
    db.refresh(c)
    emit(
        db,
        "monitor.check",
        {"device_id": c.device_id, "kind": c.kind, "status": c.status, "latency_ms": c.latency_ms},
        actor_of(user),
        {"org_id": c.org_id, "device_id": c.device_id},
        {"reason": "monitor check"},
    )
    if alert:
        send_alert(
            {"id": alert.id, "org_id": alert.org_id, "device_id": alert.device_id, "kind": alert.kind,
             "severity": alert.severity, "message": alert.message},
            db,
        )
    return c


@router.post("/run")
def run_checks(org_id: int, kind: str = Query("ping", pattern="^(ping|tcp)$"), port: int = Query(0, ge=0, le=65535),
               db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Reachability sweep of every endpoint with an IP: ICMP ping by default, or TCP to a chosen port."""
    from app.services import monitoring, probes

    _scope(user, org_id)
    if kind == "tcp" and not port:
        raise HTTPException(status_code=422, detail="choose a port for a TCP sweep")
    devices = db.query(Device).filter(Device.org_id == org_id).all()
    results: list[dict] = []
    alerts: list[Alert] = []
    for dev in devices:
        if not dev.ip:
            results.append({"device_id": dev.id, "hostname": dev.hostname, "status": "unknown", "latency_ms": 0.0, "detail": "no IP address"})
            continue
        try:
            r = probes.ping(dev.ip) if kind == "ping" else probes.tcp(dev.ip, port)
        except probes.ProbeBlocked as exc:
            r = probes.ProbeResult("unknown", detail=str(exc))
        target = dev.ip if kind == "ping" else f"{dev.ip}:{port}"
        db.add(MonitorCheck(org_id=org_id, device_id=dev.id, kind=kind, target=target, status=r.status, latency_ms=r.latency_ms))
        results.append({"device_id": dev.id, "hostname": dev.hostname, "status": r.status, "latency_ms": r.latency_ms, "detail": r.detail})
        key = f"sweep:{kind}:{port}"
        if r.status == "critical":
            a, outcome = monitoring.raise_alert(db, org_id, dev.id, kind, "critical", f"{dev.hostname} unreachable at {target}: {r.detail}", key, recurring=True)
            if outcome == "new" and a is not None:
                alerts.append(a)
        elif r.status == "ok":
            monitoring.resolve_alert(db, org_id, dev.id, kind, key)
    db.commit()
    for a in alerts:
        db.refresh(a)
        send_alert({"id": a.id, "org_id": a.org_id, "device_id": a.device_id, "kind": a.kind, "severity": a.severity, "message": a.message}, db)
    emit(
        db,
        "monitor.run",
        {"org_id": org_id, "devices_checked": len(results)},
        actor_of(user),
        {"org_id": org_id},
        {"reason": "run checks"},
    )
    return {"checked": len(results), "results": results}


@router.get("/summary")
def summary(org_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, org_id)
    checks = db.query(MonitorCheck).filter(MonitorCheck.org_id == org_id).all()
    ok = sum(1 for c in checks if c.status == "ok")
    fail = [c for c in checks if c.status != "ok"]
    avg_lat = (sum(c.latency_ms for c in checks) / len(checks)) if checks else 0.0
    devices = db.query(Device).filter(Device.org_id == org_id).all()
    offline = sum(1 for d in devices if (d.status or "online") != "online")
    return {
        "checks": len(checks),
        "checks_ok": ok,
        "checks_fail": len(fail),
        "avg_latency_ms": avg_lat,
        "devices": len(devices),
        "devices_offline": offline,
    }


@router.get("/alerts", response_model=list[AlertOut])
def list_alerts(org_id: int, limit: int = Query(100, le=500), db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, org_id)
    rows = db.query(Alert).filter(Alert.org_id == org_id).order_by(Alert.created_at.desc()).limit(limit).all()
    affects = topology.alert_affects(db, org_id, rows)
    result = [AlertOut.model_validate(a) for a in rows]
    for item in result:
        item.affects = affects.get(item.device_id)
    return result


class EscalationIn(BaseModel):
    after_minutes: int = Field(ge=0, le=1440)  # 0 switches it off
    email: str = Field(default="", max_length=255)


def _escalation(org: Org) -> dict:
    return {"after_minutes": org.escalate_after_minutes, "email": org.escalate_email}


@router.get("/escalation")
def get_escalation(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return _escalation(db.get(Org, user.org_id))


@router.put("/escalation")
def set_escalation(payload: EscalationIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    email = payload.email.strip().lower()
    if email and not db.query(User.id).filter(User.org_id == user.org_id, User.disabled_at.is_(None), func.lower(User.email) == email).first():
        raise HTTPException(status_code=422, detail="the email must belong to someone in this workspace")
    org = db.get(Org, user.org_id)
    if payload.after_minutes and not org.escalate_after_minutes:
        org.escalate_since = dt.datetime.now(dt.timezone.utc)  # older alerts stay as they are
    org.escalate_after_minutes, org.escalate_email = payload.after_minutes, email
    emit(db, "alert.escalation.set", {"after_minutes": payload.after_minutes, "email_set": bool(email)}, actor_of(user), {"org_id": org.id}, {"reason": "escalation settings"})
    return _escalation(org)


class ShiftIn(BaseModel):
    user_ids: list[int] = Field(min_length=1, max_length=20)  # in rotation order
    starts_at: dt.datetime
    ends_at: dt.datetime
    weeks: int = Field(default=1, ge=1, le=26)  # repeat weekly, taking turns


def _utc(value: dt.datetime) -> dt.datetime:
    return value.replace(tzinfo=dt.timezone.utc) if value.tzinfo is None else value.astimezone(dt.timezone.utc)


@router.get("/oncall")
def list_oncall(db: Session = Depends(get_db), user=Depends(get_current_user)):
    now = dt.datetime.now(dt.timezone.utc)
    people = {u.id: u.email for u in db.query(User).filter(User.org_id == user.org_id, User.disabled_at.is_(None)).order_by(User.email).all()}
    rows = db.query(OnCallShift).filter(OnCallShift.org_id == user.org_id, OnCallShift.ends_at > now).order_by(OnCallShift.starts_at).limit(200).all()
    shifts = [{"id": s.id, "user_id": s.user_id, "email": people.get(s.user_id, "removed user"), "starts_at": _utc(s.starts_at),
               "ends_at": _utc(s.ends_at), "active": _utc(s.starts_at) <= now} for s in rows]
    return {"people": [{"id": i, "email": e} for i, e in people.items()], "shifts": shifts}


@router.post("/oncall", status_code=201)
def add_oncall(payload: ShiftIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    start, end = _utc(payload.starts_at), _utc(payload.ends_at)
    if end <= start:
        raise HTTPException(status_code=422, detail="the shift must end after it starts")
    if end - start > dt.timedelta(days=7):
        raise HTTPException(status_code=422, detail="one shift can be at most 7 days")
    found = db.query(User.id).filter(User.org_id == user.org_id, User.disabled_at.is_(None), User.id.in_(payload.user_ids)).count()
    if found != len(set(payload.user_ids)):
        raise HTTPException(status_code=422, detail="everyone on call must belong to this workspace")
    for week in range(payload.weeks):
        offset = dt.timedelta(weeks=week)
        db.add(OnCallShift(org_id=user.org_id, user_id=payload.user_ids[week % len(payload.user_ids)], starts_at=start + offset, ends_at=end + offset))
    db.commit()
    emit(db, "oncall.shifts.added", {"weeks": payload.weeks, "people": len(set(payload.user_ids))}, actor_of(user), {"org_id": user.org_id}, {"reason": "on-call schedule"})
    return {"added": payload.weeks}


@router.delete("/oncall/{shift_id}")
def delete_oncall(shift_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    shift = db.query(OnCallShift).filter(OnCallShift.id == shift_id, OnCallShift.org_id == user.org_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="shift not found")
    db.delete(shift)
    db.commit()
    emit(db, "oncall.shift.removed", {"shift_id": shift_id}, actor_of(user), {"org_id": user.org_id}, {"reason": "on-call schedule"})
    return {"removed": True}


@router.get("/alerts/{alert_id}/evidence")
def alert_evidence(alert_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """What is on record behind one alert: the endpoint, anything the AI did about it, and the tickets and runs."""
    from app.models.models import Alert as A, AutoFix, Device as D, ScriptRun as R

    a = db.query(A).filter(A.id == alert_id, A.org_id == user.org_id).first()
    if a is None:
        raise HTTPException(status_code=404, detail="alert not found")
    d = db.query(D).filter(D.id == a.device_id, D.org_id == user.org_id).first() if a.device_id else None
    fixes = db.query(AutoFix).filter(AutoFix.org_id == user.org_id, AutoFix.alert_id == a.id).order_by(AutoFix.id).all()
    out = []
    for f in fixes:
        run = db.query(R).filter(R.id == f.run_id, R.org_id == user.org_id).first() if f.run_id else None
        out.append({"id": f.id, "playbook": f.playbook, "status": f.status, "reason": f.reason, "ticket_id": f.ticket_id, "approval_id": f.approval_id,
                    "run": {"id": run.id, "status": run.status, "exit_code": run.exit_code} if run else None})
    return {"id": a.id, "kind": a.kind, "severity": a.severity, "message": a.message, "occurrences": a.occurrences,
            "first_seen": a.created_at, "last_seen": a.last_seen_at or a.created_at,
            "endpoint": {"id": d.id, "hostname": d.hostname, "os": d.os, "last_seen": d.last_seen, "cpu": d.cpu, "mem": d.mem, "disk": d.disk} if d else None,
            "ai_actions": out}


@router.post("/alerts/{alert_id}/unack")
def unack_alert(alert_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    a = db.query(Alert).filter(Alert.id == alert_id).with_for_update().first()
    if not a:
        raise HTTPException(status_code=404, detail="alert not found")
    _scope(user, a.org_id)
    if not a.acked:
        return {"ok": True}
    a.acked = False
    emit(db, "alert.reopened", {"alert_id": a.id}, actor_of(user), {"org_id": a.org_id}, {"reason": "undo acknowledge"})
    return {"ok": True}


@router.post("/alerts/{alert_id}/ack")
def ack_alert(alert_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    a = db.query(Alert).filter(Alert.id == alert_id).with_for_update().first()
    if not a:
        raise HTTPException(status_code=404, detail="alert not found")
    _scope(user, a.org_id)
    if a.acked:
        return a
    a.acked = True
    emit(
        db,
        "alert.acked",
        {"alert_id": a.id},
        actor_of(user),
        {"org_id": a.org_id},
        {"reason": "ack"},
    )
    return a


# ---------------------------------------------------------------------------
# Saved monitors (ping / tcp / http / snmp) and maintenance-window mutes
# ---------------------------------------------------------------------------
import datetime as _dt
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from sqlalchemy import func

from app.models.models import AlertMute, HeldAlert, MonitorDefinition
from app.services import monitoring


class MonitorIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    kind: Literal["ping", "tcp", "http", "snmp", "service"]
    run_from: Literal["server", "agent"] = "server"
    device_id: int | None = None
    host: str = Field(default="", max_length=255)
    port: int = Field(default=0, ge=0, le=65535)
    url: str = Field(default="", max_length=500)
    expect_status: int = Field(default=0, ge=0, le=599)
    snmp_oid: str = Field(default="", max_length=200, pattern=r"^$|^\.?\d+(\.\d+)+$")
    snmp_community: str = Field(default="public", max_length=100)
    interval_s: int = Field(default=60, ge=30, le=86400)
    threshold_ms: float = Field(default=0, ge=0, le=600000)
    failures_to_alert: int = Field(default=2, ge=1, le=20)
    enabled: bool = True

    @model_validator(mode="after")
    def _shape(self):
        if self.run_from == "agent" and not self.device_id:
            raise ValueError("choose the endpoint that runs this monitor")
        if self.kind == "service" and (self.run_from != "agent" or not self.host):
            raise ValueError("service monitors run on an agent and need a service name in host")
        if self.kind in ("ping", "tcp", "snmp") and not self.host:
            raise ValueError("host is required")
        if self.kind == "tcp" and not self.port:
            raise ValueError("port is required for TCP monitors")
        if self.kind == "http" and not self.url.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        if self.kind == "snmp" and not self.snmp_oid:
            raise ValueError("snmp_oid is required for SNMP monitors")
        return self


class MuteIn(BaseModel):
    device_id: int | None = None
    kind: str = Field(default="", max_length=50)
    reason: str = Field(min_length=3, max_length=300)
    minutes: int = Field(default=60, ge=5, le=60 * 24 * 14)


def _writer(user) -> None:
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


def _monitor_out(m: MonitorDefinition) -> dict:
    return {k: getattr(m, k) for k in ("id", "name", "kind", "device_id", "host", "port", "url", "expect_status", "snmp_oid",
            "interval_s", "threshold_ms", "failures_to_alert", "enabled", "last_status", "last_detail", "last_value",
            "last_latency_ms", "last_run_at", "consecutive_failures")}


@router.get("/definitions")
def list_definitions(db: Session = Depends(get_db), user=Depends(get_current_user)):
    rows = db.query(MonitorDefinition).filter(MonitorDefinition.org_id == user.org_id).order_by(MonitorDefinition.name).all()
    return [_monitor_out(m) for m in rows]


@router.post("/definitions", status_code=201)
def create_definition(payload: MonitorIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    if payload.device_id and not db.query(Device).filter(Device.id == payload.device_id, Device.org_id == user.org_id).first():
        raise HTTPException(status_code=404, detail="device not found")
    m = MonitorDefinition(org_id=user.org_id, **payload.model_dump())
    db.add(m)
    db.commit()
    emit(db, "monitor.defined", {"id": m.id, "kind": m.kind, "name": m.name}, actor_of(user), {"org_id": user.org_id}, {"reason": "create monitor"})
    return _monitor_out(m)


@router.put("/definitions/{mid}")
def update_definition(mid: int, payload: MonitorIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    m = db.query(MonitorDefinition).filter(MonitorDefinition.id == mid, MonitorDefinition.org_id == user.org_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="monitor not found")
    for k, v in payload.model_dump().items():
        setattr(m, k, v)
    db.commit()
    return _monitor_out(m)


@router.delete("/definitions/{mid}", status_code=204)
def delete_definition(mid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    m = db.query(MonitorDefinition).filter(MonitorDefinition.id == mid, MonitorDefinition.org_id == user.org_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="monitor not found")
    db.delete(m)
    db.commit()
    emit(db, "monitor.deleted", {"id": mid}, actor_of(user), {"org_id": user.org_id}, {"reason": "delete monitor"})


@router.post("/definitions/{mid}/run")
def run_definition_now(mid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    from app.services import monitoring

    m = db.query(MonitorDefinition).filter(MonitorDefinition.id == mid, MonitorDefinition.org_id == user.org_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="monitor not found")
    return monitoring.run_definition(db, m)


@router.get("/mutes")
def list_mutes(db: Session = Depends(get_db), user=Depends(get_current_user)):
    rows = db.query(AlertMute).filter(AlertMute.org_id == user.org_id).order_by(AlertMute.ends_at.desc()).limit(100).all()
    waiting = dict(db.query(HeldAlert.mute_id, func.count()).filter(HeldAlert.org_id == user.org_id).group_by(HeldAlert.mute_id).all())
    now = _dt.datetime.now(_dt.timezone.utc)
    aware = lambda t: t if t.tzinfo else t.replace(tzinfo=_dt.timezone.utc)  # noqa: E731
    return [{"id": r.id, "device_id": r.device_id, "kind": r.kind, "kind_label": monitoring.GROUPS.get(r.kind, (r.kind,))[0], "held": waiting.get(r.id, 0), "reason": r.reason, "starts_at": r.starts_at, "ends_at": r.ends_at,
             "suppressed": r.suppressed, "created_by": r.created_by, "active": aware(r.starts_at) <= now <= aware(r.ends_at)} for r in rows]


@router.get("/mutes/kinds")
def mute_kinds(user=Depends(get_current_user)):
    """The groups of alerts a maintenance window can be limited to."""
    return [{"kind": key, "label": label} for key, (label, _) in monitoring.GROUPS.items()]


@router.get("/held")
def list_held(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Alerts waiting for a maintenance window to end."""
    rows = db.query(HeldAlert).filter(HeldAlert.org_id == user.org_id).order_by(HeldAlert.last_seen_at.desc()).limit(200).all()
    return [{"id": r.id, "device_id": r.device_id, "mute_id": r.mute_id, "kind": r.kind, "severity": r.severity, "message": r.message,
             "occurrences": r.occurrences, "first_seen_at": r.first_seen_at, "last_seen_at": r.last_seen_at} for r in rows]


@router.post("/mutes", status_code=201)
def create_mute(payload: MuteIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    if payload.device_id and not db.query(Device).filter(Device.id == payload.device_id, Device.org_id == user.org_id).first():
        raise HTTPException(status_code=404, detail="device not found")
    if payload.kind in monitoring.NEVER_HELD:
        raise HTTPException(status_code=422, detail="calls for help are never held back")
    if payload.kind.startswith("group:") and payload.kind not in monitoring.GROUPS:
        raise HTTPException(status_code=422, detail="unknown alert group")
    now = _dt.datetime.now(_dt.timezone.utc)
    m = AlertMute(org_id=user.org_id, device_id=payload.device_id, kind=payload.kind, reason=payload.reason, starts_at=now,
                  ends_at=now + _dt.timedelta(minutes=payload.minutes), created_by=user.email)
    db.add(m)
    db.commit()
    emit(db, "alert.mute.created", {"id": m.id, "device_id": m.device_id, "kind": m.kind, "minutes": payload.minutes, "reason": m.reason},
         actor_of(user), {"org_id": user.org_id}, {"reason": "maintenance window"})
    return {"id": m.id, "ends_at": m.ends_at}


@router.post("/mutes/{mute_id}/end")
def end_mute(mute_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    m = db.query(AlertMute).filter(AlertMute.id == mute_id, AlertMute.org_id == user.org_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="mute not found")
    m.ends_at = _dt.datetime.now(_dt.timezone.utc)
    db.commit()
    emit(db, "alert.mute.ended", {"id": m.id, "suppressed": m.suppressed}, actor_of(user), {"org_id": user.org_id}, {"reason": "end maintenance window"})
    return {"id": m.id, "suppressed": m.suppressed}
