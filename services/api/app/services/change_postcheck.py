"""The check after a change: did the computers it touched come back healthy?

Ten minutes after a change is marked implemented, each computer it names is looked at again, using only what
ProofOS measures itself: did the agent report in after the change, did a new critical alert open, and did any
monitor on it fail since. A computer with no agent and no monitor cannot be checked, and the result says so
instead of calling it fine. A change is never marked passed on silence alone.
"""
from __future__ import annotations

import datetime as dt
import json
import logging

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Alert, ChangeRequest, Device, MonitorCheck, Ticket, TicketComment
from app.services import monitoring

log = logging.getLogger("proofos.change_postcheck")
SETTLE = dt.timedelta(minutes=10)
FAILED = ("critical", "unknown")
SYSTEM = {"actor_id": "change-postcheck", "actor_type": "system"}
KIND = "change.postcheck"


def _aware(t):
    return t.replace(tzinfo=dt.timezone.utc) if t is not None and t.tzinfo is None else t


def _ids(change: ChangeRequest) -> list[int]:
    try:
        return [int(x) for x in json.loads(change.device_ids or "[]")]
    except (ValueError, TypeError):
        return []


def _computer(db: Session, change: ChangeRequest, device: Device) -> dict:
    since = _aware(change.implemented_at)
    problems, good, unchecked = [], [], []
    if device.secret_hash:
        if _aware(device.last_seen) and _aware(device.last_seen) >= since:
            good.append("reported in after the change")
        else:
            problems.append("has not reported in since the change")
    alerts = (db.query(Alert).filter(Alert.org_id == change.org_id, Alert.device_id == device.id, Alert.severity == "critical",
              Alert.acked.is_(False), Alert.created_at >= since).order_by(Alert.id).limit(3).all())
    problems += [f"a critical alert opened: {a.message[:160]}" for a in alerts]
    latest: dict[tuple, MonitorCheck] = {}
    for row in db.query(MonitorCheck).filter(MonitorCheck.org_id == change.org_id, MonitorCheck.device_id == device.id,
                                             MonitorCheck.created_at >= since).order_by(MonitorCheck.id):
        latest[(row.kind, row.target)] = row
    for (kind, target), row in latest.items():
        (problems if row.status in FAILED else good).append(f"{kind} check on {target or device.hostname} {'is failing' if row.status in FAILED else 'passes'}")
    if not device.secret_hash and not latest:
        unchecked.append("has no agent and no monitor, so nothing could be measured")
    state = "failed" if problems else "passed" if good else "unchecked"
    return {"device_id": device.id, "hostname": device.hostname, "state": state, "problems": problems, "good": good, "unchecked": unchecked}


def evaluate(db: Session, change: ChangeRequest, actor: dict | None = None) -> dict:
    devices = db.query(Device).filter(Device.org_id == change.org_id, Device.id.in_(_ids(change))).all() if _ids(change) else []
    computers = [_computer(db, change, d) for d in sorted(devices, key=lambda d: d.hostname)]
    states = {c["state"] for c in computers}
    status = "unchecked" if not computers else "failed" if "failed" in states else "passed" if "passed" in states else "unchecked"
    now = dt.datetime.now(dt.timezone.utc)
    detail = {"computers": computers, "checked_at": now.isoformat(),
              "summary": {"passed": "Every computer that could be measured is healthy.", "failed": "At least one computer has a problem since the change.",
                          "unchecked": "Nothing could be measured, so this change has not been confirmed." if computers else "The change names no computers, so there was nothing to check."}[status]}
    if status == "passed" and "unchecked" in states:
        detail["summary"] = "Every computer that could be measured is healthy. Some could not be measured."
    change.postcheck_status, change.postcheck_at, change.postcheck_detail = status, now, json.dumps(detail)
    key = f"change:{change.id}"
    if status == "failed":
        names = ", ".join(c["hostname"] for c in computers if c["state"] == "failed")
        monitoring.raise_alert(db, change.org_id, None, KIND, "warning", f"Change #{change.id} \u201c{change.title[:100]}\u201d: the check afterwards found a problem on {names}", key)
    else:
        monitoring.resolve_alert(db, change.org_id, None, KIND, key)
    if change.ticket_id and db.query(Ticket.id).filter(Ticket.id == change.ticket_id, Ticket.org_id == change.org_id).first():
        lines = [f"Check after change #{change.id}: {detail['summary']}"]
        for c in computers:
            lines.append(f"- {c['hostname']}: " + "; ".join(c["problems"] + c["good"] + c["unchecked"]))
        db.add(TicketComment(ticket_id=change.ticket_id, org_id=change.org_id, author="change-management", body="\n".join(lines)[:6000], public=False))
    db.commit()
    emit(db, "change.postcheck", {"id": change.id, "status": status, "computers": [{"id": c["device_id"], "state": c["state"]} for c in computers]},
         actor or SYSTEM, {"org_id": change.org_id}, {"reason": "check after the change"})
    return detail


def sweep(db: Session, now: dt.datetime | None = None) -> int:
    now = now or dt.datetime.now(dt.timezone.utc)
    due = [c for c in db.query(ChangeRequest).filter(ChangeRequest.status == "implemented", ChangeRequest.postcheck_status == "",
           ChangeRequest.implemented_at.isnot(None)).limit(50).all() if _aware(c.implemented_at) + SETTLE <= now]
    done = 0
    for change in due:
        try:
            evaluate(db, change)
            done += 1
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("post-check for change %s failed", change.id)
    return done
