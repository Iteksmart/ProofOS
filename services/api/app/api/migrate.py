"""Move from another RMM: import clients and devices from a NinjaOne (or similar) CSV export.

Imported devices have no agent yet: they appear as "awaiting_agent" so the pilot can see the whole estate and
install agents against it. Nothing is changed on the old system, and re-importing the same file adds nothing twice.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.api.tickets import _severity, _sla_due
from app.models.models import Customer, Device, Ticket

router = APIRouter()

MAX_ROWS = 5000
ALIASES = {
    "hostname": ("system name", "device name", "display name", "hostname", "configuration name", "name", "computer name", "dns name"),
    "customer": ("organization", "organisation", "client", "customer", "company", "site name", "location"),
    "os": ("os", "operating system", "os name", "os type", "os version"),
    "ip": ("ip address", "ip addresses", "ip", "ipv4", "last ip", "public ip"),
    "role": ("role", "device role", "node class", "node role", "device type", "configuration type", "type", "class"),
}
NETWORK = ("switch", "router", "firewall", "access point", "network", "ups", "printer")
SERVER = ("server", "domain controller", "hyper", "vmware", "esx")


class ImportIn(BaseModel):
    csv: str = Field(max_length=3_000_000)
    default_customer: str = Field("", max_length=255)


def _pick(row: dict[str, str], key: str) -> str:
    for alias in ALIASES[key]:
        v = row.get(alias, "").strip()
        if v:
            return v
    return ""


def _kind(role: str, os_name: str) -> str:
    s = f"{role} {os_name}".lower()
    if any(w in s for w in NETWORK):
        return "network"
    if any(w in s for w in SERVER):
        return "server"
    return "workstation"


def parse(text: str, default_customer: str = "") -> dict:
    text = text.lstrip("﻿")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="The file has no header row.")
    rows, skipped = [], []
    for i, raw in enumerate(reader, start=2):
        if len(rows) >= MAX_ROWS:
            raise HTTPException(status_code=400, detail=f"More than {MAX_ROWS} rows; split the file.")
        row = {(k or "").strip().lower(): (v or "") for k, v in raw.items()}
        host = _pick(row, "hostname")[:255]
        if not host:
            skipped.append({"line": i, "reason": "no device name"})
            continue
        rows.append({
            "hostname": host,
            "customer": (_pick(row, "customer") or default_customer).strip()[:255],
            "os": _pick(row, "os")[:100],
            "ip": _pick(row, "ip").split(",")[0].strip()[:50],
            "device_type": _kind(_pick(row, "role"), _pick(row, "os")),
        })
    seen, unique = set(), []
    for r in rows:
        k = (r["customer"].lower(), r["hostname"].lower())
        if k in seen:
            skipped.append({"line": 0, "reason": f"duplicate in file: {r['hostname']}"})
            continue
        seen.add(k)
        unique.append(r)
    return {"rows": unique, "skipped": skipped, "columns_found": [c for c in reader.fieldnames]}


def _admin(user):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


@router.post("/ninja/preview")
def preview(body: ImportIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    p = parse(body.csv, body.default_customer)
    have = {(d.hostname or "").lower() for d in db.query(Device.hostname).filter(Device.org_id == user.org_id)}
    new = [r for r in p["rows"] if r["hostname"].lower() not in have]
    return {
        "devices_in_file": len(p["rows"]), "devices_new": len(new),
        "devices_already_here": len(p["rows"]) - len(new),
        "customers": sorted({r["customer"] for r in p["rows"] if r["customer"]}),
        "skipped": p["skipped"][:50], "columns_found": p["columns_found"], "sample": new[:5],
    }


@router.post("/ninja/import")
def run_import(body: ImportIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    p = parse(body.csv, body.default_customer)
    customers = {c.name.lower(): c for c in db.query(Customer).filter(Customer.org_id == user.org_id)}
    have = {(d.hostname or "").lower() for d in db.query(Device.hostname).filter(Device.org_id == user.org_id)}
    made_c = made_d = 0
    for r in p["rows"]:
        if r["hostname"].lower() in have:
            continue
        cust = None
        if r["customer"]:
            cust = customers.get(r["customer"].lower())
            if not cust:
                cust = Customer(org_id=user.org_id, name=r["customer"], notes="Imported from a device CSV")
                db.add(cust)
                db.flush()
                customers[r["customer"].lower()] = cust
                made_c += 1
        db.add(Device(org_id=user.org_id, hostname=r["hostname"], os=r["os"], ip=r["ip"], device_type=r["device_type"],
                      status="awaiting_agent", customer_id=cust.id if cust else None))
        have.add(r["hostname"].lower())
        made_d += 1
    db.commit()
    emit(db, "migrate.ninja_import", {"devices_added": made_d, "customers_added": made_c, "skipped": len(p["skipped"])},
         who=actor_of(user), where={"org_id": user.org_id}, why={"reason": "import from another RMM"})
    return {"devices_added": made_d, "customers_added": made_c, "skipped": p["skipped"][:50],
            "next": "Install the ProofOS agent on each device; imported devices show as awaiting_agent until then."}


# ------------------------------------------------------------------ ticket history
TICKET_ALIASES = {
    "number": ("ticket number", "ticket id", "ticket #", "number", "id", "ref"),
    "title": ("summary", "subject", "title", "ticket title", "summary description"),
    "body": ("description", "details", "initial description", "body", "notes"),
    "status": ("status", "ticket status", "state"),
    "priority": ("priority", "priority name", "severity", "urgency"),
    "customer": ALIASES["customer"],
    "hostname": ("device", "device name", "system name", "configuration", "computer name", "asset"),
    "requester": ("requester email", "contact email", "email", "requester", "reported by", "contact"),
    "assignee": ("assignee", "assigned to", "technician", "owner", "resource"),
    "created": ("created", "created at", "create time", "date entered", "create date", "date created", "opened"),
}
DATE_FORMATS = ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y")


def _status(value: str) -> str:
    s = value.lower()
    if "cancel" in s:
        return "cancelled"
    if any(w in s for w in ("closed", "resolved", "complete", "done", "solved")):
        return "closed"
    if any(w in s for w in ("wait", "pending", "hold")):
        return "pending"
    if any(w in s for w in ("progress", "assigned", "scheduled", "working")):
        return "in_progress"
    return "open"


def _priority(value: str) -> str:
    s = value.lower()
    if any(w in s for w in ("urgent", "critical", "emergency", "p1", "priority 1")):
        return "urgent"
    if any(w in s for w in ("high", "p2", "priority 2")):
        return "high"
    if any(w in s for w in ("low", "p4", "priority 4")):
        return "low"
    return "normal"


def _when(value: str) -> dt.datetime | None:
    value = value.strip()
    if not value:
        return None
    try:
        found = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        for fmt in DATE_FORMATS:
            try:
                found = dt.datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    return found if found.tzinfo else found.replace(tzinfo=dt.timezone.utc)


def parse_tickets(text: str, default_customer: str = "") -> dict:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="The file has no header row.")
    rows, skipped, seen, undated = [], [], set(), 0
    for i, raw in enumerate(reader, start=2):
        if len(rows) >= MAX_ROWS:
            raise HTTPException(status_code=400, detail=f"More than {MAX_ROWS} rows; split the file.")
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items() if isinstance(v, str) or v is None}

        def pick(key: str) -> str:
            return next((row[a] for a in TICKET_ALIASES[key] if row.get(a)), "")

        title = pick("title")[:500]
        if not title:
            skipped.append({"line": i, "reason": "no summary or subject"})
            continue
        created = _when(pick("created"))
        number, customer = pick("number")[:60], (pick("customer") or default_customer).strip()[:255]
        # The reference line is how a second import recognises the same ticket.
        key = number or hashlib.sha256(f"{customer}|{title}|{pick('created')}|{pick('body')}".encode()).hexdigest()[:16]
        ref = f"Imported ticket {key}"
        if ref in seen:
            skipped.append({"line": i, "reason": f"duplicate in file: {title[:80]}"})
            continue
        seen.add(ref)
        undated += created is None
        requester = pick("requester")
        rows.append({
            "ref": ref, "title": title, "body": f"{ref}\n\n{pick('body')[:20000]}".strip(), "status": _status(pick("status")),
            "priority": _priority(pick("priority")), "customer": customer, "hostname": pick("hostname").lower(),
            "requester": requester[:255].lower() if "@" in requester else "", "assignee": pick("assignee")[:255], "created": created,
        })
    return {"rows": rows, "skipped": skipped, "undated": undated, "columns_found": list(reader.fieldnames)}


def _new_tickets(db: Session, org_id: int, rows: list[dict]) -> list[dict]:
    have = {(body or "").split("\n", 1)[0] for (body,) in db.query(Ticket.body).filter(Ticket.org_id == org_id, Ticket.body.like("Imported ticket %"))}
    return [r for r in rows if r["ref"] not in have]


@router.post("/tickets/preview")
def preview_tickets(body: ImportIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    p = parse_tickets(body.csv, body.default_customer)
    new = _new_tickets(db, user.org_id, p["rows"])
    by_status: dict[str, int] = {}
    for r in new:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    return {
        "tickets_in_file": len(p["rows"]), "tickets_new": len(new), "tickets_already_here": len(p["rows"]) - len(new),
        "by_status": by_status, "without_a_date": p["undated"], "skipped": p["skipped"][:50], "columns_found": p["columns_found"],
        "sample": [{"title": r["title"], "status": r["status"], "priority": r["priority"], "customer": r["customer"]} for r in new[:5]],
    }


@router.post("/tickets/import")
def import_tickets(body: ImportIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Records history only: no emails, no alerts, no automatic fixes, nothing sent back to the old system."""
    _admin(user)
    p = parse_tickets(body.csv, body.default_customer)
    customers = {c.name.lower(): c for c in db.query(Customer).filter(Customer.org_id == user.org_id)}
    devices = {(d.hostname or "").lower(): d for d in db.query(Device).filter(Device.org_id == user.org_id)}
    made_c = 0
    new = _new_tickets(db, user.org_id, p["rows"])
    for r in new:
        cust = None
        if r["customer"]:
            cust = customers.get(r["customer"].lower())
            if not cust:
                cust = Customer(org_id=user.org_id, name=r["customer"], notes="Imported with ticket history")
                db.add(cust)
                db.flush()
                customers[r["customer"].lower()] = cust
                made_c += 1
        done = r["status"] in {"closed", "cancelled"}
        created = r["created"] or dt.datetime.now(dt.timezone.utc)
        device = devices.get(r["hostname"])
        db.add(Ticket(
            org_id=user.org_id, title=r["title"], body=r["body"], status=r["status"], priority=r["priority"],
            severity=_severity(r["priority"], r["title"], r["body"]), assignee=r["assignee"], requester_email=r["requester"],
            device_id=device.id if device else None, customer_id=cust.id if cust else None,
            # open work gets a fresh target from today, so a migration does not arrive as a wall of missed deadlines
            due_at=None if done else _sla_due(r["priority"]), created_at=created, updated_at=created,
        ))
    db.commit()
    emit(db, "migrate.ticket_import", {"tickets_added": len(new), "customers_added": made_c, "skipped": len(p["skipped"])},
         who=actor_of(user), where={"org_id": user.org_id}, why={"reason": "ticket history from another system"})
    return {"tickets_added": len(new), "customers_added": made_c, "skipped": p["skipped"][:50]}
