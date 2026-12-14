"""Recurring billing, proration, and reminder utilities."""

from __future__ import annotations

import datetime as dt
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.models import Contact, Customer, Invoice, Org
from app.services import plans


def _as_utc(value: dt.datetime | None) -> dt.datetime | None:
    """Coerce a datetime to UTC; naive datetimes are treated as UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def prorate(created_at: dt.datetime, start: dt.datetime, end: dt.datetime) -> float:
    """Fraction of [start, end] the device existed for, clamped to 0..1."""
    created_at = _as_utc(created_at)
    start = _as_utc(start)
    end = _as_utc(end)
    if created_at is None or start is None or end is None:
        return 0.0
    if end <= start:
        return 0.0
    if created_at <= start:
        return 1.0
    if created_at >= end:
        return 0.0
    total = (end - start).total_seconds()
    overlap = (end - created_at).total_seconds()
    if total <= 0:
        return 0.0
    return max(0.0, min(1.0, overlap / total))


def overdue(db: Session, now: dt.datetime | None = None) -> list[Invoice]:
    """Unpaid invoices past their org's reminder window and eligible to retry."""
    now = _as_utc(now) or _now()
    stmt = (
        select(Invoice, Org)
        .join(Org, Invoice.org_id == Org.id)
        .where(Invoice.paid_at.is_(None))
        .where(Invoice.reminders_sent < 3)
    )
    rows = db.execute(stmt).all()
    result: list[Invoice] = []
    for invoice, org in rows:
        reminder_after = org.reminder_after_days or 0
        if reminder_after <= 0 or not plans.includes(plans.org_plan(db, org.id), "psa"):
            continue
        created = _as_utc(invoice.created_at)
        if created is None:
            continue
        if (now - created).days <= reminder_after:
            continue
        last_reminder = _as_utc(invoice.last_reminder_at)
        if last_reminder is not None and (now - last_reminder).days <= 7:
            continue
        result.append(invoice)
    return result


def sweep(
    db: Session,
    send_email: Callable[[str, str, str], None],
    now: dt.datetime | None = None,
) -> int:
    """Send polite reminders for overdue invoices.

    Marks reminders_sent / last_reminder_at before sending. Returns the number
    of reminder emails dispatched.
    """
    now = _as_utc(now) or _now()
    invoices = overdue(db, now)
    sent = 0
    for invoice in invoices:
        org = db.get(Org, invoice.org_id)
        customer = db.get(Customer, invoice.customer_id)
        if org is None or customer is None:
            continue
        emails = db.execute(
            select(Contact.email).where(
                Contact.org_id == org.id,
                Contact.customer_id == customer.id,
                Contact.email != "",
            )
        ).scalars().all()
        if not emails:
            continue
        invoice.reminders_sent = (invoice.reminders_sent or 0) + 1
        invoice.last_reminder_at = now
        db.commit()  # marked first, so a failing mail server cannot cause repeats
        subject = f"Invoice reminder: {invoice.period}"
        lines = [
            f"Hello {customer.name},",
            f"Invoice {invoice.id} for period {invoice.period} is unpaid.",
            f"Amount due: {invoice.total:.2f}",
        ]
        if org.payment_link:
            lines.append(f"Pay online: {org.payment_link}")
        lines.append("Thank you,")
        lines.append(org.name)
        body = "\n".join(lines)
        for email in emails:
            try:
                send_email(email, subject, body)
                sent += 1
            except Exception:
                # Reminder is already marked; continue with remaining contacts.
                pass
    return sent


def issue_due(
    db: Session,
    now: dt.datetime | None = None,
    issue: Callable[..., object] | None = None,
) -> int:
    """Auto-invoice the previous month for every customer of auto-invoice orgs.

    Returns the number of successful issue calls. ValueError is ignored.
    """
    if issue is None:
        raise TypeError("issue is required")
    now = _as_utc(now) or _now()
    first_of_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    previous_month = first_of_month - dt.timedelta(days=1)
    period = previous_month.strftime("%Y-%m")
    issued = 0
    orgs = db.execute(select(Org).where(Org.auto_invoice.is_(True))).scalars().all()
    for org in orgs:
        if not plans.includes(plans.org_plan(db, org.id), "psa"):
            continue
        customers = db.execute(
            select(Customer).where(Customer.org_id == org.id)
        ).scalars().all()
        for customer in customers:
            try:
                issue(db, org.id, customer, period)
                issued += 1
            except ValueError:
                continue
    return issued
