"""Customer portal: revocable, expiring links that let a client contact follow their tickets and invoices."""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import logging
import secrets
from email.message import EmailMessage

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.db import SessionLocal, get_db
from app.core.proof import emit
from app.core.security import SlidingWindowLimiter, actor_of, get_current_user
from app.core.workspace import bind
from app.models.models import Alert, Contact, Customer, Device, Invoice, Org, PortalHelpChat, PortalLink, Quote, Ticket, TicketComment
from app.services import password_reset, portal_help

router = APIRouter()
public_limiter = SlidingWindowLimiter(60, 60)
help_limiter = SlidingWindowLimiter(20, 900)  # messages per contact: each one costs a model call
HELP_PER_DAY = 10
STAFF = {"admin", "manager", "engineer"}


class LinkIn(BaseModel):
    customer_id: int
    contact_email: str = Field(min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    days: int = Field(default=30, ge=1, le=365)


class PortalTicketIn(BaseModel):
    title: str = Field(min_length=3, max_length=500)
    body: str = Field(default="", max_length=20000)
    priority: str = Field(default="normal", pattern="^(low|normal|high|urgent)$")
    device_id: int | None = None
    problem: str = Field(default="", pattern="^(|disk_space|service_stopped)$")


def _context_note(db: Session, device: Device) -> str:
    """What a technician would otherwise have to look up first. Internal: never shown in the portal."""
    seen = _aware(device.last_seen).strftime("%Y-%m-%d %H:%M UTC") if device.last_seen else "never"
    lines = [f"Computer: {device.hostname} ({device.os or 'unknown system'}), last checked in {seen}.",
             f"Last reported use: disk {device.disk or 0:.0f}%, memory {device.mem or 0:.0f}%, CPU {device.cpu or 0:.0f}%.",
             "Restart pending." if device.reboot_required else "No restart pending."]
    alerts = db.query(Alert).filter(Alert.org_id == device.org_id, Alert.device_id == device.id, Alert.acked.is_(False)).order_by(Alert.id.desc()).limit(5).all()
    lines += [f"Open alert: {a.message[:300]}" for a in alerts] or ["No open alerts for this computer."]
    return "\n".join(lines)


class PortalCommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=20000)


def _aware(value: dt.datetime) -> dt.datetime:
    return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def _link_out(row: PortalLink) -> dict:
    expired = _aware(row.expires_at) <= dt.datetime.now(dt.timezone.utc)
    return {"id": row.id, "customer_id": row.customer_id, "contact_email": row.contact_email, "expires_at": _aware(row.expires_at),
        "revoked": row.revoked, "active": not row.revoked and not expired, "created_at": row.created_at}


@router.post("/links", status_code=201)
def create_link(payload: LinkIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in STAFF:
        raise HTTPException(status_code=403, detail="staff only")
    customer = db.query(Customer).filter(Customer.id == payload.customer_id, Customer.org_id == user.org_id).first()
    if not customer:
        raise HTTPException(status_code=404, detail="customer not found")
    token = secrets.token_urlsafe(32)
    row = PortalLink(org_id=user.org_id, customer_id=customer.id, contact_email=payload.contact_email.lower(),
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=payload.days))
    db.add(row)
    db.commit()
    emit(db, "portal.link.created", {"id": row.id, "customer_id": customer.id, "contact_email": row.contact_email, "days": payload.days},
        actor_of(user), {"org_id": user.org_id}, {"reason": "grant customer portal access"})
    # The token sits in the URL fragment, which browsers never send to servers or put in referrers.
    return {**_link_out(row), "token": token, "path": f"/portal#{token}"}


request_limiter = SlidingWindowLimiter(5, 900)
EMAIL_SENT = {"detail": "If that address belongs to a customer contact, a sign-in link is on its way."}
MAGIC_LINK_HOURS = 24


class AccessRequestIn(BaseModel):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _email_links(email: str) -> None:
    """Runs after the response, so timing does not reveal whether the address is known."""
    with SessionLocal() as db:
        for contact in db.query(Contact).filter(func.lower(Contact.email) == email).limit(5).all():
            token = secrets.token_urlsafe(32)
            row = PortalLink(org_id=contact.org_id, customer_id=contact.customer_id, contact_email=email,
                token_hash=hashlib.sha256(token.encode()).hexdigest(),
                expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=MAGIC_LINK_HOURS))
            db.add(row)
            db.commit()
            message = EmailMessage()
            message["Subject"] = "Your support portal sign-in link"
            message["From"] = password_reset.settings.smtp_from or password_reset.settings.smtp_user
            message["To"] = email
            message.set_content(f"Use this link within {MAGIC_LINK_HOURS} hours to open your support portal:\n"
                f"{password_reset.settings.web_url.rstrip('/')}/portal#{token}\n\nIf you did not ask for it, ignore this message.")
            try:
                password_reset.deliver(message)
            except Exception as exc:  # noqa: BLE001 - never leaks to the caller
                row.revoked = True
                db.commit()
                logging.getLogger("proofos").warning("portal sign-in email failed: %s", type(exc).__name__)
                continue
            emit(db, "portal.link.emailed", {"id": row.id, "customer_id": row.customer_id},
                {"actor_id": f"portal:{row.id}:{email}", "actor_type": "customer"}, {"org_id": row.org_id},
                {"reason": "customer requested a sign-in link"})


@router.post("/request-link", status_code=202)
def request_link(payload: AccessRequestIn, request: Request, background: BackgroundTasks):
    """Public. A known customer contact gets a 24-hour portal link by email; the reply is the same for everyone."""
    email = payload.email.strip().lower()
    client = request.client.host if request.client else "?"
    if not (request_limiter.allow(f"ip:{client}") and request_limiter.allow(f"email:{email}")):
        raise HTTPException(status_code=429, detail="too many requests; try again later")
    if not password_reset.email_delivery_configured():
        raise HTTPException(status_code=503, detail="email sign-in is not set up; ask your provider for a portal link")
    background.add_task(_email_links, email)
    return EMAIL_SENT


@router.get("/links")
def list_links(customer_id: int | None = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(PortalLink).filter(PortalLink.org_id == user.org_id)
    if customer_id:
        q = q.filter(PortalLink.customer_id == customer_id)
    return [_link_out(r) for r in q.order_by(PortalLink.id.desc()).limit(200).all()]


@router.post("/links/{link_id}/revoke")
def revoke_link(link_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in STAFF:
        raise HTTPException(status_code=403, detail="staff only")
    row = db.query(PortalLink).filter(PortalLink.id == link_id, PortalLink.org_id == user.org_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="portal link not found")
    row.revoked = True
    db.commit()
    emit(db, "portal.link.revoked", {"id": row.id}, actor_of(user), {"org_id": user.org_id}, {"reason": "revoke customer portal access"})
    return _link_out(row)


def portal_session(request: Request, x_portal_token: str = Header(default="", max_length=128), db: Session = Depends(get_db)) -> PortalLink:
    client = request.client.host if request.client else "?"
    if not public_limiter.allow(client):
        raise HTTPException(status_code=429, detail="too many requests")
    digest = hashlib.sha256(x_portal_token.encode()).hexdigest()
    row = db.query(PortalLink).filter(PortalLink.token_hash == digest).first() if x_portal_token else None
    if not row or not hmac.compare_digest(row.token_hash, digest) or row.revoked or _aware(row.expires_at) <= dt.datetime.now(dt.timezone.utc):
        raise HTTPException(status_code=401, detail="this portal link is invalid, expired or revoked")
    bind(db, row.org_id)
    return row


def _actor(link: PortalLink) -> dict:
    return {"actor_id": f"portal:{link.id}:{link.contact_email}", "actor_type": "customer"}


def _ticket_out(t: Ticket) -> dict:
    return {"id": t.id, "title": t.title, "body": t.body, "status": t.status, "priority": t.priority,
        "due_at": t.due_at, "created_at": t.created_at, "updated_at": t.updated_at}


def _own_ticket(db: Session, link: PortalLink, ticket_id: int) -> Ticket:
    t = db.query(Ticket).filter(Ticket.id == ticket_id, Ticket.org_id == link.org_id, Ticket.customer_id == link.customer_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="ticket not found")
    return t


@router.get("/me")
def me(link: PortalLink = Depends(portal_session), db: Session = Depends(get_db)):
    customer = db.get(Customer, link.customer_id)
    tickets = db.query(Ticket).filter(Ticket.org_id == link.org_id, Ticket.customer_id == link.customer_id).order_by(Ticket.id.desc()).limit(200).all()
    invoices = db.query(Invoice).filter(Invoice.org_id == link.org_id, Invoice.customer_id == link.customer_id).order_by(Invoice.period.desc()).limit(36).all()
    org = db.get(Org, link.org_id)
    quotes = db.query(Quote).filter(Quote.org_id == link.org_id, Quote.customer_id == link.customer_id, Quote.status != "withdrawn").order_by(Quote.id.desc()).limit(36).all()
    computers = db.query(Device).filter(Device.org_id == link.org_id, Device.customer_id == link.customer_id).order_by(Device.hostname).limit(500).all()
    return {"payment": {"link": org.payment_link, "instructions": org.payment_instructions},
        "computers": [{"id": d.id, "hostname": d.hostname} for d in computers],
        "quotes": [{"id": q.id, "title": q.title, "total": q.total, "lines": json.loads(q.lines or "[]"), "status": q.status} for q in quotes],
        "help": customer.portal_help,
        "customer": {"id": customer.id, "name": customer.name}, "contact_email": link.contact_email, "expires_at": _aware(link.expires_at),
        "tickets": [_ticket_out(t) for t in tickets],
        "invoices": [{"id": i.id, "period": i.period, "total": i.total, "lines": json.loads(i.lines or "[]"), "proof_id": i.proof_id,
            "created_at": i.created_at, "paid_at": i.paid_at} for i in invoices]}


@router.get("/tickets/{ticket_id}")
def ticket(ticket_id: int, link: PortalLink = Depends(portal_session), db: Session = Depends(get_db)):
    t = _own_ticket(db, link, ticket_id)
    comments = db.query(TicketComment).filter(TicketComment.ticket_id == t.id, TicketComment.public.is_(True)).order_by(TicketComment.id).all()
    return {**_ticket_out(t), "comments": [{"id": c.id, "author": c.author, "body": c.body, "created_at": c.created_at} for c in comments]}


@router.post("/tickets", status_code=201)
def open_ticket(payload: PortalTicketIn, link: PortalLink = Depends(portal_session), db: Session = Depends(get_db)):
    from app.api.tickets import _severity, _sla_due

    device = None
    if payload.device_id is not None:
        device = db.query(Device).filter(Device.id == payload.device_id, Device.org_id == link.org_id, Device.customer_id == link.customer_id).first()
        if not device:
            raise HTTPException(status_code=404, detail="computer not found")
    t = Ticket(org_id=link.org_id, customer_id=link.customer_id, requester_email=link.contact_email, title=payload.title,
        device_id=device.id if device else None, category=payload.problem if device and payload.problem else "general",
        body=payload.body, priority=payload.priority, severity=_severity(payload.priority, payload.title, payload.body),
        due_at=_sla_due(payload.priority))
    db.add(t)
    db.flush()
    if device is not None:
        db.add(TicketComment(ticket_id=t.id, org_id=link.org_id, author="ProofOS", public=False, body=_context_note(db, device)))
    db.commit()
    emit(db, "ticket.created", {"title": t.title, "id": t.id, "priority": t.priority, "via": "portal"}, _actor(link),
        {"org_id": link.org_id, "ticket_id": t.id}, {"reason": "customer opened ticket in portal"})
    from app.services.automation_engine import evaluate

    evaluate(db, t.org_id, "ticket.opened", {"ticket_id": t.id, "priority": t.priority, "status": t.status})
    return _ticket_out(t)


@router.post("/tickets/{ticket_id}/comments", status_code=201)
def comment(ticket_id: int, payload: PortalCommentIn, link: PortalLink = Depends(portal_session), db: Session = Depends(get_db)):
    t = _own_ticket(db, link, ticket_id)
    c = TicketComment(ticket_id=t.id, org_id=link.org_id, author=link.contact_email, body=payload.body, public=True)
    db.add(c)
    if t.status in {"resolved", "pending"}:
        t.status = "open"
    db.commit()
    emit(db, "ticket.comment", {"ticket_id": t.id, "comment_id": c.id, "public": True, "via": "portal"}, _actor(link),
        {"org_id": link.org_id, "ticket_id": t.id}, {"reason": "customer reply in portal"})
    return {"id": c.id, "author": c.author, "body": c.body, "created_at": c.created_at}


class PortalQuoteDecision(BaseModel):
    accept: bool


@router.post("/quotes/{quote_id}/decision")
def decide_quote(quote_id: int, payload: PortalQuoteDecision, link: PortalLink = Depends(portal_session), db: Session = Depends(get_db)):
    q = db.query(Quote).filter(Quote.id == quote_id, Quote.org_id == link.org_id, Quote.customer_id == link.customer_id,
                               Quote.status != "withdrawn").with_for_update().first()
    if not q:
        raise HTTPException(status_code=404, detail="quote not found")
    if q.status != "sent":
        raise HTTPException(status_code=409, detail=f"this quote was already {q.status}")
    q.status = "accepted" if payload.accept else "declined"
    q.decided_at, q.decided_by = dt.datetime.now(dt.timezone.utc), link.contact_email
    db.commit()
    from app.api.billing import _lines_digest

    record = emit(db, f"billing.quote.{q.status}", {"quote_id": q.id, "title": q.title, "total": q.total, "decided_by": link.contact_email,
        "lines_sha256": _lines_digest(json.loads(q.lines or "[]"))}, _actor(link), {"org_id": link.org_id}, {"reason": "customer decision in portal"})
    q.proof_id = record.id
    db.commit()
    return {"id": q.id, "status": q.status}


# ------------------------------------------------------------ Vybe help for the client's own staff
class HelpIn(BaseModel):
    message: str = Field(min_length=2, max_length=portal_help.MAX_MESSAGE)
    chat_id: int | None = None
    device_id: int | None = None


class HelpFinishIn(BaseModel):
    solved: bool


class HelpSettingIn(BaseModel):
    enabled: bool


def _help_on(db: Session, link: PortalLink) -> None:
    on = db.query(Customer.portal_help).filter(Customer.id == link.customer_id, Customer.org_id == link.org_id).scalar()
    if not on:
        raise HTTPException(status_code=403, detail="help chat is not switched on for your company")


def _own_chat(db: Session, link: PortalLink, chat_id: int) -> PortalHelpChat:
    """A chat belongs to the person who started it, not to everyone at the company."""
    row = db.query(PortalHelpChat).filter(PortalHelpChat.id == chat_id, PortalHelpChat.org_id == link.org_id,
        PortalHelpChat.customer_id == link.customer_id, PortalHelpChat.contact_email == link.contact_email).with_for_update().first()
    if row is None:
        raise HTTPException(status_code=404, detail="conversation not found")
    if row.status != "open":
        raise HTTPException(status_code=409, detail="this conversation is finished; start a new one")
    return row


def _chat_out(row: PortalHelpChat) -> dict:
    return {"id": row.id, "messages": json.loads(row.messages), "status": row.status, "urgent": row.urgent, "ticket_id": row.ticket_id,
            "contact_email": row.contact_email, "computer": row.computer, "updated_at": _aware(row.updated_at)}


@router.post("/help")
def help_message(payload: HelpIn, link: PortalLink = Depends(portal_session), db: Session = Depends(get_db)):
    _help_on(db, link)
    if not help_limiter.allow(f"{link.org_id}:{link.customer_id}:{link.contact_email}"):
        raise HTTPException(status_code=429, detail="too many messages; wait a few minutes or open a ticket")
    now = dt.datetime.now(dt.timezone.utc)
    if payload.chat_id is None:
        started = db.query(func.count(PortalHelpChat.id)).filter(PortalHelpChat.org_id == link.org_id,
            PortalHelpChat.contact_email == link.contact_email, PortalHelpChat.created_at >= now - dt.timedelta(days=1)).scalar()
        if started >= HELP_PER_DAY:
            raise HTTPException(status_code=429, detail="that is a lot of conversations for one day; please open a ticket instead")
        device = None
        if payload.device_id is not None:
            device = db.query(Device).filter(Device.id == payload.device_id, Device.org_id == link.org_id,
                                             Device.customer_id == link.customer_id).first()
            if not device:
                raise HTTPException(status_code=404, detail="computer not found")
        row = PortalHelpChat(org_id=link.org_id, customer_id=link.customer_id, contact_email=link.contact_email, messages="[]",
            device_id=device.id if device else None, computer=f"{device.hostname} ({device.os or 'unknown system'})" if device else "")
        db.add(row)
        db.flush()
    else:
        row = _own_chat(db, link, payload.chat_id)
    history, message = json.loads(row.messages), portal_help.mask(payload.message.strip())
    if sum(1 for m in history if m["from"] == "you") >= portal_help.MAX_TURNS:
        raise HTTPException(status_code=409, detail=portal_help.LIMIT)
    chat_id, org_id, computer = row.id, row.org_id, row.computer
    db.commit()  # no row lock or transaction is held while the model thinks
    reply, kind = portal_help.answer(org_id, history, message, computer)
    row = _own_chat(db, link, chat_id)
    row.messages = json.dumps([*json.loads(row.messages), {"from": "you", "text": message}, {"from": "vybe", "text": reply}])
    row.urgent = row.urgent or kind == "emergency"
    row.updated_at = now
    db.commit()
    return {**_chat_out(row), "kind": kind}


@router.post("/help/{chat_id}/finish")
def help_finish(chat_id: int, payload: HelpFinishIn, link: PortalLink = Depends(portal_session), db: Session = Depends(get_db)):
    """Solved: keep the record. Not solved: open a ticket that carries the whole conversation."""
    _help_on(db, link)
    row = _own_chat(db, link, chat_id)
    messages = json.loads(row.messages)
    first = next((m["text"] for m in messages if m["from"] == "you"), "")
    if not first:
        raise HTTPException(status_code=409, detail="say what is wrong first")
    row.status, row.updated_at = "solved" if payload.solved else "sent", dt.datetime.now(dt.timezone.utc)
    if payload.solved:
        db.commit()
        emit(db, "portal.help.solved", {"chat_id": row.id, "customer_id": row.customer_id}, _actor(link), {"org_id": link.org_id},
             {"reason": "customer said the problem is solved"})
        return _chat_out(row)
    ticket = open_ticket(PortalTicketIn(title=f"Help needed: {' '.join(first.split())}"[:200], body=portal_help.transcript(messages),
        priority="urgent" if row.urgent else "normal", device_id=row.device_id), link, db)
    row = db.get(PortalHelpChat, chat_id)
    row.ticket_id = ticket["id"]
    db.commit()
    return _chat_out(row)


def _staff_customer(db: Session, user, customer_id: int) -> Customer:
    if user.role not in STAFF:
        raise HTTPException(status_code=403, detail="staff only")
    customer = db.query(Customer).filter(Customer.id == customer_id, Customer.org_id == user.org_id).first()
    if not customer:
        raise HTTPException(status_code=404, detail="customer not found")
    return customer


@router.get("/help-settings/{customer_id}")
def help_settings(customer_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Whether this client's staff can use Vybe, and what has been said."""
    customer = _staff_customer(db, user, customer_id)
    rows = db.query(PortalHelpChat).filter(PortalHelpChat.org_id == user.org_id, PortalHelpChat.customer_id == customer.id,
        PortalHelpChat.messages != "[]").order_by(PortalHelpChat.id.desc()).limit(30).all()
    return {"enabled": customer.portal_help, "chats": [_chat_out(r) for r in rows]}


@router.put("/help-settings/{customer_id}")
def set_help(customer_id: int, payload: HelpSettingIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    customer = _staff_customer(db, user, customer_id)
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="an admin or manager turns this on")
    customer.portal_help = payload.enabled
    db.commit()
    emit(db, "portal.help.setting", {"customer_id": customer.id, "enabled": payload.enabled}, actor_of(user), {"org_id": user.org_id},
         {"reason": "AI help for client staff"})
    return {"enabled": customer.portal_help}
