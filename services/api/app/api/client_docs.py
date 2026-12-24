"""Client documentation: what a technician needs to know about a client, who owns it, and when it was last checked."""
from __future__ import annotations

import datetime as dt
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import ClientDoc, ClientDocLink, Customer, Device, ServiceNode, Site, Ticket, User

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


class LinksIn(BaseModel):
    devices: list[int] = Field(default_factory=list, max_length=100)
    services: list[int] = Field(default_factory=list, max_length=100)
    sites: list[int] = Field(default_factory=list, max_length=100)


def _aware(t: dt.datetime | None) -> dt.datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _require(user, roles: set[str]) -> None:
    if user.role not in roles:
        raise HTTPException(status_code=403, detail="staff only")


def _check(db: Session, user, payload: DocIn) -> None:
    if _SECRET.search(payload.title) or _SECRET.search(payload.body):
        raise HTTPException(status_code=422, detail="This looks like it contains a password or key. Save that in the Vault and write which Vault entry to use here.")
    if payload.owner_id is not None and not db.query(User.id).filter(User.id == payload.owner_id, User.org_id == user.org_id, User.disabled_at.is_(None), User.role.in_(STAFF)).first():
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
    return dict(db.query(User.id, User.email).filter(User.org_id == org_id, User.disabled_at.is_(None), User.role.in_(STAFF)).all())


def _targets(db: Session, org_id: int, customer: Customer) -> dict:
    """What a page for this client can be linked to: its computers, and the services on them or on none."""
    devices = db.query(Device.id, Device.hostname).filter(Device.org_id == org_id, Device.customer_id == customer.id).order_by(Device.hostname).all()
    ids = [i for i, _ in devices]
    nodes = db.query(ServiceNode).filter(ServiceNode.org_id == org_id, or_(ServiceNode.device_id.in_(ids), ServiceNode.device_id.is_(None)) if ids else ServiceNode.device_id.is_(None)).order_by(ServiceNode.name).all()
    sites = db.query(Site.id, Site.name).filter(Site.org_id == org_id, Site.customer_id == customer.id).order_by(Site.name).all()
    return {"devices": [{"id": i, "name": h} for i, h in devices], "services": [{"id": n.id, "name": n.name} for n in nodes],
            "sites": [{"id": i, "name": n} for i, n in sites]}


def _link_names(db: Session, org_id: int, doc_ids: list[int]) -> dict[int, dict]:
    found: dict[int, dict] = {i: {"devices": [], "services": [], "sites": []} for i in doc_ids}
    if not doc_ids:
        return found
    links = db.query(ClientDocLink).filter(ClientDocLink.org_id == org_id, ClientDocLink.doc_id.in_(doc_ids)).all()
    hosts = dict(db.query(Device.id, Device.hostname).filter(Device.org_id == org_id, Device.id.in_({l.device_id for l in links if l.device_id})).all()) if links else {}
    names = dict(db.query(ServiceNode.id, ServiceNode.name).filter(ServiceNode.org_id == org_id, ServiceNode.id.in_({l.node_id for l in links if l.node_id})).all()) if links else {}
    places = dict(db.query(Site.id, Site.name).filter(Site.org_id == org_id, Site.id.in_({l.site_id for l in links if l.site_id})).all()) if links else {}
    for link in links:
        if link.site_id in places:
            found[link.doc_id]["sites"].append({"id": link.site_id, "name": places[link.site_id]})
        if link.device_id in hosts:
            found[link.doc_id]["devices"].append({"id": link.device_id, "name": hosts[link.device_id]})
        if link.node_id in names:
            found[link.doc_id]["services"].append({"id": link.node_id, "name": names[link.node_id]})
    return found


def _listing(db: Session, user, customer: Customer, device_id: int | None = None) -> dict:
    now = dt.datetime.now(dt.timezone.utc)
    people = _people(db, user.org_id)
    rows = db.query(ClientDoc).filter(ClientDoc.org_id == user.org_id, ClientDoc.customer_id == customer.id).order_by(ClientDoc.title, ClientDoc.id).all()
    links = _link_names(db, user.org_id, [r.id for r in rows])
    relevant = {d["id"] for d in _attached(db, user.org_id, [device_id])} if device_id else set()
    docs = [{**_out(r, people, now), "links": links[r.id], "relevant": r.id in relevant} for r in rows]
    docs.sort(key=lambda d: not d["relevant"])
    return {"client": {"id": customer.id, "name": customer.name}, "can_edit": user.role in STAFF, "can_delete": user.role in {"admin", "manager"},
            "docs": docs, "people": [{"id": i, "email": e} for i, e in sorted(people.items(), key=lambda x: x[1])],
            "templates": TEMPLATES, "targets": _targets(db, user.org_id, customer)}


def _attached(db: Session, org_id: int, device_ids: list[int], node_ids: list[int] | None = None) -> list[dict]:
    """Pages linked to these computers, to the sites they are at, to services running on them, or to these services."""
    on_them = [n for (n,) in db.query(ServiceNode.id).filter(ServiceNode.org_id == org_id, ServiceNode.device_id.in_(device_ids)).all()] if device_ids else []
    wanted = set(on_them) | set(node_ids or [])
    at = db.query(Device.site_id, Device.customer_id).filter(Device.org_id == org_id, Device.id.in_(device_ids), Device.site_id.isnot(None)).all() if device_ids else []
    # A computer moved to another client can still carry the old site, so the site must belong to its current client.
    places = {s.id: s.name for s in db.query(Site).filter(Site.org_id == org_id, Site.id.in_([i for i, _ in at])).all() if (s.id, s.customer_id) in set(at)} if at else {}
    cond = []
    if places:
        cond.append(ClientDocLink.site_id.in_(places))
    if device_ids:
        cond.append(ClientDocLink.device_id.in_(device_ids))
    if wanted:
        cond.append(ClientDocLink.node_id.in_(wanted))
    if not cond:
        return []
    links = db.query(ClientDocLink).filter(ClientDocLink.org_id == org_id, or_(*cond)).all()
    names = dict(db.query(ServiceNode.id, ServiceNode.name).filter(ServiceNode.org_id == org_id, ServiceNode.id.in_({l.node_id for l in links if l.node_id})).all()) if links else {}
    hosts = dict(db.query(Device.id, Device.hostname).filter(Device.org_id == org_id, Device.id.in_({l.device_id for l in links if l.device_id})).all()) if links else {}
    docs = {d.id: d for d in db.query(ClientDoc).filter(ClientDoc.org_id == org_id, ClientDoc.id.in_({l.doc_id for l in links})).all()} if links else {}
    now = dt.datetime.now(dt.timezone.utc)
    people = _people(db, org_id)
    out: dict[int, dict] = {}
    for link in sorted(links, key=lambda l: l.id):
        doc = docs.get(link.doc_id)
        if doc is None:
            continue
        why = f"linked to {hosts[link.device_id]}" if link.device_id in hosts else f"linked to the service {names[link.node_id]}" if link.node_id in names else f"linked to the site {places[link.site_id]}" if link.site_id in places else ""
        entry = out.setdefault(doc.id, {**_out(doc, people, now), "because": []})
        if why and why not in entry["because"]:
            entry["because"].append(why)
    return sorted(out.values(), key=lambda d: d["title"].lower())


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
    return _listing(db, user, _customer(db, user, customer_id), ticket.device_id)


@router.get("/computers/{device_id}")
def for_computer(device_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Everything written down about this computer, and about the services that run on it."""
    _require(user, READERS)
    if not db.query(Device.id).filter(Device.id == device_id, Device.org_id == user.org_id).first():
        raise HTTPException(status_code=404, detail="computer not found")
    return {"docs": _attached(db, user.org_id, [device_id])}


@router.get("/services/{node_id}")
def for_service(node_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _require(user, READERS)
    node = db.query(ServiceNode).filter(ServiceNode.id == node_id, ServiceNode.org_id == user.org_id).first()
    if node is None:
        raise HTTPException(status_code=404, detail="service not found")
    return {"docs": _attached(db, user.org_id, [node.device_id] if node.device_id else [], [node.id])}


@router.put("/{doc_id}/links")
def set_links(doc_id: int, payload: LinksIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Replace what this page is linked to. A page for one client can only be linked to that client's computers and services."""
    _require(user, STAFF)
    row = _own(db, user, doc_id)
    customer = db.get(Customer, row.customer_id)
    allowed = _targets(db, user.org_id, customer)
    ok_devices, ok_services, ok_sites = ({x["id"] for x in allowed[k]} for k in ("devices", "services", "sites"))
    devices, services, sites = sorted(set(payload.devices)), sorted(set(payload.services)), sorted(set(payload.sites))
    if set(devices) - ok_devices or set(services) - ok_services or set(sites) - ok_sites:
        raise HTTPException(status_code=422, detail=f"A page for {customer.name} can only be linked to {customer.name}'s own computers, services and sites.")
    db.query(ClientDocLink).filter(ClientDocLink.doc_id == row.id).delete(synchronize_session=False)
    db.add_all([ClientDocLink(org_id=user.org_id, doc_id=row.id, device_id=i) for i in devices] + [ClientDocLink(org_id=user.org_id, doc_id=row.id, node_id=i) for i in services]
               + [ClientDocLink(org_id=user.org_id, doc_id=row.id, site_id=i) for i in sites])
    emit(db, "client.doc.linked", {"doc_id": row.id, "devices": devices, "services": services, "sites": sites}, actor_of(user), {"org_id": user.org_id}, {"reason": "client documentation"})
    db.commit()
    return {"links": _link_names(db, user.org_id, [row.id])[row.id]}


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
