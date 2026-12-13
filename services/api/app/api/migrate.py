"""Move from another RMM: import clients and devices from a NinjaOne (or similar) CSV export.

Imported devices have no agent yet: they appear as "awaiting_agent" so the pilot can see the whole estate and
install agents against it. Nothing is changed on the old system, and re-importing the same file adds nothing twice.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import re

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
    "hostname": ("system name", "device name", "display name", "hostname", "host name", "configuration name", "name", "computer name", "dns name"),
    "customer": ("organization", "organisation", "client", "customer", "company", "site name", "location", "account", "account name"),
    "os": ("os", "operating system", "os name", "os type", "os version"),
    "ip": ("ip address", "ip addresses", "ip", "ipv4", "last ip", "public ip"),
    "role": ("role", "device role", "node class", "node role", "device type", "configuration type", "type", "class"),
}
NETWORK = ("switch", "router", "firewall", "access point", "network", "ups", "printer")
SERVER = ("server", "domain controller", "hyper", "vmware", "esx")


class ImportIn(BaseModel):
    csv: str = Field(max_length=3_000_000)
    default_customer: str = Field("", max_length=255)


def _header(name: str | None) -> str:
    """Headers are matched ignoring case, and extra spaces or underscores."""
    return re.sub(r"[\s_]+", " ", name or "").strip().lower()


def _pick(row: dict[str, str], aliases: tuple[str, ...]) -> tuple[str, str]:
    """(header used, value): the first known header with something in it."""
    for alias in aliases:
        v = (row.get(alias) or "").strip()
        if v:
            return alias, v
    return "", ""


def _row(raw: dict) -> dict[str, str]:
    """Row keyed by normalised header. Two headers can normalise to one name: keep the first value that is not blank."""
    row: dict[str, str] = {}
    for key, value in raw.items():
        if isinstance(key, str) and (isinstance(value, str) or value is None):
            name = _header(key)
            row[name] = row.get(name) or (value or "").strip()
    return row


def _columns(headers: list[str], used: dict[str, set[str]], recommended: tuple[str, ...]) -> dict:
    """What the preview shows about the file's columns. `used` is header -> fields it actually filled."""
    matched = [{"csv_header": h, "field": f} for h in headers for f in sorted(used.get(_header(h), ()))]
    filled = {m["field"] for m in matched}
    return {"matched_columns": matched, "ignored_columns": [h for h in headers if _header(h) not in used],
            "missing_recommended": [f for f in recommended if f not in filled]}


def _counted(names: list[str]) -> list[dict]:
    """Client names with counts, merged without regard to case, as the import merges them."""
    found: dict[str, dict] = {}
    for name in names:
        if name:
            found.setdefault(name.lower(), {"name": name, "count": 0})["count"] += 1
    return sorted(found.values(), key=lambda c: c["name"].lower())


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
    rows, skipped, used = [], [], {}
    for i, raw in enumerate(reader, start=2):
        if len(rows) >= MAX_ROWS:
            raise HTTPException(status_code=400, detail=f"More than {MAX_ROWS} rows; split the file.")
        row = _row(raw)
        found = {field: _pick(row, aliases) for field, aliases in ALIASES.items()}
        host = found["hostname"][1][:255]
        if not host:
            skipped.append({"line": i, "reason": "no device name"})
            continue
        for field, (header, value) in found.items():
            if value:
                used.setdefault(header, set()).add(field)
        rows.append({
            "hostname": host,
            "customer": (found["customer"][1] or default_customer).strip()[:255],
            "os": found["os"][1][:100],
            "ip": found["ip"][1].split(",")[0].strip()[:50],
            "device_type": _kind(found["role"][1], found["os"][1]),
        })
    seen, unique = set(), []
    for r in rows:
        k = (r["customer"].lower(), r["hostname"].lower())
        if k in seen:
            skipped.append({"line": 0, "reason": f"duplicate in file: {r['hostname']}"})
            continue
        seen.add(k)
        unique.append(r)
    with_client = {r["hostname"].lower() for r in unique if r["customer"]}
    for r in [r for r in unique if not r["customer"] and r["hostname"].lower() in with_client]:
        unique.remove(r)
        skipped.append({"line": 0, "reason": f"same name as a device with a client: {r['hostname']}"})
    return {"rows": unique, "skipped": skipped, "columns_found": list(reader.fieldnames),
            **_columns(list(reader.fieldnames), used, ("customer", "os", "ip", "role"))}


def _admin(user):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


def _devices_here(db: Session, org_id: int) -> dict[str, dict[str, Device]]:
    """hostname -> client name ("" for none) -> device. Different clients often use the same device names."""
    names = {c.id: c.name.strip().lower() for c in db.query(Customer).filter(Customer.org_id == org_id)}
    here: dict[str, dict[str, Device]] = {}
    for d in db.query(Device).filter(Device.org_id == org_id):
        here.setdefault((d.hostname or "").lower(), {})[names.get(d.customer_id, "")] = d
    return here


def _find(here: dict[str, dict[str, Device]], hostname: str, customer: str) -> Device | None:
    """The same device: same name at the same client. Without a client on either side, the name alone decides,
    but only when it points at one device."""
    same_name = here.get(hostname.lower(), {})
    customer = customer.lower()
    if customer in same_name:
        return same_name[customer]
    if not customer:
        return next(iter(same_name.values())) if len(same_name) == 1 else None
    return same_name.get("")


def _new_devices(here: dict, rows: list[dict]) -> list[dict]:
    """What the import will add. A row without a client counts as already here when that name exists anywhere."""
    return [r for r in rows if not (_find(here, r["hostname"], r["customer"]) or (not r["customer"] and r["hostname"].lower() in here))]


@router.post("/ninja/preview")
def preview(body: ImportIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    p = parse(body.csv, body.default_customer)
    new = _new_devices(_devices_here(db, user.org_id), p["rows"])
    return {
        "matched_columns": p["matched_columns"], "ignored_columns": p["ignored_columns"], "missing_recommended": p["missing_recommended"],
        "clients_detected": _counted([r["customer"] for r in new]),
        "rows": [{"name": r["hostname"], "client": r["customer"], "os": r["os"]} for r in new[:10]], "rows_total": len(new),
        "devices_in_file": len(p["rows"]), "devices_new": len(new),
        "devices_already_here": len(p["rows"]) - len(new),
        "customers": sorted({r["customer"] for r in p["rows"] if r["customer"]}),
        "skipped": p["skipped"][:50], "columns_found": p["columns_found"], "sample": new[:5],
    }


@router.post("/ninja/import")
def run_import(body: ImportIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    p = parse(body.csv, body.default_customer)
    customers = {c.name.strip().lower(): c for c in db.query(Customer).filter(Customer.org_id == user.org_id)}
    made_c = made_d = 0
    for r in _new_devices(_devices_here(db, user.org_id), p["rows"]):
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
    "hostname": ("device", "device name", "host name", "hostname", "system name", "configuration", "computer name", "asset"),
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
    rows, skipped, seen, undated, used = [], [], set(), 0, {}
    for i, raw in enumerate(reader, start=2):
        if len(rows) >= MAX_ROWS:
            raise HTTPException(status_code=400, detail=f"More than {MAX_ROWS} rows; split the file.")
        row = _row(raw)
        found = {field: _pick(row, aliases) for field, aliases in TICKET_ALIASES.items()}

        def pick(key: str) -> str:
            return found[key][1]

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
        for field, (header, value) in found.items():
            # a contact without an email address is not saved, so it does not count as used
            if value and (field != "requester" or "@" in value) and (field != "created" or created):
                used.setdefault(header, set()).add(field)
        rows.append({
            "ref": ref, "title": title, "body": f"{ref}\n\n{pick('body')[:20000]}".strip(), "status": _status(pick("status")),
            "priority": _priority(pick("priority")), "customer": customer, "hostname": pick("hostname").lower(),
            "requester": requester[:255].lower() if "@" in requester else "", "assignee": pick("assignee")[:255], "created": created, "raw_status": pick("status"), "contact": requester,
        })
    return {"rows": rows, "skipped": skipped, "undated": undated, "columns_found": list(reader.fieldnames),
            **_columns(list(reader.fieldnames), used, ("number", "body", "status", "priority", "customer", "hostname", "requester", "assignee", "created"))}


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
    mapping: dict[tuple[str, str], int] = {}
    for r in new:
        mapping[(r["raw_status"], r["status"])] = mapping.get((r["raw_status"], r["status"]), 0) + 1
    contacts = sorted({c["contact"] for c in new if c["contact"]}, key=str.lower)
    return {
        "matched_columns": p["matched_columns"], "ignored_columns": p["ignored_columns"], "missing_recommended": p["missing_recommended"],
        "clients_detected": _counted([r["customer"] for r in new]),
        "contacts_detected": {"count": len(contacts), "with_email": sum("@" in c for c in contacts), "values": contacts[:10]},
        "status_mapping": [{"from": raw, "to": to, "count": n} for (raw, to), n in sorted(mapping.items())],
        "tickets_in_file": len(p["rows"]), "tickets_new": len(new), "tickets_already_here": len(p["rows"]) - len(new),
        "by_status": by_status, "without_a_date": p["undated"], "skipped": p["skipped"][:50], "columns_found": p["columns_found"],
        "sample": [{"title": r["title"], "status": r["status"], "priority": r["priority"], "customer": r["customer"]} for r in new[:5]],
    }


@router.post("/tickets/import")
def import_tickets(body: ImportIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Records history only: no emails, no alerts, no automatic fixes, nothing sent back to the old system."""
    _admin(user)
    p = parse_tickets(body.csv, body.default_customer)
    customers = {c.name.strip().lower(): c for c in db.query(Customer).filter(Customer.org_id == user.org_id)}
    devices = _devices_here(db, user.org_id)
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
        device = _find(devices, r["hostname"], r["customer"])  # never another client's device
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
