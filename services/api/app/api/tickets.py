from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import get_args

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import CannedReply, Customer, Device, Ticket, TicketComment, User
from app.schemas.schemas import TicketCategory, TicketCommentCreate, TicketCreate, TicketOut, TicketUpdate
from app.services.plans import includes, org_plan

router = APIRouter()

TRANSITIONS = {
    "open": {"in_progress", "pending", "closed", "cancelled"},
    "in_progress": {"open", "pending", "resolved", "closed", "cancelled"},
    "pending": {"open", "in_progress", "closed", "cancelled"},
    "resolved": {"closed", "open", "in_progress"},
    "closed": {"open"},
    "cancelled": {"open"},
}

SLA_HOURS = {"urgent": 1, "high": 4, "normal": 24, "low": 72}
TICKET_STAFF = ("admin", "manager", "engineer")


def _sla_due(priority: str) -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=SLA_HOURS.get(priority, 24))


def _severity(priority: str, title: str, body: str) -> str:
    if priority == "urgent":
        return "P1"
    if priority == "high":
        return "P2"
    text = f"{title} {body}".lower()
    if any(k in text for k in ("breach", "outage", "down", "offline", "critical", "security")):
        return "P1"
    return "P4" if priority == "low" else "P3"


def _load(db: Session, tid: int) -> Ticket:
    t = db.query(Ticket).filter(Ticket.id == tid).first()
    if not t:
        raise HTTPException(status_code=404, detail="ticket not found")
    return t


def _scope(user, org_id: int) -> None:
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")


def _validate_customer_scope(db: Session, org_id: int, customer_id: int | None) -> None:
    if customer_id is not None and not db.query(Customer).filter(Customer.id == customer_id, Customer.org_id == org_id).first():
        raise HTTPException(status_code=404, detail="customer not found in organization")


def _validate_device_scope(db: Session, org_id: int, device_id: int | None) -> None:
    """Prevent a ticket from being linked to a device in another tenant."""
    if device_id is None:
        return
    if not db.query(Device).filter(Device.id == device_id, Device.org_id == org_id).first():
        raise HTTPException(status_code=404, detail="device not found in organization")


@router.get("", response_model=list[TicketOut])
def list_tickets(
    org_id: int,
    status: str | None = None,
    priority: str | None = None,
    limit: int = Query(100, le=500),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    _scope(user, org_id)
    q = db.query(Ticket).filter(Ticket.org_id == org_id)
    if status:
        q = q.filter(Ticket.status == status)
    if priority:
        q = q.filter(Ticket.priority == priority)
    return q.order_by(Ticket.created_at.desc()).limit(limit).all()


@router.get("/form-options")
def ticket_form_options(db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in TICKET_STAFF:
        raise HTTPException(status_code=403, detail="ticket staff only")
    owners = db.query(User.email).filter(User.org_id == user.org_id, User.disabled_at.is_(None), User.role.in_(TICKET_STAFF)).order_by(User.email).all()
    customers_available = includes(org_plan(db, user.org_id), "psa")
    customers = (db.query(Customer.id, Customer.name).filter(Customer.org_id == user.org_id)
                 .order_by(Customer.name, Customer.id).all()) if customers_available else []
    return {
        "owners": [email for (email,) in owners],
        "customers_available": customers_available,
        "customers": [{"id": customer_id, "name": name} for customer_id, name in customers],
        "categories": list(get_args(TicketCategory)),
        "sla_hours": SLA_HOURS,
    }


class CannedReplyIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=5000)


def _staff(user) -> None:
    if user.role not in TICKET_STAFF:
        raise HTTPException(status_code=403, detail="ticket staff only")


@router.get("/canned-replies")
def list_canned(db: Session = Depends(get_db), user=Depends(get_current_user)):
    _staff(user)
    rows = db.query(CannedReply).filter(CannedReply.org_id == user.org_id).order_by(CannedReply.title, CannedReply.id).limit(200).all()
    return [{"id": r.id, "title": r.title, "body": r.body} for r in rows]


@router.post("/canned-replies", status_code=201)
def add_canned(payload: CannedReplyIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _staff(user)
    if db.query(CannedReply).filter(CannedReply.org_id == user.org_id).count() >= 200:
        raise HTTPException(status_code=422, detail="You have 200 saved replies. Remove one first.")
    row = CannedReply(org_id=user.org_id, title=payload.title, body=payload.body)
    db.add(row)
    db.commit()
    return {"id": row.id, "title": row.title, "body": row.body}


@router.delete("/canned-replies/{reply_id}")
def delete_canned(reply_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _staff(user)
    row = db.query(CannedReply).filter(CannedReply.id == reply_id, CannedReply.org_id == user.org_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="saved reply not found")
    db.delete(row)
    db.commit()
    return {"removed": True}


@router.get("/{tid}", response_model=TicketOut)
def get_ticket(tid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = _load(db, tid)
    _scope(user, t.org_id)
    return t


@router.post("", response_model=TicketOut, status_code=201)
def create_ticket(payload: TicketCreate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, payload.org_id)
    _validate_device_scope(db, payload.org_id, payload.device_id)
    _validate_customer_scope(db, payload.org_id, payload.customer_id)
    assignee = payload.assignee.strip()
    if assignee and not db.query(User.id).filter(User.org_id == payload.org_id, User.disabled_at.is_(None), User.email == assignee,
                                                User.role.in_(TICKET_STAFF)).first():
        raise HTTPException(status_code=422, detail="Choose a ticket owner from this workspace.")
    customer_id = payload.customer_id
    if customer_id is None and payload.device_id is not None:
        device = db.query(Device).filter(Device.id == payload.device_id).first()
        customer_id = device.customer_id if device else None
    t = Ticket(
        org_id=payload.org_id,
        title=payload.title,
        body=payload.body or "",
        priority=payload.priority or "normal",
        severity=_severity(payload.priority or "normal", payload.title, payload.body or ""),
        category=payload.category,
        assignee=assignee,
        device_id=payload.device_id,
        customer_id=customer_id,
        due_at=_sla_due(payload.priority or "normal"),
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    emit(
        db,
        "ticket.created",
        {"title": t.title, "id": t.id, "priority": t.priority},
        actor_of(user),
        {"org_id": t.org_id, "ticket_id": t.id},
        {"reason": "ticket opened"},
    )
    from app.services.automation_engine import evaluate

    evaluate(db, t.org_id, "ticket.opened", {
        "ticket_id": t.id, "priority": t.priority, "status": t.status,
        "category": t.category, "customer_id": t.customer_id, "title": t.title,
    })
    return t


@router.patch("/{tid}", response_model=TicketOut)
def update_ticket(tid: int, payload: TicketUpdate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = _load(db, tid)
    _scope(user, t.org_id)
    if "device_id" in payload.model_fields_set:
        _validate_device_scope(db, t.org_id, payload.device_id)
    if "customer_id" in payload.model_fields_set:
        _validate_customer_scope(db, t.org_id, payload.customer_id)
    if payload.status and payload.status != t.status:
        allowed = TRANSITIONS.get(t.status, set())
        if payload.status not in allowed:
            raise HTTPException(status_code=400, detail="Move this ticket to In progress before resolving it." if payload.status == "resolved" else "Choose an available status for this ticket's current workflow.")
        t.status = payload.status
        emit(
            db,
            "ticket.status",
            {"id": t.id, "status": t.status},
            actor_of(user),
            {"org_id": t.org_id, "ticket_id": t.id},
            {"reason": "status transition"},
        )
        from app.services.automation_engine import evaluate

        evaluate(db, t.org_id, f"ticket.{t.status}", {"ticket_id": t.id, "priority": t.priority, "status": t.status})
    if payload.assignee and payload.assignee.strip() and payload.assignee.strip() != t.assignee and not db.query(User.id).filter(
            User.org_id == t.org_id, User.disabled_at.is_(None), User.email == payload.assignee.strip(), User.role.in_(TICKET_STAFF)).first():
        raise HTTPException(status_code=422, detail="Choose a ticket owner from this workspace.")
    for field in ("title", "body", "priority", "assignee", "due_at", "category"):
        val = getattr(payload, field)
        if val is not None:
            setattr(t, field, val)
    if "device_id" in payload.model_fields_set:
        t.device_id = payload.device_id
    if "customer_id" in payload.model_fields_set:
        t.customer_id = payload.customer_id
    t.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(t)
    return t


@router.post("/{tid}/close", response_model=TicketOut)
def close_ticket(tid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = _load(db, tid)
    _scope(user, t.org_id)
    if t.status == "cancelled":
        raise HTTPException(status_code=400, detail="A cancelled ticket must be reopened before it can be closed.")
    t.status = "closed"
    t.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(t)
    emit(
        db,
        "ticket.closed",
        {"id": t.id},
        actor_of(user),
        {"org_id": t.org_id, "ticket_id": t.id},
        {"reason": "resolved"},
    )
    return t


@router.get("/{tid}/comments")
def list_comments(tid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = _load(db, tid)
    _scope(user, t.org_id)
    rows = db.query(TicketComment).filter(TicketComment.ticket_id == tid).all()
    return [
        {"id": r.id, "ticket_id": r.ticket_id, "author": r.author, "body": r.body, "public": bool(r.public),
         "created_at": r.created_at.isoformat() if r.created_at else None}
        for r in sorted(rows, key=lambda r: r.id)
    ]


@router.post("/{tid}/comments", status_code=201)
def add_comment(tid: int, payload: TicketCommentCreate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = _load(db, tid)
    _scope(user, t.org_id)
    c = TicketComment(
        ticket_id=tid,
        org_id=t.org_id,
        author=user.email,  # who wrote it is who is signed in, never what the request claims
        body=payload.body,
        public=payload.public,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    emit(
        db,
        "ticket.comment",
        {"ticket_id": tid, "comment_id": c.id, "public": c.public},
        actor_of(user),
        {"org_id": t.org_id, "ticket_id": tid},
        {"reason": "comment"},
    )
    return {"id": c.id, "ticket_id": c.ticket_id, "author": c.author, "body": c.body, "public": c.public}
