"""Client documentation: what a technician needs to know about a client, who owns it, and when it was last checked."""
from __future__ import annotations

import datetime as dt
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import ClientDoc, Customer, Device, Ticket, User

router = APIRouter()
STAFF = {"admin", "manager", "engineer"}
READERS = STAFF | {"auditor"}

TEMPLATES = [
    {"title": "Internet and network", "body": "Internet provider and account number:\nSupport number for the provider:\nRouter or firewall, and where it is:\nSwitches, and where they are:\nWhat to check first when the internet is down:"},
    {"title": "Wi-Fi", "body": "Network names and who each is for:\nAccess points, and where they are:\nHow a new device gets on:\nVault entry that holds the Wi-Fi password:"},
    {"title": "Email and Microsoft 365", "body": "Email domain:\nWho can approve a new mailbox:\nLicences in use:\nShared mailboxes and who should have them:\nVault entry for the admin account:"},
    {"title": "Backups", "body": "What is backed up:\nWhat is NOT backed up:\nWhere the copies are kept:\nWho to tell before a restore:\nSteps for the most common restore:"},
    {"title": "Printers and scanners", "body": "Printers, their locations and addresses:\nSupplier or service contract:\nWhere scans go:\nKnown problems and what fixes them:"},
    {"title": "New starter", "body": "Who can request a new starter:\nAccounts to create:\nApps to install:\nGroups and shared folders:\nEquipment to hand over:"},
    {"title": "Someone leaving", "body": "Who can confirm someone has left:\nAccounts to disable, in order:\nWho gets their email and files:\nEquipment to collect:\nShared passwords to change:"},
    {"title": "Emergency and after hours", "body": "Who to call first at the client:\nWho to call if they do not answer:\nAlarm, door or building access:\nSystems that cannot be down, in order of importance:"},
    {"title": "Business app", "body": "App name and what the client uses it for:\nVendor support number and contract:\nWhere it runs:\nHow to tell it is working:\nHow to restart it safely:"},
]
_UNFILLED = {t["body"].strip() for t in TEMPLATES}
# A label such as "password:" followed by a value. References to where a password is kept are allowed.
_SECRET = re.compile(r"(?im)\b(pass(?:word|wd|code|phrase)?|pwd|pin|secret|api[ _-]?key)\s*(?:is|[:=])[ \t]*(?!(?:in|see|ask|stored|kept|the vault|vault)\b)\S+")


class DocIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=1, max_length=50000)
    owner_id: int | None = None
    review_every_days: int = Field(default=180, ge=7, le=1095)


class DocUpdate(DocIn):
    version: int


class VerifyIn(BaseModel):
    version: int


def _aware(t: dt.datetime | None) -> dt.datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _require(user, roles: set[str]) -> None:
    if user.role not in roles:
        raise HTTPException(status_code=403, detail="staff only")


def _check(db: Session, user, payload: DocIn) -> None:
    if _SECRET.search(payload.title) or _SECRET.search(payload.body):
        raise HTTPException(status_code=422, detail="This looks like it contains a password or key. Save that in the Vault and write which Vault entry to use here.")
    if payload.owner_id is not None and not db.query(User.id).filter(User.id == payload.owner_id, User.org_id == user.org_id, User.role.in_(STAFF)).first():
        raise HTTPException(status_code=422, detail="The owner must be a technician in this workspace.")


def _out(row: ClientDoc, people: dict[int, str], now: dt.datetime) -> dict:
    verified = _aware(row.verified_at)
    due = verified + dt.timedelta(days=row.review_every_days) if verified else None
    status = "unchecked" if verified is None else "stale" if due <= now else "current"
    return {"id": row.id, "customer_id": row.customer_id, "title": row.title, "body": row.body, "owner_id": row.owner_id,
            "owner": people.get(row.owner_id, "") if row.owner_id else "", "review_every_days": row.review_every_days, "version": row.version,
            "status": status, "verified_at": verified, "verified_by": row.verified_by, "review_due": due,
            "updated_at": _aware(row.updated_at), "updated_by": row.updated_by}


def _people(db: Session, org_id: int) -> dict[int, str]:
    return dict(db.query(User.id, User.email).filter(User.org_id == org_id, User.role.in_(STAFF)).all())


def _listing(db: Session, user, customer: Customer) -> dict:
    now = dt.datetime.now(dt.timezone.utc)
    people = _people(db, user.org_id)
    rows = db.query(ClientDoc).filter(ClientDoc.org_id == user.org_id, ClientDoc.customer_id == customer.id).order_by(ClientDoc.title, ClientDoc.id).all()
    return {"client": {"id": customer.id, "name": customer.name}, "can_edit": user.role in STAFF, "can_delete": user.role in {"admin", "manager"},
            "docs": [_out(r, people, now) for r in rows], "people": [{"id": i, "email": e} for i, e in sorted(people.items(), key=lambda x: x[1])],
            "templates": TEMPLATES}


def _customer(db: Session, user, customer_id: int) -> Customer:
    row = db.query(Customer).filter(Customer.id == customer_id, Customer.org_id == user.org_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="client not found")
    return row


def _own(db: Session, user, doc_id: int) -> ClientDoc:
    row = db.query(ClientDoc).filter(ClientDoc.id == doc_id, ClientDoc.org_id == user.org_id).with_for_update().first()
    if row is None:
        raise HTTPException(status_code=404, detail="document not found")
    return row


@router.get("/clients/{customer_id}")
def for_client(customer_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _require(user, READERS)
    return _listing(db, user, _customer(db, user, customer_id))


@router.get("/tickets/{ticket_id}")
def for_ticket(ticket_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Documentation for the ticket's client, or for the client who owns the ticket's computer."""
    _require(user, READERS)
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id, Ticket.org_id == user.org_id).first()
    if ticket is None:
        raise HTTPException(status_code=404, detail="ticket not found")
    customer_id = ticket.customer_id
    if customer_id is None and ticket.device_id is not None:
        customer_id = db.query(Device.customer_id).filter(Device.id == ticket.device_id, Device.org_id == user.org_id).scalar()
    if customer_id is None:
        return {"client": None, "docs": []}
    return _listing(db, user, _customer(db, user, customer_id))


@router.post("/clients/{customer_id}", status_code=201)
def create(customer_id: int, payload: DocIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _require(user, STAFF)
    customer = _customer(db, user, customer_id)
    _check(db, user, payload)
    row = ClientDoc(org_id=user.org_id, customer_id=customer.id, updated_by=user.email, **payload.model_dump())
    db.add(row)
    db.flush()
    emit(db, "client.doc.created", {"doc_id": row.id, "customer_id": customer.id}, actor_of(user), {"org_id": user.org_id}, {"reason": "client documentation"})
    db.commit()
    return _out(row, _people(db, user.org_id), dt.datetime.now(dt.timezone.utc))


@router.put("/{doc_id}")
def update(doc_id: int, payload: DocUpdate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _require(user, STAFF)
    row = _own(db, user, doc_id)
    _check(db, user, payload)
    if payload.version != row.version:
        raise HTTPException(status_code=409, detail="Someone else changed this page while you were editing. Reload it and add your changes again.")
    text_changed = (payload.title, payload.body) != (row.title, row.body)
    for key, value in payload.model_dump(exclude={"version"}).items():
        setattr(row, key, value)
    if text_changed:
        row.version += 1
        row.verified_at, row.verified_by = None, ""
        row.updated_at, row.updated_by = dt.datetime.now(dt.timezone.utc), user.email
    emit(db, "client.doc.updated", {"doc_id": row.id, "version": row.version}, actor_of(user), {"org_id": user.org_id}, {"reason": "client documentation"})
    db.commit()
    return _out(row, _people(db, user.org_id), dt.datetime.now(dt.timezone.utc))


@router.post("/{doc_id}/verify")
def verify(doc_id: int, payload: VerifyIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Record that someone read this version and it is still true."""
    _require(user, STAFF)
    row = _own(db, user, doc_id)
    if payload.version != row.version:
        raise HTTPException(status_code=409, detail="This page changed since you opened it. Reload and read the new version first.")
    if row.body.strip() in _UNFILLED:
        raise HTTPException(status_code=422, detail="This page is still the empty template. Fill it in before marking it as checked.")
    row.verified_at, row.verified_by = dt.datetime.now(dt.timezone.utc), user.email
    emit(db, "client.doc.verified", {"doc_id": row.id, "version": row.version}, actor_of(user), {"org_id": user.org_id}, {"reason": "checked as current"})
    db.commit()
    return _out(row, _people(db, user.org_id), dt.datetime.now(dt.timezone.utc))


@router.delete("/{doc_id}", status_code=204)
def delete(doc_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _require(user, {"admin", "manager"})
    row = _own(db, user, doc_id)
    emit(db, "client.doc.deleted", {"doc_id": row.id, "customer_id": row.customer_id}, actor_of(user), {"org_id": user.org_id}, {"reason": "client documentation"})
    db.delete(row)
    db.commit()
