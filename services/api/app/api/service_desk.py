"""From ticket to payment: what the client's agreement covers, approving time, what does not add up, and who is working on what."""
from __future__ import annotations

import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.billing import _invoice_out
from app.api.customers import active_contract
from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Customer, Invoice, OnCallShift, Org, Ticket, TimeEntry, User

router = APIRouter()
STAFF = {"admin", "manager", "engineer"}
MONEY = {"admin", "manager", "auditor"}
ACTIVE = ("open", "in_progress", "waiting", "pending")
OVERDUE_DAYS = 30


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _aware(t: dt.datetime | None) -> dt.datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _require(user, roles: set[str], message: str) -> None:
    if user.role not in roles:
        raise HTTPException(status_code=403, detail=message)


def _month_start(now: dt.datetime) -> dt.datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def coverage(db: Session, ticket: Ticket, show_money: bool) -> dict:
    if ticket.customer_id is None:
        return {"status": "no_client", "summary": "This ticket has no client, so its time cannot be invoiced."}
    customer = db.query(Customer).filter(Customer.id == ticket.customer_id, Customer.org_id == ticket.org_id).first()
    if customer is None:
        return {"status": "no_client", "summary": "This ticket has no client, so its time cannot be invoiced."}
    contract = active_contract(db, customer.id)
    if contract is None:
        return {"status": "no_agreement", "summary": f"{customer.name} has no active agreement. Agree a price before doing billable work."}

    def rate(value: float) -> str:
        return f" at ${value:,.2f} an hour" if show_money else " at the agreed hourly rate"

    if contract.kind == "hourly":
        return {"status": "billable", "summary": f"{customer.name} pays for support by the hour. This work is billed{rate(contract.hourly_rate)}."}
    if contract.kind == "retainer":
        minutes = sum(m for (m,) in db.query(TimeEntry.minutes).join(Ticket, TimeEntry.ticket_id == Ticket.id).filter(
            TimeEntry.org_id == ticket.org_id, Ticket.customer_id == customer.id, TimeEntry.billable.is_(True),
            TimeEntry.approval != "rejected", TimeEntry.created_at >= _month_start(_now())))
        used, included = minutes / 60, contract.included_hours
        if used < included:
            return {"status": "included", "summary": f"Covered. {customer.name} has {included - used:.1f} of {included:g} included hours left this month; after that, work is billed{rate(contract.hourly_rate)}."}
        return {"status": "billable", "summary": f"{customer.name} has used all {included:g} included hours this month ({used:.1f} logged). More work is billed{rate(contract.hourly_rate)}."}
    return {"status": "included", "summary": f"Covered by {customer.name}'s fixed monthly fee."}


def _entry_out(e: TimeEntry, people: dict[int, str], invoices: dict[int, Invoice], require: bool) -> dict:
    inv = invoices.get(e.invoice_id) if e.invoice_id else None
    if inv is not None:
        stage = "paid" if inv.paid_at else "invoiced"
    elif not e.billable:
        stage = "not_billable"
    elif e.approval == "rejected":
        stage = "rejected"
    elif e.approval == "approved" or not require:
        stage = "ready"
    else:
        stage = "waiting"
    return {"id": e.id, "minutes": e.minutes, "notes": e.notes, "by": people.get(e.user_id, "removed user"), "created_at": _aware(e.created_at),
            "approval": e.approval, "decided_by": e.decided_by, "stage": stage, "invoice_id": e.invoice_id}


@router.get("/tickets/{ticket_id}")
def ticket_trail(ticket_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _require(user, STAFF | MONEY, "staff only")
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id, Ticket.org_id == user.org_id).first()
    if ticket is None:
        raise HTTPException(status_code=404, detail="ticket not found")
    org = db.get(Org, user.org_id)
    entries = db.query(TimeEntry).filter(TimeEntry.org_id == user.org_id, TimeEntry.ticket_id == ticket.id).order_by(TimeEntry.id).all()
    people = dict(db.query(User.id, User.email).filter(User.org_id == user.org_id).all())
    ids = {e.invoice_id for e in entries if e.invoice_id}
    invoices = {i.id: i for i in db.query(Invoice).filter(Invoice.org_id == user.org_id, Invoice.id.in_(ids))} if ids else {}
    return {"coverage": coverage(db, ticket, user.role in MONEY), "can_approve": user.role in {"admin", "manager"},
            "entries": [_entry_out(e, people, invoices, org.require_time_approval) for e in entries]}


class DecisionIn(BaseModel):
    decision: Literal["approved", "rejected", "pending"]


@router.post("/time/{entry_id}/decision")
def decide(entry_id: int, payload: DecisionIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _require(user, {"admin", "manager"}, "Only an admin or manager can approve time.")
    entry = db.query(TimeEntry).filter(TimeEntry.id == entry_id, TimeEntry.org_id == user.org_id).with_for_update().first()
    if entry is None:
        raise HTTPException(status_code=404, detail="time entry not found")
    if entry.invoice_id is not None:
        raise HTTPException(status_code=409, detail=f"This time is already on invoice #{entry.invoice_id}, so it cannot be changed.")
    entry.approval, entry.decided_by = payload.decision, "" if payload.decision == "pending" else user.email
    emit(db, "psa.time.decision", {"id": entry.id, "ticket_id": entry.ticket_id, "minutes": entry.minutes, "decision": payload.decision},
         actor_of(user), {"org_id": user.org_id}, {"reason": "time approval"})
    db.commit()
    return {"id": entry.id, "approval": entry.approval}


class SettingsIn(BaseModel):
    require_time_approval: bool


@router.put("/settings")
def set_settings(payload: SettingsIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _require(user, {"admin"}, "Only an admin can change what gets invoiced.")
    org = db.get(Org, user.org_id)
    org.require_time_approval = payload.require_time_approval
    emit(db, "billing.time_approval.set", {"required": payload.require_time_approval}, actor_of(user), {"org_id": org.id}, {"reason": "billing settings"})
    db.commit()
    return {"require_time_approval": org.require_time_approval}


@router.get("/reconciliation")
def reconciliation(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Work that has not turned into money yet, and why."""
    _require(user, MONEY, "Billing is limited to admin, manager and auditor roles.")
    org = db.get(Org, user.org_id)
    now = _now()
    month = _month_start(now)
    tickets = {t.id: t for t in db.query(Ticket).filter(Ticket.org_id == user.org_id)}
    names = dict(db.query(Customer.id, Customer.name).filter(Customer.org_id == user.org_id).all())
    people = dict(db.query(User.id, User.email).filter(User.org_id == user.org_id).all())
    invoices = {i.id: i for i in db.query(Invoice).filter(Invoice.org_id == user.org_id)}
    closed_periods = {(i.customer_id, i.period) for i in invoices.values()}
    agreements: dict[int, bool] = {}
    waiting, problems = [], []

    def problem(kind: str, text: str, minutes: int = 0) -> None:
        problems.append({"kind": kind, "text": text, "minutes": minutes})

    loose = db.query(TimeEntry).filter(TimeEntry.org_id == user.org_id, TimeEntry.billable.is_(True), TimeEntry.invoice_id.is_(None),
                                       TimeEntry.approval != "rejected").order_by(TimeEntry.id).all()
    for e in loose:
        ticket = tickets.get(e.ticket_id)
        when = _aware(e.created_at)
        who = people.get(e.user_id, "removed user")
        if e.approval == "pending" and org.require_time_approval:
            waiting.append({"id": e.id, "minutes": e.minutes, "notes": e.notes, "by": who, "created_at": when,
                            "ticket": f"#{ticket.id} {ticket.title}" if ticket else "No ticket", "client": names.get(ticket.customer_id, "") if ticket else ""})
        if ticket is None:
            problem("no_ticket", f"{e.minutes} min by {who} on {when.date()} is billable but not on a ticket, so no invoice will pick it up.", e.minutes)
        elif ticket.customer_id is None:
            problem("no_client", f"{e.minutes} min on #{ticket.id} {ticket.title} is billable but the ticket has no client.", e.minutes)
        elif (ticket.customer_id, when.strftime("%Y-%m")) in closed_periods:
            problem("missed", f"{e.minutes} min on #{ticket.id} {ticket.title} is not on {names.get(ticket.customer_id, 'the client')}'s invoice for {when:%Y-%m}, which was already issued.", e.minutes)
        else:
            if ticket.customer_id not in agreements:
                agreements[ticket.customer_id] = active_contract(db, ticket.customer_id) is not None
            if not agreements[ticket.customer_id]:
                problem("no_agreement", f"{e.minutes} min on #{ticket.id} {ticket.title}: {names.get(ticket.customer_id, 'the client')} has no active agreement, so it would be invoiced at $0.", e.minutes)
            elif when < month:
                problem("not_invoiced", f"{e.minutes} min on #{ticket.id} {ticket.title} from {when:%Y-%m} has not been invoiced.", e.minutes)
    owed = []
    for inv in sorted(invoices.values(), key=lambda i: i.id):
        checked = _invoice_out(db, inv, names.get(inv.customer_id, "?"))
        if not checked["verified"]:
            problem("altered", f"Invoice #{inv.id} for {checked['customer']} no longer matches its signed record.")
        if inv.paid_at is None:
            age = (now - _aware(inv.created_at)).days
            owed.append({"id": inv.id, "client": checked["customer"], "period": inv.period, "total": inv.total, "days": age, "overdue": age > OVERDUE_DAYS})
    paid = [i for i in invoices.values() if i.paid_at is not None]
    return {"require_time_approval": org.require_time_approval, "can_change_setting": user.role == "admin", "can_approve": user.role in {"admin", "manager"},
            "waiting": waiting, "problems": problems, "owed": owed,
            "totals": {"owed": round(sum(o["total"] for o in owed), 2), "overdue": round(sum(o["total"] for o in owed if o["overdue"]), 2),
                       "paid": round(sum(i.total for i in paid), 2), "paid_invoices": len(paid)}}


@router.get("/dispatch")
def dispatch(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Open tickets by owner, unassigned first, with who is on call and what each person has logged today."""
    _require(user, STAFF, "staff only")
    now = _now()
    staff = db.query(User).filter(User.org_id == user.org_id, User.disabled_at.is_(None), User.role.in_(STAFF)).order_by(User.email).all()
    on_call = {uid for (uid,) in db.query(OnCallShift.user_id).filter(OnCallShift.org_id == user.org_id, OnCallShift.starts_at <= now, OnCallShift.ends_at > now)}
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    logged: dict[int, int] = {}
    for uid, minutes in db.query(TimeEntry.user_id, TimeEntry.minutes).filter(TimeEntry.org_id == user.org_id, TimeEntry.created_at >= today):
        logged[uid] = logged.get(uid, 0) + int(minutes or 0)
    names = dict(db.query(Customer.id, Customer.name).filter(Customer.org_id == user.org_id).all())
    rank = {"urgent": 0, "high": 1, "normal": 2, "low": 3}
    lanes: dict[str, list[dict]] = {"": [], **{u.email: [] for u in staff}}
    rows = db.query(Ticket).filter(Ticket.org_id == user.org_id, Ticket.status.in_(ACTIVE)).limit(1000).all()
    for t in rows:
        due = _aware(t.due_at)
        lanes.setdefault(t.assignee or "", []).append({"id": t.id, "title": t.title, "priority": t.priority, "status": t.status,
            "client": names.get(t.customer_id, ""), "due_at": due, "overdue": bool(due and due < now)})
    by_email = {u.email: u for u in staff}
    out = []
    for email, items in lanes.items():
        items.sort(key=lambda x: (not x["overdue"], rank.get(x["priority"], 2), x["due_at"] or dt.datetime.max.replace(tzinfo=dt.timezone.utc), x["id"]))
        person = by_email.get(email)
        out.append({"email": email, "staff": person is not None, "on_call": bool(person and person.id in on_call),
                    "minutes_today": logged.get(person.id, 0) if person else 0, "overdue": sum(1 for x in items if x["overdue"]), "tickets": items})
    return {"people": [u.email for u in staff], "lanes": out}
