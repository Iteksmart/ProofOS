from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.models import Alert, Approval, Automation, AutomationRun, Device, HeldAlert, NetworkDevice, RemediationOutcome, Script, ScriptRun, Ticket
from app.services import kill_switch, monitoring

log = logging.getLogger("proofos.automations")
OFFLINE = "device.offline"


def _matches(condition: str, context: dict, *, strict: bool = False) -> bool:
    if not condition or not condition.strip():
        return True
    try:
        cond = json.loads(condition)
    except (TypeError, ValueError):
        return not strict
    if not isinstance(cond, dict):
        return False
    field = cond.get("field")
    op = cond.get("op", "eq")
    expected = cond.get("value")
    if field is None:
        return not strict
    actual = context.get(field)
    if op == "eq":
        return actual == expected
    if op == "neq":
        return actual != expected
    if op == "in":
        values = expected if isinstance(expected, list) else [expected]
        return actual in values
    if op in {"gt", "lt"}:
        try:
            a, e = float(actual), float(expected)
        except (TypeError, ValueError):
            return False
        return a > e if op == "gt" else a < e
    return not strict


def device_went_offline(db: Session, device: Device) -> None:
    """Run the workspace's "an endpoint goes offline" rules. Call once per outage, after committing. A broken rule must not
    stop the caller, which is watching every other endpoint too."""
    try:
        evaluate(db, device.org_id, OFFLINE, {"device_id": device.id, "hostname": device.hostname, "device_type": device.device_type or "workstation",
                                              "os": device.os or "", "status": "offline"})
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("offline rules failed for device %s: %s", device.id, type(exc).__name__)


def device_came_back(db: Session, org_id: int, device_id: int) -> None:
    """Close what the offline rules raised, like the offline alert itself. The caller commits."""
    db.query(Alert).filter(Alert.org_id == org_id, Alert.device_id == device_id, Alert.kind == OFFLINE, Alert.acked.is_(False)).update(
        {"acked": True}, synchronize_session=False)
    db.query(HeldAlert).filter(HeldAlert.org_id == org_id, HeldAlert.device_id == device_id, HeldAlert.kind == OFFLINE).delete(synchronize_session=False)


def _blast_radius(context: dict) -> int:
    if "device_id" in context and context["device_id"] is not None:
        return 1
    return len(context.get("device_ids", []) or [])


def _safe_path(blast: int) -> str:
    if blast <= 1:
        return "auto"
    if blast <= 5:
        return "semi"
    return "manual"


def simulate(db: Session, org_id: int, trigger: str, context: dict | None = None) -> list[dict]:
    """Dry-run (Digital Twin): what would fire, blast radius, and safe autonomy path."""
    context = context or {}
    autos = (
        db.query(Automation)
        .filter(Automation.org_id == org_id, Automation.enabled.is_(True), Automation.trigger == trigger)
        .all()
    )
    plan = []
    for a in autos:
        matched = _matches(a.condition, context, strict=a.action == "raise_ticket_priority")
        blast = _blast_radius(context)
        safe = _safe_path(blast)
        if a.action == "remediate":
            planned = (
                f"run script #{a.remediation_script_id} on device {context.get('device_id')} "
                f"(autonomy={a.autonomy})"
                if (a.remediation_script_id and context.get("device_id"))
                else "skipped: missing script/device"
            )
        elif a.action == "raise_ticket_priority":
            planned = "Raise an open normal or low priority ticket to high"
        else:
            planned = f"{a.action} (severity {'critical' if a.action == 'alert' else 'warning'})"
        plan.append(
            {
                "automation_id": a.id,
                "name": a.name,
                "trigger": trigger,
                "action": a.action,
                "autonomy": a.autonomy,
                "would_fire": matched,
                "blast_radius": blast,
                "safe_path": safe,
                "condition": a.condition or "",
                "remediation_script_id": a.remediation_script_id,
                "planned": planned if matched else "condition not met",
            }
        )
    return plan


def _already_waiting(db: Session, a: Automation, device_id: int, mode: str) -> bool:
    """An endpoint that keeps dropping off must not pile up the same script, approval or ticket."""
    if mode == "auto":
        found = db.query(ScriptRun.id).filter(ScriptRun.org_id == a.org_id, ScriptRun.device_id == device_id,
                                              ScriptRun.script_id == a.remediation_script_id, ScriptRun.status == "pending")
    elif mode == "manual":
        found = db.query(Ticket.id).filter(Ticket.org_id == a.org_id, Ticket.device_id == device_id, Ticket.title == f"Remediation needed: {a.name}",
                                           Ticket.status.notin_(("closed", "resolved", "cancelled")))
    else:
        found = db.query(Approval.id).filter(Approval.org_id == a.org_id, Approval.requester_id == f"automation:{a.id}",
                                             Approval.target_id == device_id, Approval.status == "pending")
    return found.first() is not None


def evaluate(db: Session, org_id: int, trigger: str, context: dict | None = None) -> list[AutomationRun]:
    """Run enabled automations. Remediation is routed by autonomy:
    manual → escalate to a ticket; semi → human Approval; auto → execute (recorded outcome).
    """
    context = context or {}
    autos = (
        db.query(Automation)
        .filter(Automation.org_id == org_id, Automation.enabled.is_(True), Automation.trigger == trigger)
        .all()
    )
    runs: list[AutomationRun] = []
    for a in autos:
        if not _matches(a.condition, context, strict=a.action == "raise_ticket_priority"):
            run = AutomationRun(org_id=org_id, automation_id=a.id, trigger=trigger, result=f"skipped: condition not met")
            db.add(run)
            runs.append(run)
            continue

        if a.action == "remediate":
            device_id = context.get("device_id")
            device = db.query(Device).filter(Device.id == device_id, Device.org_id == org_id).first() if device_id else None
            script = db.query(Script).filter(Script.id == a.remediation_script_id, Script.org_id == org_id).first() if a.remediation_script_id else None
            from app.services import ai_autonomy

            level = ai_autonomy.for_device(db, device)
            mode = "semi" if level == "ask" and a.autonomy == "auto" else a.autonomy
            if not (device and script):
                result = "remediation skipped: missing script_id or device_id"
            elif level == "off":
                result = "remediation skipped: AI and automation are off for this client"
            elif db.query(NetworkDevice.id).filter(NetworkDevice.device_id == device.id).first():
                result = "remediation skipped: a network device has no agent to run a script"
            elif kill_switch.engaged(db, org_id):
                result = "remediation skipped: the kill switch is engaged"
            elif _already_waiting(db, a, device_id, mode):
                result = "remediation skipped: the one from last time is still waiting"
            elif mode == "manual":
                db.add(
                    Ticket(
                        org_id=org_id,
                        device_id=device_id,
                        title=f"Remediation needed: {a.name}",
                        body=f"Trigger {trigger} on device {device_id}",
                        priority="high",
                        severity="P2",
                    )
                )
                result = f"escalated to human (ticket created)"
            elif mode == "auto":
                db.add(ScriptRun(org_id=org_id, device_id=device_id, script_id=a.remediation_script_id, status="pending"))
                db.add(RemediationOutcome(org_id=org_id, action=a.name, script_id=a.remediation_script_id, device_id=device_id, success=None, note="auto-executed"))
                result = f"auto-executed script #{a.remediation_script_id} on device {device_id}"
                if trigger == OFFLINE:
                    result = f"script #{a.remediation_script_id} is queued and runs if device {device_id} reconnects within 24 hours"
            else:  # semi
                db.add(
                    Approval(
                        org_id=org_id,
                        requester_kind="automation",
                        requester_id=f"automation:{a.id}",
                        kind="script",
                        description=f"Remediation '{a.name}': run script #{a.remediation_script_id}",
                        target_type="device",
                        target_id=device_id,
                        payload=json.dumps({"script_id": a.remediation_script_id, "device_id": device_id}),
                    )
                )
                result = f"remediation pending human approval (script #{a.remediation_script_id}, device {device_id})"
        elif a.action == "raise_ticket_priority":
            ticket = db.query(Ticket).filter(
                Ticket.id == context.get("ticket_id"), Ticket.org_id == org_id
            ).with_for_update().first()
            if trigger == "ticket.opened" and ticket and ticket.status == "open" and ticket.priority in {"normal", "low"}:
                from app.api.tickets import SLA_HOURS
                from app.core.proof import emit

                ticket.priority = "high"
                if ticket.severity != "P1":
                    ticket.severity = "P2"
                created = ticket.created_at or datetime.now(timezone.utc)
                ticket.due_at = created + timedelta(hours=SLA_HOURS["high"])
                emit(db, "ticket.priority.raised", {"ticket_id": ticket.id, "automation_id": a.id, "priority": "high"},
                     {"actor_id": f"automation:{a.id}", "actor_type": "system"},
                     {"org_id": org_id, "ticket_id": ticket.id}, {"reason": "ticket automation"})
                result = f"ticket #{ticket.id} raised to high"
            else:
                result = "skipped: no eligible open ticket"
        elif a.action in {"notify", "alert"}:
            sev = "warning" if a.action == "notify" else "critical"
            alert_context = {key: value for key, value in context.items() if key != "title"}
            message = f"Automation '{a.name}' fired: {trigger} {alert_context}"
            if trigger == OFFLINE and context.get("hostname"):
                message = f"Automation '{a.name}': {context['hostname']} went offline"
            key = monitoring.fingerprint(org_id, context.get("device_id"), trigger, f"automation:{a.id}:{alert_context}")
            result = f"trigger={trigger} action={a.action}"
            if monitoring.held_back(db, org_id, context.get("device_id"), trigger, sev, message, key):
                result += ": held back by a maintenance window"
            else:
                db.add(Alert(org_id=org_id, device_id=context.get("device_id"), kind=trigger, severity=sev, message=message,
                             no_group=trigger == OFFLINE))  # one outage, already alerted: not "several problems"
        else:
            result = f"trigger={trigger} action={a.action}"

        run = AutomationRun(org_id=org_id, automation_id=a.id, trigger=trigger, result=result[:2000])
        db.add(run)
        runs.append(run)

    if runs:
        db.commit()
        for r in runs:
            db.refresh(r)
    return runs
