"""Endpoint defence: policy, incidents, events, responses (for people), plus the agents' intake (see agent.py)."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Device, SecurityEvent, SecurityIncident, SecurityPolicy, SecurityResponse
from app.services import secdetect

router = APIRouter()

NOTICE = ("Notice to staff: devices managed by [Company] run a security agent. It records which programs run, which network "
          "connections they make, changes to important system files and sign-in failures, so that attacks can be detected and "
          "stopped. When detailed monitoring is on it also records the commands programs are started with (passwords and keys "
          "are masked before they leave the device). It does not read your documents, email or browsing. Contact [IT contact] with questions.")


def _writer(user):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


def policy_for(db: Session, org_id: int) -> SecurityPolicy:
    p = db.get(SecurityPolicy, org_id)
    if p is None:
        p = SecurityPolicy(org_id=org_id, enabled=True, detail=False, logins=True, auto_response=False, watch_paths="[]")
        db.add(p)
        try:
            db.commit()
        except IntegrityError:  # the page asks twice at once; the other request was first
            db.rollback()
            p = db.get(SecurityPolicy, org_id)
    return p


def _policy_out(p: SecurityPolicy) -> dict:
    return {"enabled": p.enabled, "detail": p.detail, "logins": p.logins, "auto_response": p.auto_response, "watch_paths": json.loads(p.watch_paths or "[]"),
            "notice_by": p.notice_by, "notice_text": NOTICE}


@router.get("/policy")
def get_policy(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return _policy_out(policy_for(db, user.org_id))


class PolicyIn(BaseModel):
    enabled: bool = True
    detail: bool = False
    logins: bool = True
    auto_response: bool = False
    watch_paths: list[str] = Field(default_factory=list, max_length=50)
    confirm_notice: bool = False


@router.put("/policy")
def set_policy(payload: PolicyIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="admins only")
    p = policy_for(db, user.org_id)
    turning_on = (payload.detail and not p.detail) or (payload.auto_response and not p.auto_response)
    if turning_on and not (payload.confirm_notice or p.notice_by):
        raise HTTPException(status_code=422, detail="confirm that staff have been told about security monitoring before turning on detailed capture or automatic response")
    for path in payload.watch_paths:
        if len(path) > 500 or any(ch in path for ch in "\r\n\0"):
            raise HTTPException(status_code=422, detail=f"{path[:40]!r} is not a valid path")
    p.enabled, p.detail, p.logins, p.auto_response = payload.enabled, payload.detail, payload.logins, payload.auto_response
    p.watch_paths = json.dumps(payload.watch_paths)
    if payload.confirm_notice and not p.notice_by:
        p.notice_by = user.email
    db.commit()
    emit(db, "security.policy.changed", {"enabled": p.enabled, "detail": p.detail, "auto_response": p.auto_response, "logins": p.logins},
         actor_of(user), {"org_id": user.org_id}, {"reason": "endpoint security settings"})
    return _policy_out(p)


def _inc_out(db: Session, i: SecurityIncident, full: bool = False) -> dict:
    dev = db.get(Device, i.device_id)
    out = {"id": i.id, "title": i.title, "severity": i.severity, "status": i.status, "confidence": i.confidence, "device_id": i.device_id,
           "hostname": dev.hostname if dev else "", "device_type": dev.device_type if dev else "", "rules": json.loads(i.rules), "analysis": i.analysis,
           "analysis_engine": i.analysis_engine, "created_at": secdetect.aware(i.created_at), "last_event_at": secdetect.aware(i.last_event_at)}
    if full:
        out["events"] = [{"id": e.id, "kind": e.kind, "summary": e.summary, "severity": e.severity, "rule": e.rule, "plain": secdetect.plain(e.rule), "data": json.loads(e.data or "{}"),
                          "at": secdetect.aware(e.created_at)} for e in db.query(SecurityEvent).filter(SecurityEvent.incident_id == i.id).order_by(SecurityEvent.id).limit(200)]
        out["responses"] = [_resp_out(r) for r in db.query(SecurityResponse).filter(SecurityResponse.incident_id == i.id).order_by(SecurityResponse.id)]
    return out


def _resp_out(r: SecurityResponse) -> dict:
    return {"id": r.id, "action": r.action, "params": json.loads(r.params or "{}"), "mode": r.mode, "status": r.status, "result": r.result,
            "approval_id": r.approval_id, "requested_by": r.requested_by, "created_at": secdetect.aware(r.created_at)}


@router.get("")
def overview(db: Session = Depends(get_db), user=Depends(get_current_user)):
    incs = db.query(SecurityIncident).filter(SecurityIncident.org_id == user.org_id).order_by(SecurityIncident.id.desc()).limit(100).all()
    open_ = [i for i in incs if i.status == "open"]
    events_24h = db.query(SecurityEvent.id).filter(SecurityEvent.org_id == user.org_id).count()
    return {"policy": _policy_out(policy_for(db, user.org_id)), "incidents": [_inc_out(db, i) for i in incs],
            "totals": {"open": len(open_), "high": sum(1 for i in open_ if i.severity == "high"), "events": events_24h,
                       "contained": sum(1 for i in incs if i.status == "contained")}}


@router.get("/incidents/{iid}")
def incident(iid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    i = db.query(SecurityIncident).filter(SecurityIncident.id == iid, SecurityIncident.org_id == user.org_id).first()
    if i is None:
        raise HTTPException(status_code=404, detail="not found")
    return _inc_out(db, i, full=True)


class CloseIn(BaseModel):
    resolution: str = Field(pattern="^(closed|false_positive)$")


@router.post("/incidents/{iid}/close")
def close(iid: int, payload: CloseIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    i = db.query(SecurityIncident).filter(SecurityIncident.id == iid, SecurityIncident.org_id == user.org_id).first()
    if i is None:
        raise HTTPException(status_code=404, detail="not found")
    i.status, i.closed_by = payload.resolution, user.email
    db.commit()
    from app.services.monitoring import resolve_alert

    resolve_alert(db, i.org_id, i.device_id, "security.incident", f"secinc:{i.id}")
    db.commit()
    emit(db, f"security.incident.{payload.resolution}", {"incident_id": i.id}, actor_of(user), {"org_id": user.org_id, "device_id": i.device_id},
         {"reason": "incident reviewed"})
    return _inc_out(db, i)


# ------------------------------------------------------------------ responses
from app.services import secrespond  # noqa: E402


def _inc(db: Session, user, iid: int) -> SecurityIncident:
    i = db.query(SecurityIncident).filter(SecurityIncident.id == iid, SecurityIncident.org_id == user.org_id).first()
    if i is None:
        raise HTTPException(status_code=404, detail="not found")
    return i


def _resp(db: Session, user, rid: int) -> SecurityResponse:
    r = db.query(SecurityResponse).filter(SecurityResponse.id == rid, SecurityResponse.org_id == user.org_id).first()
    if r is None:
        raise HTTPException(status_code=404, detail="not found")
    return r


@router.post("/incidents/{iid}/propose")
def propose_now(iid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Work out the containment steps the incident's evidence supports (nothing runs)."""
    _writer(user)
    i = _inc(db, user, iid)
    secrespond.propose(db, i)
    return _inc_out(db, i, full=True)


@router.post("/incidents/{iid}/analyse")
def analyse_now(iid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Ask Nemotron for a second opinion now."""
    _writer(user)
    from app.services import secai

    i = _inc(db, user, iid)
    if secai.analyse(db, i) is None:
        raise HTTPException(status_code=503, detail="the AI model did not give a usable answer; the detection rules still apply")
    return _inc_out(db, i, full=True)


@router.post("/responses/{rid}/request", status_code=202)
def request_response(rid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Ask for approval of a proposed step (admins and managers approve on the Approvals page or the phone)."""
    _writer(user)
    r = _resp(db, user, rid)
    if r.status != "proposed":
        raise HTTPException(status_code=409, detail=f"this step is already {r.status}")
    secrespond.request(db, r, user.email, actor_of(user))
    return _resp_out(r)


@router.post("/responses/{rid}/undo", status_code=202)
def undo_response(rid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    r = _resp(db, user, rid)
    try:
        u = secrespond.request_undo(db, r, user.email, actor_of(user))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _resp_out(u)
