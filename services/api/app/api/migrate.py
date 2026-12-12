"""Move from another RMM: import clients and devices from a NinjaOne (or similar) CSV export.

Imported devices have no agent yet: they appear as "awaiting_agent" so the pilot can see the whole estate and
install agents against it. Nothing is changed on the old system, and re-importing the same file adds nothing twice.
"""
from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Customer, Device

router = APIRouter()

MAX_ROWS = 5000
ALIASES = {
    "hostname": ("system name", "device name", "display name", "hostname", "name", "computer name", "dns name"),
    "customer": ("organization", "organisation", "client", "customer", "company", "site name", "location"),
    "os": ("os", "operating system", "os name", "os version"),
    "ip": ("ip address", "ip addresses", "ip", "ipv4", "last ip", "public ip"),
    "role": ("role", "device role", "node class", "node role", "device type", "type", "class"),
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
                cust = Customer(org_id=user.org_id, name=r["customer"], notes="Imported from NinjaOne CSV")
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
