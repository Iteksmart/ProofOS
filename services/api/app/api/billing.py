"""Monthly billing from contracts and billable ticket time; issued invoices are signed."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import re

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.csv_utils import safe_cell
from app.core.db import get_db
from app.core.proof import canonical, decode_canonical, emit, verify
from app.core.security import actor_of, get_current_user
from app.models.models import Customer, Device, Invoice, Org, ProofRecord, Quote, Ticket, TimeEntry
from app.api.customers import active_contract
from app.services.recurring import prorate

router = APIRouter()
_PERIOD = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _reader(user) -> None:
    if user.role not in {"admin", "manager", "auditor"}:
        raise HTTPException(status_code=403, detail="billing is limited to admin, manager and auditor roles")


def _bounds(period: str) -> tuple[dt.datetime, dt.datetime]:
    if not _PERIOD.match(period):
        raise HTTPException(status_code=422, detail="period must be YYYY-MM")
    year, month = int(period[:4]), int(period[5:])
    start = dt.datetime(year, month, 1, tzinfo=dt.timezone.utc)
    end = dt.datetime(year + (month == 12), 1 if month == 12 else month + 1, 1, tzinfo=dt.timezone.utc)
    return start, end


def _money(value: float) -> float:
    return round(value + 1e-9, 2)


def _line(description: str, quantity: float, unit_price: float) -> dict:
    return {"description": description, "quantity": round(quantity, 2), "unit_price": _money(unit_price), "amount": _money(quantity * unit_price)}


def _countable(db: Session, org_id: int) -> list:
    """Which time entries may be invoiced: billable, not rejected, and approved when the workspace requires it."""
    rules = [TimeEntry.org_id == org_id, TimeEntry.billable.is_(True), TimeEntry.approval != "rejected"]
    if db.get(Org, org_id).require_time_approval:
        rules.append((TimeEntry.approval == "approved") | TimeEntry.invoice_id.isnot(None))
    return rules


def _billable_minutes(db: Session, org_id: int, start: dt.datetime, end: dt.datetime) -> dict[int | None, int]:
    rows = db.query(Ticket.customer_id, TimeEntry.minutes).join(Ticket, TimeEntry.ticket_id == Ticket.id).filter(
        *_countable(db, org_id), TimeEntry.created_at >= start, TimeEntry.created_at < end).all()
    out: dict[int | None, int] = {}
    for customer_id, minutes in rows:
        out[customer_id] = out.get(customer_id, 0) + int(minutes or 0)
    return out


def compute(db: Session, org_id: int, customer: Customer, minutes: int, start: dt.datetime | None = None, end: dt.datetime | None = None) -> dict:
    contract = active_contract(db, customer.id)
    hours = minutes / 60
    device_count = db.query(Device).filter(Device.org_id == org_id, Device.customer_id == customer.id).count()
    lines: list[dict] = []
    note = ""
    if not contract:
        note = "No active contract: time is listed but not priced."
        if hours:
            lines.append(_line("Support hours (no contract)", hours, 0))
    elif contract.kind == "hourly":
        if hours:
            lines.append(_line("Support hours", hours, contract.hourly_rate))
    elif contract.kind == "retainer":
        lines.append(_line(f"Monthly retainer ({contract.included_hours:g} hours included)", 1, contract.monthly_fee))
        overage = max(0.0, hours - contract.included_hours)
        if overage:
            lines.append(_line("Hours beyond retainer", overage, contract.hourly_rate))
    else:
        lines.append(_line("Fixed monthly fee", 1, contract.monthly_fee))
    if contract and contract.per_device_fee and device_count:
        quantity, label = device_count, "Managed endpoints"
        if start and end and db.get(Org, org_id).prorate_devices:
            rows = db.query(Device.created_at).filter(Device.org_id == org_id, Device.customer_id == customer.id).all()
            quantity, label = sum(prorate(created, start, end) for (created,) in rows), "Managed endpoints (pro-rated by days)"
        if quantity > 0:
            lines.append(_line(label, quantity, contract.per_device_fee))
    return {"customer_id": customer.id, "customer": customer.name, "contract": contract.kind if contract else None,
        "billable_hours": round(hours, 2), "devices": device_count, "lines": lines,
        "total": _money(sum(line["amount"] for line in lines)), "note": note}


@router.get("/preview")
def preview(period: str = Query(...), db: Session = Depends(get_db), user=Depends(get_current_user)):
    _reader(user)
    start, end = _bounds(period)
    minutes = _billable_minutes(db, user.org_id, start, end)
    issued = {i.customer_id: i.id for i in db.query(Invoice).filter(Invoice.org_id == user.org_id, Invoice.period == period).all()}
    customers = db.query(Customer).filter(Customer.org_id == user.org_id).order_by(Customer.name).all()
    rows = [{**compute(db, user.org_id, c, minutes.get(c.id, 0), start, end), "invoice_id": issued.get(c.id)} for c in customers]
    return {"period": period, "customers": rows, "total": _money(sum(r["total"] for r in rows)),
        "unassigned_billable_hours": round(minutes.get(None, 0) / 60, 2)}


class InvoiceIn(BaseModel):
    customer_id: int = Field(gt=0)
    period: str


def _lines_digest(lines: list[dict]) -> str:
    return hashlib.sha256(canonical({"lines": lines})).hexdigest()


def _invoice_out(db: Session, inv: Invoice, customer_name: str) -> dict:
    lines = json.loads(inv.lines or "[]")
    record = db.get(ProofRecord, inv.proof_id) if inv.proof_id else None
    payload = (decode_canonical(record) or {}).get("payload", {}) if record else {}
    signature_ok = bool(record and verify(record)["verified"])
    matches = signature_ok and payload.get("lines_sha256") == _lines_digest(lines) and payload.get("total") == inv.total
    return {"id": inv.id, "customer_id": inv.customer_id, "customer": customer_name, "period": inv.period, "lines": lines,
        "total": inv.total, "created_at": inv.created_at, "proof_id": inv.proof_id, "verified": matches,
        "paid_at": inv.paid_at, "paid_note": inv.paid_note,
        "verification": "Lines and total match the signed record." if matches else "Stored invoice does not match its signed record."}


@router.post("/invoices", status_code=201)
def issue_invoice(payload: InvoiceIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    start, end = _bounds(payload.period)
    if start > dt.datetime.now(dt.timezone.utc):
        raise HTTPException(status_code=422, detail="cannot invoice a future period")
    customer = db.query(Customer).filter(Customer.id == payload.customer_id, Customer.org_id == user.org_id).first()
    if not customer:
        raise HTTPException(status_code=404, detail="customer not found in organization")
    try:
        inv = issue(db, user.org_id, customer, payload.period, actor_of(user))
    except AlreadyIssued as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _invoice_out(db, inv, customer.name)


class AlreadyIssued(ValueError):
    pass


def issue(db: Session, org_id: int, customer: Customer, period: str, actor: dict) -> Invoice:
    """Freeze, sign and store one invoice. ValueError when there is nothing to do."""
    start, end = _bounds(period)
    taken = "an invoice for this customer and period was already issued"
    if db.query(Invoice).filter(Invoice.org_id == org_id, Invoice.customer_id == customer.id, Invoice.period == period).first():
        raise AlreadyIssued(taken)
    billed = (db.query(TimeEntry).join(Ticket, TimeEntry.ticket_id == Ticket.id)
              .filter(*_countable(db, org_id), Ticket.customer_id == customer.id, TimeEntry.created_at >= start, TimeEntry.created_at < end)
              .with_for_update(of=TimeEntry).all())
    result = compute(db, org_id, customer, sum(int(e.minutes or 0) for e in billed), start, end)
    if not result["lines"] or result["total"] <= 0:
        raise ValueError("nothing billable for this customer and period")
    inv = Invoice(org_id=org_id, customer_id=customer.id, period=period, lines=json.dumps(result["lines"]), total=result["total"])
    db.add(inv)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise AlreadyIssued(taken) from exc
    for entry in billed:
        entry.invoice_id = inv.id
    record = emit(db, "billing.invoice.issued", {"invoice_id": inv.id, "customer_id": customer.id, "period": period,
        "total": inv.total, "lines_sha256": _lines_digest(result["lines"])}, actor, {"org_id": org_id}, {"reason": "issue invoice"})
    inv.proof_id = record.id
    db.commit()
    return inv


@router.get("/invoices")
def list_invoices(db: Session = Depends(get_db), user=Depends(get_current_user)):
    _reader(user)
    names = {c.id: c.name for c in db.query(Customer).filter(Customer.org_id == user.org_id).all()}
    rows = db.query(Invoice).filter(Invoice.org_id == user.org_id).order_by(Invoice.period.desc(), Invoice.id.desc()).limit(500).all()
    return [_invoice_out(db, inv, names.get(inv.customer_id, "?")) for inv in rows]


def _load_invoice(db: Session, user, invoice_id: int) -> Invoice:
    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.org_id == user.org_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="invoice not found in organization")
    return inv


@router.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _reader(user)
    inv = _load_invoice(db, user, invoice_id)
    customer = db.get(Customer, inv.customer_id)
    return _invoice_out(db, inv, customer.name if customer else "?")


@router.get("/invoices/{invoice_id}/csv")
def invoice_csv(invoice_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _reader(user)
    data = get_invoice(invoice_id, db, user)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    safe = lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" else v  # noqa: E731 - spreadsheet formula guard
    writer.writerow(["Invoice", data["id"], "Customer", safe(data["customer"]), "Period", data["period"]])
    writer.writerow(["Description", "Quantity", "Unit price", "Amount"])
    for line in data["lines"]:
        writer.writerow([safe(line["description"]), line["quantity"], line["unit_price"], line["amount"]])
    writer.writerow(["Total", "", "", data["total"]])
    writer.writerow(["Signed proof", data["proof_id"], "Verified", data["verified"]])
    return Response(buffer.getvalue(), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="proofos-invoice-{data["id"]}-{data["period"]}.csv"'})


@router.get("/export/accounting")
def accounting_export(
    format: Literal["quickbooks", "xero"] = "quickbooks",
    period: str | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """Issued invoices as CSV with QuickBooks Online or Xero import columns. Every line multiplies out to the signed amount."""
    _reader(user)
    if period is not None:
        _bounds(period)
    names = {c.id: c.name for c in db.query(Customer).filter(Customer.org_id == user.org_id).all()}
    q = db.query(Invoice).filter(Invoice.org_id == user.org_id)
    if period:
        q = q.filter(Invoice.period == period)
    rows = q.order_by(Invoice.period.desc(), Invoice.id.desc()).all()
    changed = [f"#{inv.id}" for inv in rows if not _invoice_out(db, inv, "")["verified"]]
    if changed:
        raise HTTPException(status_code=409, detail=f"Not exported: invoice {', '.join(changed[:20])} no longer matches its signed record. Check it first.")
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    if format == "xero":
        writer.writerow(["ContactName", "InvoiceNumber", "InvoiceDate", "DueDate", "Description", "Quantity", "UnitAmount", "AccountCode", "TaxType"])
        for inv in rows:
            cust = names.get(inv.customer_id, f"Customer #{inv.customer_id}")
            inv_date = inv.created_at.date().isoformat() if inv.created_at else f"{inv.period}-01"
            for line in map(_export_line, json.loads(inv.lines or "[]")):
                writer.writerow([
                    safe_cell(cust), f"PO-{inv.id}", inv_date, inv_date,
                    safe_cell(line["description"]),
                    line["quantity"], line["unit_price"], "200", "Tax Exempt",
                ])
    else:
        writer.writerow(["*InvoiceNo", "*Customer", "*InvoiceDate", "*DueDate", "Item(Product/Service)", "ItemDescription", "ItemQuantity", "ItemRate", "*ItemAmount"])
        for inv in rows:
            cust = names.get(inv.customer_id, f"Customer #{inv.customer_id}")
            inv_date = inv.created_at.date().isoformat() if inv.created_at else f"{inv.period}-01"
            for line in map(_export_line, json.loads(inv.lines or "[]")):
                writer.writerow([
                    f"PO-{inv.id}", safe_cell(cust), inv_date, inv_date, "Managed IT Services",
                    safe_cell(line["description"]),
                    line["quantity"], line["unit_price"], line["amount"],
                ])
    return Response(
        "\ufeff" + buf.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="proofos-accounting-{format}{f"-{period}" if period else ""}.csv"',
            "Cache-Control": "no-store",
        },
    )


def _export_line(line: dict) -> dict:
    """Accounting tools recompute quantity x price. Quantities are stored rounded, so a part-hour or pro-rated line
    can be off: those go out as one unit at the signed amount, with the working in the description."""
    description = line.get("description") or "Managed Services"
    quantity, price, amount = line.get("quantity", 1), line.get("unit_price", 0), line.get("amount", 0)
    if _money(quantity * price) == _money(amount):
        return {"description": description, "quantity": quantity, "unit_price": price, "amount": amount}
    return {"description": f"{description} (about {quantity:g} x {price:.2f})", "quantity": 1, "unit_price": amount, "amount": amount}


@router.get("/export/payments")
def payments_export(period: str | None = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Payments recorded against invoices, for reconciling in QuickBooks or Xero. With a period: payments recorded in that month."""
    _reader(user)
    q = db.query(Invoice).filter(Invoice.org_id == user.org_id, Invoice.paid_at.is_not(None))
    if period is not None:
        start, end = _bounds(period)
        q = q.filter(Invoice.paid_at >= start, Invoice.paid_at < end)
    names = {c.id: c.name for c in db.query(Customer).filter(Customer.org_id == user.org_id).all()}
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(["PaymentDate", "InvoiceNumber", "Customer", "Amount", "InvoicePeriod", "Reference"])
    for inv in q.order_by(Invoice.paid_at, Invoice.id).all():
        writer.writerow([inv.paid_at.date().isoformat(), f"PO-{inv.id}", safe_cell(names.get(inv.customer_id, f"Customer #{inv.customer_id}")),
                         f"{inv.total:.2f}", inv.period, safe_cell(inv.paid_note)])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="proofos-payments{f"-{period}" if period else ""}.csv"', "Cache-Control": "no-store"})


def _writer(user) -> None:
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


class PaidIn(BaseModel):
    paid: bool
    note: str = Field(default="", max_length=255)


@router.post("/invoices/{invoice_id}/paid")
def mark_paid(invoice_id: int, payload: PaidIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Records that the client paid. No money moves through ProofOS."""
    _writer(user)
    inv = _load_invoice(db, user, invoice_id)
    inv.paid_at = dt.datetime.now(dt.timezone.utc) if payload.paid else None
    inv.paid_note = payload.note.strip() if payload.paid else ""
    db.commit()
    emit(db, "billing.invoice.paid" if payload.paid else "billing.invoice.unpaid", {"invoice_id": inv.id, "total": inv.total},
         actor_of(user), {"org_id": user.org_id}, {"reason": "payment record"})
    customer = db.get(Customer, inv.customer_id)
    return _invoice_out(db, inv, customer.name if customer else "?")


class PaymentSettingsIn(BaseModel):
    link: str = Field(default="", max_length=500)
    instructions: str = Field(default="", max_length=1000)


@router.get("/payment-settings")
def get_payment_settings(db: Session = Depends(get_db), user=Depends(get_current_user)):
    _reader(user)
    org = db.get(Org, user.org_id)
    return {"link": org.payment_link, "instructions": org.payment_instructions}


@router.put("/payment-settings")
def set_payment_settings(payload: PaymentSettingsIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role != "admin":  # this decides where clients send money
        raise HTTPException(status_code=403, detail="only an admin can change where clients pay")
    link = payload.link.strip()
    if link and (not link.lower().startswith("https://") or any(ch.isspace() for ch in link) or "@" in link.split("/")[2]):
        raise HTTPException(status_code=422, detail="the payment link must be a plain https:// address")
    org = db.get(Org, user.org_id)
    org.payment_link, org.payment_instructions = link, payload.instructions.strip()
    db.commit()
    emit(db, "billing.payment_settings.changed", {"link": link, "instructions_sha256": hashlib.sha256(org.payment_instructions.encode()).hexdigest()},
         actor_of(user), {"org_id": user.org_id}, {"reason": "payment settings"})
    return {"link": org.payment_link, "instructions": org.payment_instructions}


class QuoteLineIn(BaseModel):
    description: str = Field(min_length=1, max_length=255)
    quantity: float = Field(gt=0, le=1_000_000)
    unit_price: float = Field(ge=0, le=10_000_000)


class QuoteIn(BaseModel):
    customer_id: int = Field(gt=0)
    title: str = Field(min_length=2, max_length=255)
    lines: list[QuoteLineIn] = Field(min_length=1, max_length=50)


def quote_out(q: Quote, customer_name: str = "") -> dict:
    return {"id": q.id, "customer_id": q.customer_id, "customer": customer_name, "title": q.title, "lines": json.loads(q.lines or "[]"),
            "total": q.total, "status": q.status, "created_at": q.created_at, "decided_at": q.decided_at, "decided_by": q.decided_by}


@router.get("/quotes")
def list_quotes(db: Session = Depends(get_db), user=Depends(get_current_user)):
    _reader(user)
    names = {c.id: c.name for c in db.query(Customer).filter(Customer.org_id == user.org_id).all()}
    rows = db.query(Quote).filter(Quote.org_id == user.org_id).order_by(Quote.id.desc()).limit(200).all()
    return [quote_out(q, names.get(q.customer_id, "?")) for q in rows]


@router.post("/quotes", status_code=201)
def create_quote(payload: QuoteIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    customer = db.query(Customer).filter(Customer.id == payload.customer_id, Customer.org_id == user.org_id).first()
    if not customer:
        raise HTTPException(status_code=404, detail="customer not found in organization")
    lines = [_line(line.description, line.quantity, line.unit_price) for line in payload.lines]
    q = Quote(org_id=user.org_id, customer_id=customer.id, title=payload.title, lines=json.dumps(lines), total=_money(sum(l["amount"] for l in lines)))
    db.add(q)
    db.commit()
    emit(db, "billing.quote.sent", {"quote_id": q.id, "customer_id": customer.id, "total": q.total, "lines_sha256": _lines_digest(lines)},
         actor_of(user), {"org_id": user.org_id}, {"reason": "quote sent to portal"})
    return quote_out(q, customer.name)


@router.post("/quotes/{quote_id}/withdraw")
def withdraw_quote(quote_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    q = db.query(Quote).filter(Quote.id == quote_id, Quote.org_id == user.org_id).with_for_update().first()
    if not q:
        raise HTTPException(status_code=404, detail="quote not found in organization")
    if q.status != "sent":
        raise HTTPException(status_code=409, detail=f"this quote was already {q.status}")
    q.status = "withdrawn"
    db.commit()
    emit(db, "billing.quote.withdrawn", {"quote_id": q.id}, actor_of(user), {"org_id": user.org_id}, {"reason": "quote withdrawn"})
    return quote_out(q)


@router.get("/quotes/{quote_id}/receipt")
def quote_receipt(quote_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """A plain-text receipt of the client's decision, checked against its signed record."""
    _reader(user)
    q = db.query(Quote).filter(Quote.id == quote_id, Quote.org_id == user.org_id).first()
    if not q:
        raise HTTPException(status_code=404, detail="quote not found in organization")
    if q.status not in {"accepted", "declined"}:
        raise HTTPException(status_code=409, detail="the client has not accepted or declined this quote yet")
    record = db.get(ProofRecord, q.proof_id) if q.proof_id else None
    if not record:
        raise HTTPException(status_code=409, detail="this quote was decided before receipts were added")
    payload = (decode_canonical(record) or {}).get("payload", {})
    lines = json.loads(q.lines or "[]")
    ok = (verify(record)["verified"] and payload.get("lines_sha256") == _lines_digest(lines) and payload.get("total") == q.total
          and payload.get("title") == q.title and payload.get("decided_by") == q.decided_by)
    if not ok:
        raise HTTPException(status_code=409, detail="this quote no longer matches the signed record of the client's decision")
    customer = db.get(Customer, q.customer_id)
    text = [f"Quote #{q.id}: {q.title}", f"Customer: {customer.name if customer else '?'}", ""]
    text += [f"  {line['description']}  {line['quantity']:g} x {line['unit_price']:.2f} = {line['amount']:.2f}" for line in lines]
    text += ["", f"Total: {q.total:.2f}", f"{q.status.capitalize()} by {q.decided_by}" + (f" on {q.decided_at:%Y-%m-%d %H:%M} UTC" if q.decided_at else ""),
             "", f"Signed proof record: {record.id}", "Checked: items, total and decision match the signed record."]
    return Response("\n".join(text) + "\n", media_type="text/plain; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="proofos-quote-{q.id}-receipt.txt"', "Cache-Control": "no-store"})


@router.get("/automation/dry-run")
def automation_dry_run(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """What automatic invoicing would issue for last month. Reads only: nothing is issued, signed or emailed."""
    _reader(user)
    first = dt.datetime.now(dt.timezone.utc).replace(day=1)
    period = (first - dt.timedelta(days=1)).strftime("%Y-%m")
    start, end = _bounds(period)
    minutes = _billable_minutes(db, user.org_id, start, end)
    issued = {i.customer_id for i in db.query(Invoice).filter(Invoice.org_id == user.org_id, Invoice.period == period).all()}
    rows = []
    for c in db.query(Customer).filter(Customer.org_id == user.org_id).order_by(Customer.name).all():
        result = compute(db, user.org_id, c, minutes.get(c.id, 0), start, end)
        outcome = "already_issued" if c.id in issued else "would_issue" if result["lines"] and result["total"] > 0 else "nothing_to_bill"
        rows.append({"customer_id": c.id, "customer": c.name, "outcome": outcome, "total": result["total"], "lines": result["lines"]})
    due = [r for r in rows if r["outcome"] == "would_issue"]
    return {"period": period, "customers": rows, "would_issue": len(due), "total": _money(sum(r["total"] for r in due))}


class AutomationIn(BaseModel):
    auto_invoice: bool = False
    reminder_after_days: int = Field(default=0, ge=0, le=365)
    prorate_devices: bool = False


def _automation(org: Org) -> dict:
    return {"auto_invoice": org.auto_invoice, "reminder_after_days": org.reminder_after_days, "prorate_devices": org.prorate_devices}


@router.get("/automation")
def get_automation(db: Session = Depends(get_db), user=Depends(get_current_user)):
    _reader(user)
    return _automation(db.get(Org, user.org_id))


@router.put("/automation")
def set_automation(payload: AutomationIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role != "admin":  # this sends invoices and email on its own
        raise HTTPException(status_code=403, detail="only an admin can change billing automation")
    org = db.get(Org, user.org_id)
    org.auto_invoice, org.reminder_after_days, org.prorate_devices = payload.auto_invoice, payload.reminder_after_days, payload.prorate_devices
    db.commit()
    emit(db, "billing.automation.changed", payload.model_dump(), actor_of(user), {"org_id": org.id}, {"reason": "billing automation"})
    return _automation(org)
