"""ITIL change management with a real workflow.

draft -> submitted -> approved | rejected ; approved -> implemented | failed ; failed -> rolled_back ; rejected -> draft
- Approval needs an admin or manager who is not the requester (separation of duties).
- A high-risk change needs a rollback plan before it can be submitted.
- Implementation is only allowed once approved, and inside the maintenance window when one is set.
- Overlapping windows on the same endpoints are reported as conflicts.
- Outcomes are posted to the linked ticket; every transition is a signed proof record.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import ChangeRequest, Device, Ticket, TicketComment
from app.schemas.schemas import ChangeCreate, ChangeOut, ChangeUpdate
from app.services import change_postcheck

router = APIRouter()

TRANSITIONS = {
    "draft": {"submitted"},
    "submitted": {"approved", "rejected", "draft"},
    "approved": {"implemented", "failed"},
    "rejected": {"draft"},
    "failed": {"rolled_back"},
    "implemented": set(),
    "rolled_back": set(),
}
VALID_STATUS = set(TRANSITIONS)


def _scope(user, org_id: int) -> None:
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")


def _aware(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _validate_links(db: Session, org_id: int, ticket_id: int | None, device_ids: list[int] | None) -> None:
    if ticket_id is not None and not db.query(Ticket).filter(Ticket.id == ticket_id, Ticket.org_id == org_id).first():
        raise HTTPException(status_code=404, detail="ticket not found in organization")
    if device_ids:
        found = {d.id for d in db.query(Device).filter(Device.org_id == org_id, Device.id.in_(device_ids)).all()}
        if found != set(device_ids):
            raise HTTPException(status_code=404, detail="one or more devices are not in this organization")


def conflicts(db: Session, c: ChangeRequest) -> list[dict]:
    """Other approved or submitted changes whose window overlaps this one on a shared endpoint."""
    mine = set(json.loads(c.device_ids or "[]"))
    if not (c.window_start and c.window_end and mine):
        return []
    out = []
    for other in db.query(ChangeRequest).filter(ChangeRequest.org_id == c.org_id, ChangeRequest.id != c.id,
                                                ChangeRequest.status.in_(["submitted", "approved"])).all():
        if not (other.window_start and other.window_end):
            continue
        shared = mine & set(json.loads(other.device_ids or "[]"))
        if shared and _aware(other.window_start) < _aware(c.window_end) and _aware(c.window_start) < _aware(other.window_end):
            out.append({"change_id": other.id, "title": other.title, "status": other.status, "devices": sorted(shared)})
    return out


def _out(db: Session, c: ChangeRequest) -> dict:
    data = ChangeOut.model_validate(c).model_dump()
    data["device_ids"] = json.loads(c.device_ids or "[]")
    data["conflicts"] = conflicts(db, c)
    data["allowed_transitions"] = sorted(TRANSITIONS.get(c.status, set()))
    try:
        detail = json.loads(c.postcheck_detail or "{}")
    except ValueError:
        detail = {}
    data["postcheck"] = {"status": c.postcheck_status, "at": c.postcheck_at, **detail} if c.postcheck_status else None
    data["postcheck_due_at"] = (_aware(c.implemented_at) + change_postcheck.SETTLE) if c.status == "implemented" and not c.postcheck_status and c.implemented_at else None
    return data


@router.get("")
def list_changes(org_id: int, status: str | None = None, limit: int = Query(200, le=1000), db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, org_id)
    q = db.query(ChangeRequest).filter(ChangeRequest.org_id == org_id)
    if status:
        q = q.filter(ChangeRequest.status == status)
    return [_out(db, c) for c in q.order_by(ChangeRequest.created_at.desc()).limit(limit).all()]


@router.post("", status_code=201)
def create_change(payload: ChangeCreate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, payload.org_id)
    _validate_links(db, payload.org_id, payload.ticket_id, payload.device_ids)
    if payload.window_start and payload.window_end and payload.window_end <= payload.window_start:
        raise HTTPException(status_code=422, detail="window_end must be after window_start")
    c = ChangeRequest(org_id=payload.org_id, title=payload.title, description=payload.description, risk=payload.risk,
                      impact=payload.impact, plan=payload.plan, rollback_plan=payload.rollback_plan, ticket_id=payload.ticket_id,
                      device_ids=json.dumps(sorted(set(payload.device_ids))), window_start=payload.window_start,
                      window_end=payload.window_end, requester_id=user.id)
    db.add(c)
    db.commit()
    db.refresh(c)
    emit(db, "change.created", {"id": c.id, "title": c.title, "risk": c.risk, "ticket_id": c.ticket_id},
         actor_of(user), {"org_id": payload.org_id}, {"reason": "change management"})
    return _out(db, c)


@router.post("/{cid}/postcheck")
def run_postcheck(cid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Look at the computers again now, instead of waiting for the automatic check."""
    c = db.query(ChangeRequest).filter(ChangeRequest.id == cid).first()
    if not c:
        raise HTTPException(status_code=404, detail="change not found")
    _scope(user, c.org_id)
    if user.role not in {"admin", "manager", "engineer"}:
        raise HTTPException(status_code=403, detail="staff only")
    if c.status != "implemented":
        raise HTTPException(status_code=409, detail="only a change that has been carried out can be checked")
    change_postcheck.evaluate(db, c, actor_of(user))
    return _out(db, c)


@router.patch("/{cid}")
def update_change(cid: int, payload: ChangeUpdate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    c = db.query(ChangeRequest).filter(ChangeRequest.id == cid).first()
    if not c:
        raise HTTPException(status_code=404, detail="change not found")
    _scope(user, c.org_id)
    if payload.status and payload.status not in VALID_STATUS:
        raise HTTPException(status_code=400, detail=f"invalid status: {payload.status}")
    editable = c.status in {"draft", "rejected"}
    fields = ("title", "description", "risk", "impact", "plan", "rollback_plan", "ticket_id", "window_start", "window_end")
    if any(getattr(payload, f) is not None for f in fields) or payload.device_ids is not None:
        if not editable:
            raise HTTPException(status_code=409, detail=f"a {c.status} change cannot be edited; move it back to draft first")
        _validate_links(db, c.org_id, payload.ticket_id, payload.device_ids)
        for f in fields:
            if getattr(payload, f) is not None:
                setattr(c, f, getattr(payload, f))
        if payload.device_ids is not None:
            c.device_ids = json.dumps(sorted(set(payload.device_ids)))
    if payload.outcome_notes is not None:
        c.outcome_notes = payload.outcome_notes

    if payload.status and payload.status != c.status:
        target = payload.status
        if target not in TRANSITIONS.get(c.status, set()):
            raise HTTPException(status_code=409, detail=f"cannot move a change from {c.status} to {target}")
        now = datetime.now(timezone.utc)
        if target == "submitted" and c.risk == "high" and not (c.rollback_plan or "").strip():
            raise HTTPException(status_code=422, detail="a high-risk change needs a rollback plan before submission")
        if target in {"approved", "rejected"}:
            if user.role not in {"admin", "manager"}:
                raise HTTPException(status_code=403, detail="only an admin or manager can approve or reject changes")
            if user.id == c.requester_id:
                raise HTTPException(status_code=403, detail="separation of duties: the requester cannot approve their own change")
            c.approver_id, c.approved_at = user.id, now if target == "approved" else None
        if target in {"implemented", "failed"}:
            if c.window_start and now < _aware(c.window_start):
                raise HTTPException(status_code=409, detail="the maintenance window has not started")
            if c.window_end and now > _aware(c.window_end) and target == "implemented":
                raise HTTPException(status_code=409, detail="the maintenance window has ended; reschedule the change")
            c.implemented_at = now
        c.status = target
        if c.ticket_id and target in {"approved", "rejected", "implemented", "failed", "rolled_back"}:
            note = f"Change #{c.id} '{c.title}' {target.replace('_', ' ')} by {user.email}."
            if c.outcome_notes and target in {"implemented", "failed", "rolled_back"}:
                note += f" Outcome: {c.outcome_notes[:500]}"
            db.add(TicketComment(ticket_id=c.ticket_id, org_id=c.org_id, author="change-management", body=note, public=False))
        db.commit()
        db.refresh(c)
        emit(db, "change.status", {"id": c.id, "status": c.status, "approver_id": c.approver_id, "ticket_id": c.ticket_id},
             actor_of(user), {"org_id": c.org_id}, {"reason": "change transition"})
    else:
        db.commit()
        db.refresh(c)
    return _out(db, c)
