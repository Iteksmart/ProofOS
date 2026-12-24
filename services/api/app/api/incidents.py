"""Incidents: related alerts handled as one problem."""
from __future__ import annotations

import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Alert, AlertIncident, User
from app.services import incident_causes, incident_story
from app.services import incidents as svc

router = APIRouter()
STAFF = {"admin", "manager", "engineer"}


def _own(db: Session, incident_id: int, user) -> AlertIncident:
    row = db.query(AlertIncident).filter(AlertIncident.id == incident_id, AlertIncident.org_id == user.org_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return row


def _open(db: Session, incident_id: int, user) -> AlertIncident:
    if user.role not in STAFF:
        raise HTTPException(status_code=403, detail="staff only")
    row = _own(db, incident_id, user)
    if row.status != "open":
        raise HTTPException(status_code=409, detail="This incident is already resolved.")
    return row


def _out(db: Session, row: AlertIncident) -> dict:
    total, uncleared = (db.query(func.count(Alert.id), func.count(Alert.id).filter(Alert.acked.is_(False)))
                        .filter(Alert.incident_id == row.id).one())
    critical = db.query(Alert.id).filter(Alert.incident_id == row.id, Alert.severity == "critical").first() is not None
    person = db.get(User, row.assigned_user_id) if row.assigned_user_id else None
    return {"id": row.id, "title": row.title, "status": row.status, "severity": "critical" if critical else "warning",
            "alerts": total, "uncleared": uncleared, "assigned_to": {"id": person.id, "email": person.email} if person and person.org_id == row.org_id else None,
            "acked_by": row.acked_by, "acked_at": row.acked_at, "created_at": row.created_at, "resolved_at": row.resolved_at}


@router.get("")
def listing(status: Literal["open", "resolved"] = "open", db: Session = Depends(get_db), user=Depends(get_current_user)):
    rows = db.query(AlertIncident).filter(AlertIncident.org_id == user.org_id, AlertIncident.status == status).order_by(AlertIncident.id.desc()).limit(50).all()
    return [_out(db, r) for r in rows]


@router.get("/{incident_id}")
def detail(incident_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    row = _own(db, incident_id, user)
    people = [{"id": u.id, "email": u.email} for u in db.query(User).filter(User.org_id == user.org_id, User.disabled_at.is_(None), User.role.in_(STAFF)).order_by(User.email)]
    story = incident_story.build(db, row) if user.role in STAFF else None  # names approvers and reasons: staff only
    return {**_out(db, row), "people": people, "story": story, "causes": incident_causes.rank(db, row), **svc.timeline(db, row)}


@router.post("/{incident_id}/ack")
def take(incident_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Someone is working on it. The alerts stay open, but stop escalating."""
    row = _open(db, incident_id, user)
    now = dt.datetime.now(dt.timezone.utc)
    row.acked_by, row.acked_at, row.assigned_user_id = user.email, now, user.id
    db.query(Alert).filter(Alert.incident_id == row.id, Alert.escalated_at.is_(None)).update({"escalated_at": now}, synchronize_session=False)
    db.commit()
    emit(db, "incident.acked", {"incident_id": row.id}, actor_of(user), {"org_id": row.org_id}, {"reason": "working on it"})
    return _out(db, row)


class AssignIn(BaseModel):
    user_id: int


@router.post("/{incident_id}/assign")
def assign(incident_id: int, payload: AssignIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    row = _open(db, incident_id, user)
    person = db.query(User).filter(User.id == payload.user_id, User.org_id == user.org_id, User.disabled_at.is_(None), User.role.in_(STAFF)).first()
    if person is None:
        raise HTTPException(status_code=422, detail="Choose a technician in this workspace.")
    row.assigned_user_id, row.notified_at = person.id, dt.datetime.now(dt.timezone.utc)
    db.commit()
    if person.id != user.id:
        svc.notify(db, row, person)
    emit(db, "incident.assigned", {"incident_id": row.id, "user_id": person.id}, actor_of(user), {"org_id": row.org_id}, {"reason": "reassigned"})
    return _out(db, row)


@router.post("/{incident_id}/resolve")
def resolve(incident_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    row = _open(db, incident_id, user)
    row.status, row.resolved_at = "resolved", dt.datetime.now(dt.timezone.utc)
    cleared = db.query(Alert).filter(Alert.incident_id == row.id, Alert.acked.is_(False)).update({"acked": True}, synchronize_session=False)
    db.commit()
    emit(db, "incident.resolved", {"incident_id": row.id, "alerts_cleared": cleared}, actor_of(user), {"org_id": row.org_id}, {"reason": "resolved by a technician"})
    return _out(db, row)


@router.post("/{incident_id}/alerts/{alert_id}/unrelated")
def unrelated(incident_id: int, alert_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    row = _open(db, incident_id, user)
    alert = db.query(Alert).filter(Alert.id == alert_id, Alert.org_id == user.org_id, Alert.incident_id == row.id).first()
    if alert is None:
        raise HTTPException(status_code=404, detail="alert not found on this incident")
    alert.incident_id, alert.no_group = None, True
    db.commit()
    emit(db, "incident.alert_removed", {"incident_id": row.id, "alert_id": alert.id}, actor_of(user), {"org_id": row.org_id}, {"reason": "marked unrelated"})
    return _out(db, row)
