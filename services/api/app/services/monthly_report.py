"""What was done for one client in one calendar month (UTC), with the signed receipts behind each line.

Every line carries an outcome: done, failed, skipped or open. Failures and skips are listed, not dropped,
and a line with no receipt says so. Internal notes, command text and technician names are never included.
"""
from __future__ import annotations

import base64
import datetime as dt
import json

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.models import (Alert, AutoFix, BackupRun, Customer, Device, Org, Patch, ProofRecord, RemoteSession, Ticket)
from app.services import uptime
from app.services.autofix import PLAYBOOKS

CLOSED = ("resolved", "closed", "cancelled")


def _aware(value: dt.datetime | None) -> dt.datetime | None:
    return value.replace(tzinfo=dt.timezone.utc) if value is not None and value.tzinfo is None else value


def bounds(month: str) -> tuple[dt.datetime, dt.datetime]:
    year, mon = int(month[:4]), int(month[5:7])
    start = dt.datetime(year, mon, 1, tzinfo=dt.timezone.utc)
    return start, dt.datetime(year + mon // 12, mon % 12 + 1, 1, tzinfo=dt.timezone.utc)


def _index(db: Session, org_id: int, start: dt.datetime, end: dt.datetime) -> dict:
    """Receipt ids from the month, keyed by the record they are about."""
    found: dict[tuple, list[str]] = {}

    def add(key: tuple, rid: str) -> None:
        found.setdefault(key, []).append(rid)

    q = (db.query(ProofRecord).filter(ProofRecord.org_id == org_id, ProofRecord.created_at >= start, ProofRecord.created_at < end)
         .order_by(ProofRecord.created_at))
    for rec in q.yield_per(500):
        try:
            body = json.loads(base64.urlsafe_b64decode(rec.canonical_bytes))
            payload, where = body.get("payload") or {}, body.get("where") or {}
        except (ValueError, TypeError, AttributeError):
            continue
        what = rec.what
        if what.startswith("ticket."):
            tid = where.get("ticket_id") or payload.get("ticket_id") or payload.get("id")
            if tid is not None:
                add(("ticket", str(tid)), rec.id)
        elif what.startswith("autofix.") and payload.get("autofix_id") is not None:
            add(("autofix", str(payload["autofix_id"])), rec.id)
            if payload.get("ticket_id") is not None:
                add(("ticket", str(payload["ticket_id"])), rec.id)
        elif what == "patch.deployment.completed":
            for pid in payload.get("patch_ids") or []:
                add(("patch", str(pid)), rec.id)
        elif what.startswith("backup.") and payload.get("run_id") is not None:
            add(("backup", str(payload["run_id"])), rec.id)
        elif what == "remote.session.ended" and payload.get("session_id") is not None:
            add(("remote", str(payload["session_id"])), rec.id)
    return found


def _line(text: str, outcome: str, when: dt.datetime | None, receipts: list[str], detail: str = "") -> dict:
    when = _aware(when)
    return {"text": text[:400], "detail": detail[:400], "outcome": outcome, "date": when.date().isoformat() if when else None, "receipts": receipts[:10]}


def build(db: Session, customer: Customer, month: str, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    start, end = bounds(month)
    org = customer.org_id
    devices = {d.id: d.hostname for d in db.query(Device).filter(Device.org_id == org, Device.customer_id == customer.id)}
    ids = list(devices)
    receipts = _index(db, org, start, end)

    def got(kind: str, key) -> list[str]:
        return receipts.get((kind, str(key)), [])

    def inside(value: dt.datetime | None) -> bool:
        value = _aware(value)
        return value is not None and start <= value < end

    mine = or_(Ticket.customer_id == customer.id, Ticket.device_id.in_(ids)) if ids else Ticket.customer_id == customer.id
    tickets = db.query(Ticket).filter(Ticket.org_id == org, mine).order_by(Ticket.id).all()
    ticket_lines = []
    for t in tickets:
        if t.status in ("resolved", "closed") and inside(t.updated_at):
            ticket_lines.append(_line(f"#{t.id} {t.title}", "done", t.updated_at, got("ticket", t.id), "Resolved"))
        elif t.status == "cancelled" and inside(t.updated_at):
            ticket_lines.append(_line(f"#{t.id} {t.title}", "skipped", t.updated_at, got("ticket", t.id), "Cancelled"))

    patch_lines = []
    if ids:
        for p in db.query(Patch).filter(Patch.org_id == org, Patch.device_id.in_(ids)).order_by(Patch.id):
            proof = got("patch", p.id)
            if not proof:
                continue
            host = devices[p.device_id]
            if p.status == "failed":
                why = "Still needed after the installer finished" if p.verification == "still_offered" else "The installer failed"
                patch_lines.append(_line(f"{p.name} on {host}", "failed", p.updated_at, proof, why))
            elif p.verification == "reboot_pending":
                patch_lines.append(_line(f"{p.name} on {host}", "open", p.updated_at, proof, "Installed; a restart is needed to finish"))
            elif p.verification == "awaiting_rescan":
                patch_lines.append(_line(f"{p.name} on {host}", "open", p.updated_at, proof, "Installed; not yet confirmed by a scan"))
            elif p.status == "installed":
                patch_lines.append(_line(f"{p.name} on {host}", "done", p.updated_at, proof, "Installed, confirmed by a scan" if p.verification == "confirmed" else "Installed"))

    backup_lines = []
    if ids:
        runs = (db.query(BackupRun).filter(BackupRun.org_id == org, BackupRun.device_id.in_(ids), BackupRun.finished_at >= start,
                BackupRun.finished_at < end).order_by(BackupRun.id).all())
        groups: dict[tuple, list] = {}
        for r in runs:
            groups.setdefault((r.device_id, r.kind, "done" if r.status == "success" else "failed"), []).append(r)
        names = {"backup": "Backups", "restore_test": "Restore tests", "restore": "Restores"}
        for (device_id, kind, outcome), rows in groups.items():
            proof = [rid for r in reversed(rows) for rid in got("backup", r.id)]
            word = "succeeded" if outcome == "done" else "did not succeed"
            backup_lines.append(_line(f"{names.get(kind, kind)} on {devices[device_id]}", outcome, rows[-1].finished_at, proof, f"{len(rows)} {word}"))

    fix_lines = []
    if ids:
        words = {"fixed": "done", "failed": "failed", "declined": "skipped", "skipped": "skipped"}
        details = {"fixed": "Fixed and checked", "failed": "Not fixed automatically; passed to a technician", "declined": "Proposed and declined", "skipped": "No automatic action taken"}
        for f in db.query(AutoFix).filter(AutoFix.org_id == org, AutoFix.device_id.in_(ids), AutoFix.created_at >= start, AutoFix.created_at < end).order_by(AutoFix.id):
            label = PLAYBOOKS.get(f.playbook, ("Alert reviewed",))[0]
            fix_lines.append(_line(f"{label} on {devices[f.device_id]}", words.get(f.status, "open"), f.finished_at or f.created_at, got("autofix", f.id), details.get(f.status, "In progress")))

    remote_lines = []
    if ids:
        for s in db.query(RemoteSession).filter(RemoteSession.org_id == org, RemoteSession.device_id.in_(ids), RemoteSession.status == "ended",
                                                RemoteSession.ended_at >= start, RemoteSession.ended_at < end).order_by(RemoteSession.id):
            what = {"kvm": "Screen session", "files": "File transfer session", "console": "Terminal session"}.get(s.kind, "Remote session")
            seconds = int((_aware(s.ended_at) - _aware(s.created_at)).total_seconds()) if s.created_at else 0
            remote_lines.append(_line(f"{what} on {devices[s.device_id]}", "done", s.ended_at, got("remote", s.id), f"{max(1, round(seconds / 60))} min"))

    risk_lines = []
    for t in tickets:
        if t.status not in CLOSED:
            risk_lines.append(_line(f"#{t.id} {t.title}", "open", t.created_at, got("ticket", t.id), "Ticket still open"))
    if ids:
        for p in db.query(Patch).filter(Patch.org_id == org, Patch.device_id.in_(ids), Patch.severity == "critical", Patch.status == "pending").order_by(Patch.id):
            risk_lines.append(_line(f"{p.name} on {devices[p.device_id]}", "open", None, [], "Critical update not installed yet"))
        for a in db.query(Alert).filter(Alert.org_id == org, Alert.device_id.in_(ids), Alert.acked.is_(False)).order_by(Alert.id):
            risk_lines.append(_line(a.message, "open", a.created_at, [], "Open alert"))

    sections = [
        {"title": "Support tickets", "lines": ticket_lines, "empty": "No tickets were closed this month."},
        {"title": "Updates", "lines": patch_lines, "empty": "No updates were installed through ProofOS this month."},
        {"title": "Backups and restore tests", "lines": backup_lines, "empty": "No backups or restore tests ran through ProofOS this month."},
        {"title": "Automatic fixes", "lines": fix_lines, "empty": "No automatic fixes were attempted this month."},
        {"title": "Remote support", "lines": remote_lines, "empty": "No remote support sessions this month."},
        {"title": "Still needs attention", "lines": risk_lines, "empty": "Nothing was open when this report was made."},
    ]
    totals = {k: 0 for k in ("done", "failed", "skipped", "open")}
    for section in sections:
        for line in section["lines"]:
            totals[line["outcome"]] += 1
    provider = db.get(Org, org)
    return {"version": 1, "client": customer.name, "provider": provider.name if provider else "", "month": month,
            "complete_month": now >= end, "computers": len(devices), "made_at": now.isoformat(timespec="seconds"),
            "totals": totals, "sections": sections, "availability": uptime.build(db, org, devices, start, min(end, now + dt.timedelta(seconds=1)))}
