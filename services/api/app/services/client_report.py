"""One customer's readiness: patches, backups and restore tests, recovery, threats, tickets and the receipts behind them.

Missing data is reported as missing, never as good: an endpoint with no patch list or no backup says so.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.proof import verify
from app.models.models import (BackupAssignment, BackupRun, ContinuumService, Customer, Device, Patch, ProofRecord,
                               SecurityIncident, SecurityPolicy, Ticket)
from app.services.continuum import _jl, aware, readiness

FRESH_BACKUP_HOURS = 48
RESTORE_DAYS = 30
SCAN_LIMIT = 20000  # newest ledger records searched for this customer's endpoints
CLOSED = ("resolved", "closed", "cancelled")


def _receipts(db: Session, org_id: int, device_ids: set[int], since: datetime) -> dict:
    by_kind: dict[str, int] = {}
    latest, total, scanned = [], 0, 0
    q = db.query(ProofRecord).filter(ProofRecord.org_id == org_id, ProofRecord.created_at >= since).order_by(ProofRecord.created_at.desc())
    for rec in q.limit(SCAN_LIMIT).yield_per(500):
        scanned += 1
        try:
            body = json.loads(base64.urlsafe_b64decode(rec.canonical_bytes))
            found = (body.get("where") or {}).get("device_id") or (body.get("payload") or {}).get("device_id")
            if found is None or int(found) not in device_ids:
                continue
        except (ValueError, TypeError, AttributeError):
            continue
        total += 1
        by_kind[rec.what] = by_kind.get(rec.what, 0) + 1
        if len(latest) < 20:
            latest.append({"id": rec.id, "what": rec.what, "when": aware(rec.created_at), "verified": bool(verify(rec).get("verified"))})
    return {"total": total, "by_kind": dict(sorted(by_kind.items(), key=lambda kv: -kv[1])), "latest": latest, "truncated": scanned >= SCAN_LIMIT}


def build(db: Session, customer: Customer, days: int) -> dict:
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    org = customer.org_id
    devices = db.query(Device).filter(Device.org_id == org, Device.customer_id == customer.id).order_by(Device.hostname).all()
    ids = {d.id for d in devices}
    patches = db.query(Patch).filter(Patch.org_id == org, Patch.device_id.in_(ids)).all() if ids else []
    assignments = db.query(BackupAssignment).filter(BackupAssignment.org_id == org, BackupAssignment.device_id.in_(ids)).all() if ids else []
    endpoints = []
    for d in devices:
        mine = [p for p in patches if p.device_id == d.id]
        backups = [a for a in assignments if a.device_id == d.id]
        last = max((aware(a.last_success_at) for a in backups if a.last_success_at), default=None)
        test = (db.query(BackupRun).filter(BackupRun.org_id == org, BackupRun.device_id == d.id, BackupRun.kind == "restore_test",
                                           BackupRun.status == "success").order_by(BackupRun.id.desc()).first())
        tested = aware(test.finished_at) if test else None
        endpoints.append({
            "hostname": d.hostname, "type": d.device_type, "os": d.os, "status": d.status,
            "patch_data": bool(mine),
            "patches_waiting": sum(p.status in ("pending", "failed") for p in mine),
            "critical_waiting": sum(p.status in ("pending", "failed") and p.severity == "critical" for p in mine),
            "backup_set_up": bool(backups),
            "last_backup": last,
            "backup_fresh": bool(last and now - last <= timedelta(hours=FRESH_BACKUP_HOURS)),
            "last_restore_test": tested,
            "restore_proven": bool(tested and now - tested <= timedelta(days=RESTORE_DAYS)),
        })
    services = []
    for s in db.query(ContinuumService).filter(ContinuumService.org_id == org).order_by(ContinuumService.id):
        if ids.intersection(_jl(s.device_ids, [])):
            r = readiness(db, s)
            services.append({"name": s.name, "score": r["score"], "status": r["status"], "findings": r["findings"]})
    policy = db.get(SecurityPolicy, org)
    incidents = (db.query(SecurityIncident).filter(SecurityIncident.org_id == org, SecurityIncident.device_id.in_(ids),
                                                   SecurityIncident.created_at >= since).all() if ids else [])
    tickets = db.query(Ticket).filter(Ticket.org_id == org, Ticket.customer_id == customer.id)
    return {
        "customer": customer.name, "days": days, "generated_at": now,
        "summary": {
            "endpoints": len(devices),
            "online": sum(d.status == "online" for d in devices),
            "with_patch_data": sum(e["patch_data"] for e in endpoints),
            "patches_waiting": sum(e["patches_waiting"] for e in endpoints),
            "critical_waiting": sum(e["critical_waiting"] for e in endpoints),
            "backed_up": sum(e["backup_fresh"] for e in endpoints),
            "restore_proven": sum(e["restore_proven"] for e in endpoints),
        },
        "endpoints": endpoints,
        "recovery": services,
        "threats": {"monitoring_on": bool(policy and policy.enabled), "incidents": len(incidents),
                    "still_open": sum(i.status == "open" for i in incidents),
                    "items": [{"title": i.title, "severity": i.severity, "status": i.status} for i in incidents[:20]]},
        "tickets": {"opened": tickets.filter(Ticket.created_at >= since).count(),
                    "closed": tickets.filter(Ticket.status.in_(("resolved", "closed")), Ticket.updated_at >= since).count(),
                    "open_now": tickets.filter(Ticket.status.notin_(CLOSED)).count()},
        "receipts": _receipts(db, org, ids, since) if ids else {"total": 0, "by_kind": {}, "latest": [], "truncated": False},
    }
