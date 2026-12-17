"""One incident on one screen: what it affects, what was done about it, who allowed that, and whether it worked.

Everything here is read from records that already exist. An action is only called checked when a separate
check ran after it; a job that merely exited cleanly is reported as having run.
"""
from __future__ import annotations

import datetime as dt
import json

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core import proof
from app.models.models import (AccessGrant, Alert, AlertIncident, Approval, AutoFix, Customer, Device, ProofRecord, Script,
                               ScriptRun, Ticket, User)
from app.services import autofix, topology

CAPABILITIES = {"desktop": "Remote desktop", "files": "File access", "terminal": "Terminal access", "device_command": "A command"}
AFTER = dt.timedelta(hours=1)


def _aware(t):
    return t.replace(tzinfo=dt.timezone.utc) if t is not None and t.tzinfo is None else t


def _json(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _fix(row: AutoFix, host: str, approval: Approval | None) -> dict:
    detail = _json(row.detail)
    if approval is not None and approval.status == "approved":
        allowed = f"Approved by {approval.decided_by or 'a person'}"
    elif approval is not None and approval.status == "denied":
        allowed = f"Declined by {approval.decided_by or 'a person'}"
    elif row.mode == "approval":
        allowed = "Waiting for someone to approve it"
    elif row.status == "skipped":
        allowed = "Nothing was run"
    else:
        allowed = "Ran automatically under this workspace\u2019s auto-fix settings"
    passed = detail.get("check_passed")
    if passed is True:
        state, result = "checked", f"Checked afterwards: {detail.get('check_result', 'the check passed')}."
    elif passed is False:
        state, result = "failed", f"Checked afterwards: {detail.get('check_result', 'the check did not pass')}"
    elif row.status in ("running", "verifying", "awaiting_approval"):
        state, result = "waiting", {"running": "Running now.", "verifying": "Ran. Waiting for the check afterwards.", "awaiting_approval": "Has not run."}[row.status]
    elif row.status == "failed":
        state, result = "failed", "It did not complete."
    elif row.status == "declined":
        state, result = "none", "Not applied."
    elif row.status == "skipped":
        state, result = "none", row.reason or "No fix was tried."
    else:
        state, result = "ran", "Recorded as done. No separate check is on record."
    if detail.get("undo_run_id"):
        result += f" An undo was sent afterwards (run #{detail['undo_run_id']})."
    label = autofix.PLAYBOOKS.get(row.playbook, ("No fix",))[0]
    return {"kind": "autofix", "at": _aware(row.created_at), "title": label, "where": host, "allowed": allowed,
            "state": state, "result": result[:900], "ticket_id": row.ticket_id}


def _run(run: ScriptRun, name: str, host: str) -> dict:
    if run.status == "completed" and run.exit_code in (0, None):
        state, result = "ran", "Finished without an error. No separate check is on record."
    elif run.status in ("completed", "failed"):
        state, result = "failed", f"It failed (exit code {run.exit_code})."
    elif run.status in ("cancelled", "expired"):
        state, result = "none", f"It was {run.status} and did not finish."
    else:
        state, result = "waiting", "Has not finished."
    return {"kind": "job", "at": _aware(run.created_at), "title": name, "where": host, "allowed": "",
            "state": state, "result": result, "ticket_id": None}


def _grant(row: AccessGrant, host: str, emails: dict[int, str]) -> dict:
    asked = emails.get(row.requester_id, "a technician")
    if row.approver_id:
        verb = "Refused" if row.status in ("denied", "rejected") else "Approved"
        allowed = f"Asked for by {asked}. {verb} by {emails.get(row.approver_id, 'another person')}"
    else:
        allowed = f"Asked for by {asked}. Not decided"
    return {"kind": "access", "at": _aware(row.created_at), "title": f"{CAPABILITIES.get(row.capability, row.capability)} for {row.minutes} minutes",
            "where": host, "allowed": allowed, "state": "none", "result": f"Reason given: {row.reason}"[:900], "ticket_id": row.ticket_id}


def _receipts(db: Session, incident: AlertIncident, start: dt.datetime, fix_ids: set[int]) -> list[dict]:
    rows = (db.query(ProofRecord).filter(ProofRecord.org_id == incident.org_id, ProofRecord.created_at >= start,
            or_(ProofRecord.what.like("incident.%"), ProofRecord.what.like("autofix.%")))
            .order_by(ProofRecord.created_at.desc()).limit(2000).all())
    found = []
    for rec in rows:
        payload = (proof.decode_canonical(rec) or {}).get("payload") or {}
        mine = payload.get("incident_id") == incident.id if rec.what.startswith("incident.") else payload.get("autofix_id") in fix_ids
        if mine:
            found.append({"id": rec.id, "what": rec.what, "at": _aware(rec.created_at), "verified": proof.verify(rec)["verified"]})
    return found[::-1][:100]


def _verdict(incident: AlertIncident, uncleared: int, actions: list[dict]) -> dict:
    checked = sum(1 for a in actions if a["state"] == "checked")
    if incident.status == "open":
        text = f"Still open. {uncleared} {'alert has' if uncleared == 1 else 'alerts have'} not cleared." if uncleared else "Every alert has cleared. It will close by itself in a moment."
        return {"state": "open", "text": text}
    if checked:
        return {"state": "checked", "text": f"Resolved. {checked} {'fix was' if checked == 1 else 'fixes were'} checked afterwards and passed."}
    return {"state": "unchecked", "text": "Resolved, but no check afterwards is on record. Confirm with the client before you call it fixed."}


def build(db: Session, incident: AlertIncident) -> dict:
    org = incident.org_id
    alerts = db.query(Alert).filter(Alert.incident_id == incident.id, Alert.org_id == org).all()
    first = min((_aware(a.created_at) for a in alerts), default=_aware(incident.created_at))
    start = first - dt.timedelta(minutes=15)
    end = _aware(incident.resolved_at) + AFTER if incident.resolved_at else dt.datetime.now(dt.timezone.utc)
    ids = {a.device_id for a in alerts if a.device_id}
    devices = db.query(Device).filter(Device.org_id == org, Device.id.in_(ids)).all() if ids else []
    hosts = {d.id: d.hostname for d in devices}

    actions: list[dict] = []
    fixes = db.query(AutoFix).filter(AutoFix.org_id == org, AutoFix.alert_id.in_([a.id for a in alerts])).all() if alerts else []
    approval_ids = {f.approval_id for f in fixes if f.approval_id}
    approvals = {a.id: a for a in db.query(Approval).filter(Approval.org_id == org, Approval.id.in_(approval_ids)).all()} if approval_ids else {}
    own_runs: set[int] = set()
    for f in fixes:
        detail = _json(f.detail)
        own_runs |= {x for x in (f.run_id, detail.get("check_run_id"), detail.get("undo_run_id")) if x}
        actions.append(_fix(f, hosts.get(f.device_id, ""), approvals.get(f.approval_id)))
    truncated = False
    if hosts:
        runs = (db.query(ScriptRun, Script.name).join(Script, (Script.id == ScriptRun.script_id) & (Script.org_id == ScriptRun.org_id))
                .filter(ScriptRun.org_id == org, ScriptRun.device_id.in_(hosts), ScriptRun.created_at >= first, ScriptRun.created_at <= end)
                .order_by(ScriptRun.id).limit(201).all())
        truncated = len(runs) > 200
        actions += [_run(r, name, hosts[r.device_id]) for r, name in runs[:200] if r.id not in own_runs]
        grants = (db.query(AccessGrant).filter(AccessGrant.org_id == org, AccessGrant.target_id.in_(hosts), AccessGrant.capability.in_(CAPABILITIES),
                  AccessGrant.created_at >= start, AccessGrant.created_at <= end).all())
        people = {g.requester_id for g in grants} | {g.approver_id for g in grants if g.approver_id}
        emails = dict(db.query(User.id, User.email).filter(User.org_id == org, User.id.in_(people)).all()) if people else {}
        actions += [_grant(g, hosts[g.target_id], emails) for g in grants]
    actions.sort(key=lambda a: a["at"])

    ticket_ids = {a["ticket_id"] for a in actions if a["ticket_id"]}
    matches = [Ticket.id.in_(ticket_ids)]
    if hosts:
        matches.append(Ticket.device_id.in_(hosts) & (Ticket.created_at >= start) & (Ticket.created_at <= end))
    tickets = db.query(Ticket).filter(Ticket.org_id == org, or_(*matches)).order_by(Ticket.id).limit(50).all()

    client_ids = {d.customer_id for d in devices if d.customer_id}
    clients = sorted(n for (n,) in db.query(Customer.name).filter(Customer.org_id == org, Customer.id.in_(client_ids)).all()) if client_ids else []
    impact = topology.device_impact(db, org, devices) if devices else {"summary": "The computers on these alerts are no longer in ProofOS.", "services": []}
    uncleared = sum(1 for a in alerts if not a.acked)
    return {
        "affected": {"clients": clients, "computers": [{"id": d.id, "hostname": d.hostname, "status": d.status} for d in sorted(devices, key=lambda d: d.hostname)],
                     "summary": impact["summary"], "services": impact["services"]},
        "actions": actions, "actions_truncated": truncated,
        "tickets": [{"id": t.id, "title": t.title, "status": t.status} for t in tickets],
        "receipts": _receipts(db, incident, start, {f.id for f in fixes}),
        "verdict": _verdict(incident, uncleared, actions),
    }
