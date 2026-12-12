"""Continuum: Infrastructure DNA, recovery plans, readiness, what-if and drills."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import ContinuumDrill, ContinuumService, Device, DeviceInventory, DnaSnapshot
from app.services import continuum as cx
from app.services import recover as rc

router = APIRouter()


def _writer(user):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


def _svc(db: Session, user, sid: int) -> ContinuumService:
    s = db.query(ContinuumService).filter(ContinuumService.id == sid, ContinuumService.org_id == user.org_id).first()
    if s is None:
        raise HTTPException(status_code=404, detail="service not found")
    return s


def _out(db: Session, s: ContinuumService) -> dict:
    names = {d.id: d.hostname for d in db.query(Device.id, Device.hostname).filter(Device.org_id == s.org_id)}
    last = db.query(ContinuumDrill).filter(ContinuumDrill.service_id == s.id).order_by(ContinuumDrill.id.desc()).first()
    return {"id": s.id, "name": s.name, "tier": s.tier, "rto_s": s.rto_s, "rpo_s": s.rpo_s,
            "devices": [{"id": i, "hostname": names.get(i, f"#{i}")} for i in json.loads(s.device_ids)],
            "standby": {"id": s.standby_device_id, "hostname": names.get(s.standby_device_id, "")} if s.standby_device_id else None,
            "depends_on": json.loads(s.depends_on), "runbook": s.runbook, "readiness": cx.readiness(db, s),
            "last_drill": {"id": last.id, "status": last.status, "detail": json.loads(last.detail), "created_at": cx.aware(last.created_at),
                           "finished_at": cx.aware(last.finished_at)} if last else None}


@router.get("")
def overview(db: Session = Depends(get_db), user=Depends(get_current_user)):
    svcs = cx.services(db, user.org_id)
    devs = db.query(Device).filter(Device.org_id == user.org_id, Device.status != "retired").all()
    have = {i for (i,) in db.query(DnaSnapshot.device_id).filter(DnaSnapshot.org_id == user.org_id).distinct()}
    inv = {i for (i,) in db.query(DeviceInventory.device_id).filter(DeviceInventory.device_id.in_([d.id for d in devs]))}
    for d in devs:  # endpoints with an inventory but no blueprint yet: create it now rather than at the next hourly inventory
        if d.id in inv and d.id not in have:
            cx.capture(db, d)
    latest = {}
    for snap in db.query(DnaSnapshot).filter(DnaSnapshot.org_id == user.org_id).order_by(DnaSnapshot.id).all():
        latest.setdefault(snap.device_id, {"versions": 0})
        latest[snap.device_id].update(sha256=snap.sha256, captured=cx.aware(snap.created_at), drift=json.loads(snap.drift or "{}"), snapshot_id=snap.id)
        latest[snap.device_id]["versions"] += 1
    out = [_out(db, s) for s in svcs]
    return {"services": out, "order": cx.recovery_order(svcs), "tiers": cx.TIERS,
            "dna": [{"device_id": d.id, "hostname": d.hostname, "os": d.os, **latest.get(d.id, {"versions": 0})} for d in devs],
            "totals": {"services": len(out), "ready": sum(1 for s in out if s["readiness"]["status"] == "ready"),
                       "at_risk": sum(1 for s in out if s["readiness"]["status"] != "ready"),
                       "blueprints": sum(1 for d in devs if d.id in latest)}}


class ServiceIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    tier: str = Field(default="cold", pattern="^(cold|warm|hot)$")
    rto_s: int = Field(default=3600, ge=5, le=30 * 86400)
    rpo_s: int = Field(default=86400, ge=0, le=30 * 86400)
    device_ids: list[int] = Field(default_factory=list, max_length=200)
    standby_device_id: int | None = None
    depends_on: list[int] = Field(default_factory=list, max_length=50)
    runbook: str = Field(default="", max_length=20000)


def _check(db: Session, user, p: ServiceIn, self_id: int | None = None) -> None:
    ids = set(p.device_ids) | ({p.standby_device_id} if p.standby_device_id else set())
    if ids and db.query(Device).filter(Device.id.in_(ids), Device.org_id == user.org_id).count() != len(ids):
        raise HTTPException(status_code=422, detail="an endpoint is not in this workspace")
    for d in p.depends_on:
        if d == self_id:
            raise HTTPException(status_code=422, detail="a service cannot depend on itself")
        _svc(db, user, d)


@router.post("/services", status_code=201)
def add_service(payload: ServiceIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    _check(db, user, payload)
    s = ContinuumService(org_id=user.org_id, name=payload.name.strip(), tier=payload.tier, rto_s=payload.rto_s, rpo_s=payload.rpo_s,
                         device_ids=json.dumps(payload.device_ids), standby_device_id=payload.standby_device_id,
                         depends_on=json.dumps(payload.depends_on), runbook=payload.runbook)
    db.add(s)
    db.commit()
    emit(db, "continuum.service.created", {"service_id": s.id, "name": s.name, "tier": s.tier, "rto_s": s.rto_s, "rpo_s": s.rpo_s},
         actor_of(user), {"org_id": user.org_id}, {"reason": "recovery plan"})
    return _out(db, s)


@router.put("/services/{sid}")
def update_service(sid: int, payload: ServiceIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    s = _svc(db, user, sid)
    _check(db, user, payload, sid)
    s.name, s.tier, s.rto_s, s.rpo_s = payload.name.strip(), payload.tier, payload.rto_s, payload.rpo_s
    s.device_ids, s.standby_device_id, s.depends_on, s.runbook = json.dumps(payload.device_ids), payload.standby_device_id, json.dumps(payload.depends_on), payload.runbook
    db.commit()
    emit(db, "continuum.service.updated", {"service_id": s.id}, actor_of(user), {"org_id": user.org_id}, {"reason": "recovery plan changed"})
    return _out(db, s)


@router.delete("/services/{sid}", status_code=204)
def delete_service(sid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    s = _svc(db, user, sid)
    for other in cx.services(db, user.org_id):
        deps = json.loads(other.depends_on)
        if sid in deps:
            other.depends_on = json.dumps([d for d in deps if d != sid])
    db.delete(s)
    db.commit()
    emit(db, "continuum.service.removed", {"service_id": sid}, actor_of(user), {"org_id": user.org_id}, {"reason": "recovery plan removed"})


class WhatIfIn(BaseModel):
    device_id: int | None = None
    service_id: int | None = None


@router.post("/what-if")
def what_if(payload: WhatIfIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if payload.device_id and not db.query(Device.id).filter(Device.id == payload.device_id, Device.org_id == user.org_id).first():
        raise HTTPException(status_code=404, detail="endpoint not found")
    if payload.service_id:
        _svc(db, user, payload.service_id)
    return cx.what_if(db, user.org_id, payload.device_id, payload.service_id)


@router.post("/services/{sid}/drill", status_code=202)
def drill(sid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    s = _svc(db, user, sid)
    if db.query(ContinuumDrill.id).filter(ContinuumDrill.service_id == s.id, ContinuumDrill.status == "running").first():
        raise HTTPException(status_code=409, detail="a drill for this service is already running")
    d = cx.start_drill(db, s, user.email)
    return {"drill_id": d.id, "note": "Each endpoint restores a sample of its latest backup to a test folder; results appear as they finish."}


@router.get("/dna/{device_id}")
def dna(device_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    dev = db.query(Device).filter(Device.id == device_id, Device.org_id == user.org_id).first()
    if dev is None:
        raise HTTPException(status_code=404, detail="endpoint not found")
    snaps = db.query(DnaSnapshot).filter(DnaSnapshot.device_id == dev.id).order_by(DnaSnapshot.id.desc()).limit(30).all()
    if not snaps:
        snap = cx.capture(db, dev)
        snaps = [snap] if snap else []
    return {"hostname": dev.hostname, "manifest": json.loads(snaps[0].manifest) if snaps else None,
            "versions": [{"id": s.id, "sha256": s.sha256, "captured": cx.aware(s.created_at), "drift": json.loads(s.drift or "{}")} for s in snaps]}


@router.get("/dna/{device_id}/export")
def dna_export(device_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    data = dna(device_id, db, user)
    if not data["manifest"]:
        raise HTTPException(status_code=404, detail="no blueprint yet")
    body = json.dumps(data["manifest"], indent=2)
    return Response(body, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{data["hostname"]}-dna.json"'})


@router.get("/services/{sid}/recovery")
def recovery(sid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """What a recovery onto the standby would restore (and what blocks it), plus the restores already run for this service."""
    s = _svc(db, user, sid)
    return {"plan": rc.plan(db, s), "runs": rc.status(db, s)}


@router.post("/services/{sid}/recover", status_code=202)
def recover(sid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Ask to restore the service's newest backups onto its standby (new folder, never over anything). Needs an approval."""
    _writer(user)
    s = _svc(db, user, sid)
    try:
        ap, p = rc.request(db, s, user.email, actor_of(user))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"approval_id": ap.id, "steps": p["steps"], "note": "An admin must approve this on the Approvals page. Nothing is restored until then."}
