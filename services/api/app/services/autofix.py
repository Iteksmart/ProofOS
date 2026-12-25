"""Nemotron auto-fix: an alert opens, Nemotron picks a fix from a fixed list, ProofOS opens a ticket, runs it,
runs a separate read-only check afterwards, writes everything into the ticket and closes it only if that check passes.

Safety rules (they are in code, not in the model's hands):
- Nemotron only chooses a playbook key from the list offered for that alert; it never writes commands.
- Each workspace switches auto-fix on, and chooses which playbooks may run without a person.
- Risky changes (firewall rules) are never applied automatically: they become an approval request.
- At most one fix per endpoint per hour and 30 per workspace per day; the kill switch stops all of them.
- If Nemotron cannot be reached, nothing runs.
- A fix that did not work, or a problem that returns within 24 hours, leaves the ticket open for a person.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import (Alert, Approval, AutoFix, AutoFixSetting, BackupAssignment, BackupRun, Device, ScriptRun,
                               StorageSample, Ticket, TicketComment)
from app.services import ai_autonomy, kill_switch, storage
from app.services.execution import queue_command

log = logging.getLogger("proofos.autofix")
AUTHOR = "Nemotron (ProofOS auto-fix)"
WHO = {"actor_id": "nemotron-autofix", "actor_type": "ai"}
DEVICE_GAP = dt.timedelta(hours=1)
DAILY_CAP = 30
LOOKBACK = dt.timedelta(hours=24)
RUN_TIMEOUT = dt.timedelta(minutes=30)
SERVICE_SETTLE = dt.timedelta(minutes=3)  # a service that crashes on start is usually down again by now
# A ticket an end user opened in the portal is picked up by the fix for the problem they chose, and no other.
TICKET_CATEGORY = {"disk_temp": "disk_space", "disk_recycle": "disk_space", "disk_update_cache": "disk_space", "service_restart": "service_stopped"}

# key: (label, alert kinds, mode, description shown to Nemotron and in the console)
PLAYBOOKS = {
    "disk_temp": ("Delete temporary files older than 7 days", {"storage.full", "storage.forecast", "threshold_disk"}, "auto",
                  "Frees space by deleting temp files older than 7 days (Windows temp folders, or /tmp on Linux and macOS)."),
    "disk_recycle": ("Empty recycle bins (Windows) / old journal (Linux)", {"storage.full", "storage.forecast", "threshold_disk"}, "auto",
                     "Frees more space: empties recycle bins on Windows, trims the system journal to 14 days on Linux."),
    "disk_update_cache": ("Clear Windows Update download cache", {"storage.full", "threshold_disk"}, "auto",
                          "Windows only. Deletes already-downloaded update files; Windows downloads them again if needed."),
    "backup_retry": ("Retry the failed backup once", {"backup.failed", "backup.missed"}, "auto",
                     "Starts the endpoint's backup again. Many failures are a network blip or a busy file."),
    "service_restart": ("Restart the stopped service", {"monitor.service"}, "auto",
                        "Starts a Windows or Linux service that a service monitor found stopped, then checks it is running."),
    "firewall_block": ("Block the exposed port in the endpoint's firewall", {"security"}, "approval",
                       "Adds an inbound block rule for RDP, SMB or VNC. Could lock out admins who use it, so a person approves it."),
}
DEFAULT_ON = ["disk_temp", "backup_retry", "firewall_block"]  # recycle bins hold files people may want back: opt in
EXPOSED = {"rdp": 3389, "smb": 445, "vnc": 5900}


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _aware(t):
    return t.replace(tzinfo=dt.timezone.utc) if t is not None and t.tzinfo is None else t


def settings_for(db: Session, org_id: int) -> AutoFixSetting:
    s = db.get(AutoFixSetting, org_id)
    if s is None:
        s = AutoFixSetting(org_id=org_id, enabled=False, playbooks=json.dumps(DEFAULT_ON), updated_by="")
        db.add(s)
        db.flush()
    return s


def candidates(alert: Alert, device: Device | None, enabled: list[str]) -> list[str]:
    out = []
    for key, (_, kinds, _, _) in PLAYBOOKS.items():
        if key not in enabled or alert.kind not in kinds or device is None:
            continue
        win = storage.is_windows(device.os)
        if key == "disk_update_cache" and not win:
            continue
        if key == "firewall_block" and not _exposed_service(alert.message):
            continue
        if key == "service_restart" and (not _stopped_service(alert.message) or "mac" in (device.os or "").lower()):
            continue
        out.append(key)
    return out


def _exposed_service(message: str) -> str | None:
    m = re.search(r"\b(RDP|SMB|VNC) is reachable", message or "")
    return m.group(1).lower() if m else None


def _stopped_service(message: str) -> str | None:
    """The service a monitor reported as stopped. Only plain service-name characters are ever put in a command."""
    m = re.search(r": service ([A-Za-z0-9_.@$\- ]{1,100}?) is (stopped|inactive|failed)\b", message or "")
    return m.group(1) if m and not m.group(1).startswith("-") else None


def choose(alert: Alert, device: Device, options: list[str]) -> tuple[str | None, str]:
    """Nemotron picks one key from `options`, or none. Without Nemotron nothing is chosen."""
    from app.services import ai_guard, llm

    if ai_guard.suspicious([alert.message, device.hostname, device.os]):
        return None, ai_guard.HELD
    client = llm.get_llm_client(alert.org_id)
    if client is None:
        return None, "Nemotron is not reachable"
    menu = "\n".join(f"- {k}: {PLAYBOOKS[k][3]}" for k in options)
    prompt = (f"An alert opened on endpoint {device.hostname} ({device.os}).\nAlert kind: {alert.kind}\nSeverity: {alert.severity}\n"
              f"Message: {alert.message[:600]}\n\nYou may choose ONE of these fixes, or none if none fits:\n{menu}\n\n"
              'Answer with JSON only: {"fix": "<key or none>", "reason": "<one sentence>"}')
    try:
        text = client.chat([{"role": "user", "content": prompt}], max_tokens=200)
    except Exception as exc:  # noqa: BLE001
        return None, f"Nemotron did not answer: {exc}"[:300]
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    fix = str(data.get("fix", "")).strip()
    reason = str(data.get("reason", "")).strip()[:500]
    if fix not in options:  # anything else, including "none" or an invented key, means: do nothing
        return None, reason or "Nemotron chose no fix"
    return fix, reason or "chosen by Nemotron"


def _free_bytes(db: Session, device: Device) -> int | None:
    s = (db.query(StorageSample).filter(StorageSample.device_id == device.id)
         .order_by(StorageSample.at.desc()).first())
    return None if s is None else s.total_bytes - s.used_bytes


def _command(key: str, device: Device, alert: Alert) -> str:
    opts = storage.cleanup_options(device.os)
    win = storage.is_windows(device.os)
    if key == "disk_temp":
        return opts["temp"][1]
    if key == "disk_recycle":
        return opts["recycle_bin" if win else "journal"][1]
    if key == "disk_update_cache":
        return opts["update_cache"][1]
    if key == "service_restart":
        name = _stopped_service(alert.message)
        if win:
            return storage.PS + f"Start-Service -Name '{name}' -ErrorAction Stop; Start-Sleep -Seconds 5; 'SERVICE|' + (Get-Service -Name '{name}').Status"
        return f"systemctl restart -- '{name}' && sleep 5 && echo \"SERVICE|$(systemctl is-active -- '{name}')\""
    if key == "firewall_block":
        svc = _exposed_service(alert.message)
        port = EXPOSED[svc]
        if win:
            return (storage.PS + f"New-NetFirewallRule -DisplayName 'ProofOS: block {svc.upper()} (approved auto-fix)' -Direction Inbound "
                    f"-Protocol TCP -LocalPort {port} -Action Block | Out-Null; 'BLOCKED|{port}'")
        return f"iptables -I INPUT -p tcp --dport {port} -j DROP && echo 'BLOCKED|{port}'"
    raise ValueError(key)


def _check_command(fix: AutoFix, device: Device, alert: Alert) -> tuple[str, int | None]:
    """A read-only measurement, run separately from the fix. Returns (command, disk limit in percent or None)."""
    win = storage.is_windows(device.os)
    if fix.playbook == "service_restart":
        name = _stopped_service(alert.message)
        if win:
            return storage.PS + f"'CHECK|' + (Get-Service -Name '{name}' -ErrorAction Stop).Status", None
        return f"echo \"CHECK|$(systemctl is-active -- '{name}')\"", None
    stated = re.search(r"\(limit (\d{1,3})%\)", alert.message or "")
    limit = int(stated.group(1)) if stated else 90 if alert.kind == "threshold_disk" else 85
    if win:
        drive = re.search(r"(?<![A-Za-z])([A-Z]):", alert.message or "")
        letter = drive.group(1) if drive else "C"
        return (storage.PS + f"$d = Get-CimInstance Win32_LogicalDisk -Filter \"DeviceID='{letter}:'\"; "
                "if (-not $d -or -not $d.Size) { throw 'volume not found' }; "
                "'CHECK|' + [math]::Round(100 * ($d.Size - $d.FreeSpace) / $d.Size)"), limit
    return "df -P / | awk 'NR==2 {gsub(\"%\",\"\",$5); print \"CHECK|\" $5}'", limit


def _verify(db: Session, fix: AutoFix, detail: dict, alert: Alert | None) -> None:
    """Second stage: measure the result with its own command, and close the ticket only if the problem is gone."""
    due = dt.datetime.fromisoformat(detail["check_after"])
    if _now() < due:
        return
    device = db.get(Device, fix.device_id) if fix.device_id else None
    if device is None or alert is None:
        _close(db, fix, "failed", "The fix ran, but the computer or its alert no longer exists, so the result could not be checked.", close_ticket=False)
        db.commit()
        return
    run = db.get(ScriptRun, detail["check_run_id"]) if detail.get("check_run_id") else None
    if run is None:
        body, limit = _check_command(fix, device, alert)
        try:
            run = queue_command(db, fix.org_id, device.id, body, WHO)
        except Exception as exc:  # noqa: BLE001 - remote execution off, kill switch, ...
            _close(db, fix, "failed", f"The fix ran, but the check afterwards could not start: {getattr(exc, 'detail', exc)}. A technician should confirm it.", close_ticket=False)
            db.commit()
            return
        detail.update({"check_run_id": run.id, "check_limit": limit, "check_queued_at": _now().isoformat()})
        fix.detail = json.dumps(detail)
        note(db, fix.ticket_id, fix.org_id, f"Checking the result on {device.hostname} before closing this ticket (run #{run.id}).")
        db.commit()
        return
    if run.status not in ("completed", "failed", "cancelled", "expired"):
        if _now() - dt.datetime.fromisoformat(detail["check_queued_at"]) > RUN_TIMEOUT:
            _close(db, fix, "failed", "The fix ran, but the computer did not answer the check within 30 minutes. A technician should confirm it.", close_ticket=False)
            db.commit()
        return
    value = next((x.split("|", 1)[1].strip().lower() for x in (run.output or "").splitlines() if x.startswith("CHECK|")), "")
    limit = detail.get("check_limit")
    if run.exit_code != 0 or not value or (limit is not None and not value.isdigit()):
        ok, found = False, f"the check did not return a result (exit code {run.exit_code}). Output:\n{(run.output or '')[-800:]}"
    elif limit is None:
        ok = value in ("running", "active")
        found = f"the service is {value}"
    else:
        ok = int(value) < limit
        found = f"the disk is {value}% full (it needs to be under {limit}%)"
    detail.update({"check_passed": ok, "check_result": found})
    fix.detail = json.dumps(detail)
    if ok:
        _close(db, fix, "fixed", f"Checked after the fix: {found}. Closing.", close_ticket=True)
        t = db.get(Ticket, fix.ticket_id) if fix.ticket_id else None
        if t is not None and t.requester_email:
            what = "freed up space on your computer" if limit is not None else "restarted the service that had stopped"
            db.add(TicketComment(ticket_id=t.id, org_id=fix.org_id, author="Support", public=True,
                                 body=f"We {what} and checked that it worked. Reply here if you still see the problem."))
    else:
        _close(db, fix, "failed", f"Not closing this ticket. The fix ran, but when we checked afterwards {found}\n\n"
               f"Tried: {PLAYBOOKS[fix.playbook][0]} (run #{fix.run_id}). Check: run #{run.id}. A technician needs to take it from here.", close_ticket=False)
    db.commit()


def _ticket(db: Session, alert: Alert, device: Device, key: str, reason: str) -> Ticket:
    category = TICKET_CATEGORY.get(key)
    if category:
        theirs = (db.query(Ticket).filter(Ticket.org_id == alert.org_id, Ticket.device_id == device.id, Ticket.category == category,
                                          Ticket.status == "open", Ticket.requester_email != "", Ticket.assignee == "")
                  .order_by(Ticket.id.desc()).first())
        if theirs is not None:
            theirs.status, theirs.assignee = "in_progress", AUTHOR
            note(db, theirs.id, alert.org_id, f"Monitoring confirms the problem: alert #{alert.id} ({alert.kind}) on {device.hostname}: "
                 f"{alert.message[:400]}\nNemotron chose: {PLAYBOOKS[key][0]}.\nWhy: {reason}")
            return theirs
    t = Ticket(org_id=alert.org_id, title=f"Auto-fix: {alert.message[:150]}",
               body=(f"Alert #{alert.id} ({alert.kind}, {alert.severity}) on {device.hostname}.\n\n"
                     f"Nemotron chose: {PLAYBOOKS[key][0]}.\nWhy: {reason}"),
               status="in_progress", priority="high" if alert.severity == "critical" else "normal",
               severity="P2" if alert.severity == "critical" else "P3", assignee=AUTHOR, device_id=device.id)
    db.add(t)
    db.flush()
    return t


def note(db: Session, ticket_id: int | None, org_id: int, body: str) -> None:
    if ticket_id:
        db.add(TicketComment(ticket_id=ticket_id, org_id=org_id, author=AUTHOR, body=body[:8000], public=False))


def _close(db: Session, fix: AutoFix, status: str, text: str, close_ticket: bool) -> None:
    fix.status = status
    fix.finished_at = _now()
    note(db, fix.ticket_id, fix.org_id, text)
    t = db.get(Ticket, fix.ticket_id) if fix.ticket_id else None
    if t is not None:
        t.status = "closed" if close_ticket else "open"
        if not close_ticket:
            t.assignee = ""  # back to the queue for a person
    emit(db, f"autofix.{status}", {"autofix_id": fix.id, "playbook": fix.playbook, "alert_id": fix.alert_id, "ticket_id": fix.ticket_id,
                                    "detail": json.loads(fix.detail or "{}")}, WHO, {"org_id": fix.org_id, "device_id": fix.device_id},
         {"reason": text[:300]})


def _recently_fixed_here(db: Session, alert: Alert, options: list[str]) -> bool:
    """A fix of the same kind ran on this endpoint in the last 24 h and the problem is back (possibly as a different
    alert type, e.g. disk threshold vs storage full): a person should look."""
    since = _now() - LOOKBACK
    return db.query(AutoFix.id).filter(AutoFix.org_id == alert.org_id, AutoFix.device_id == alert.device_id,
                                       AutoFix.playbook.in_(options), AutoFix.created_at >= since, AutoFix.alert_id != alert.id).first() is not None


def start(db: Session, alert: Alert, s: AutoFixSetting) -> AutoFix | None:
    device = db.get(Device, alert.device_id) if alert.device_id else None
    options = candidates(alert, device, json.loads(s.playbooks or "[]"))
    level = ai_autonomy.for_device(db, device)
    if level == "off":
        return None
    if level == "ask":
        options = [k for k in options if k != "backup_retry"]  # a retry is not a command a person can read and approve
    if not options:
        return None
    now = _now()
    if _recently_fixed_here(db, alert, options):
        if db.query(AutoFix.id).filter(AutoFix.device_id == device.id, AutoFix.status == "skipped", AutoFix.playbook.in_(options),
                                       AutoFix.created_at >= now - LOOKBACK).first():
            return None  # already recorded today that a person should look; do not repeat it for every new alert
        fix = AutoFix(org_id=alert.org_id, alert_id=alert.id, device_id=device.id, playbook=options[0], mode="auto", status="skipped",
                      reason="The same problem came back within 24 hours of an automatic fix; left for a person.", finished_at=now)
        db.add(fix)
        db.commit()
        return fix
    if db.query(AutoFix.id).filter(AutoFix.device_id == device.id, AutoFix.mode == "auto",
                                   AutoFix.created_at >= now - DEVICE_GAP).first():
        return None  # one per endpoint per hour; tried again on a later sweep
    if db.query(AutoFix).filter(AutoFix.org_id == alert.org_id, AutoFix.created_at >= now - dt.timedelta(days=1)).count() >= DAILY_CAP:
        return None
    key, reason = choose(alert, device, options)
    if key is None:
        if reason == "Nemotron is not reachable" or reason.startswith("Nemotron did not answer"):
            return None  # never guess; try again later
        fix = AutoFix(org_id=alert.org_id, alert_id=alert.id, device_id=device.id, playbook="none", mode="auto", status="skipped",
                      reason=reason, finished_at=now)
        db.add(fix)
        db.commit()
        return fix
    mode = "approval" if level == "ask" else PLAYBOOKS[key][2]
    ticket = _ticket(db, alert, device, key, reason)
    fix = AutoFix(org_id=alert.org_id, alert_id=alert.id, device_id=device.id, playbook=key, mode=mode, reason=reason, ticket_id=ticket.id)
    db.add(fix)
    db.flush()
    detail: dict = {}
    if key.startswith("disk_"):
        detail["free_before"] = _free_bytes(db, device)
    if mode == "approval":
        body = _command(key, device, alert)
        ap = Approval(org_id=alert.org_id, requester_id="nemotron-autofix", requester_kind="ai", kind="command",
                      description=f"{PLAYBOOKS[key][0]} on {device.hostname}: {reason}", target_type="device", target_id=device.id,
                      payload=json.dumps({"device_id": device.id, "body": body, "autofix_id": fix.id}))
        db.add(ap)
        db.flush()
        fix.approval_id = ap.id
        fix.status = "awaiting_approval"
        note(db, ticket.id, alert.org_id, f"This change needs a person's approval (approval #{ap.id}). Proposed command:\n{body}")
    elif key == "backup_retry":
        a = db.query(BackupAssignment).filter(BackupAssignment.device_id == device.id, BackupAssignment.org_id == alert.org_id).first()
        if a is None:
            fix.status = "skipped"
            fix.finished_at = now
            fix.reason = "no backup policy covers this endpoint"
        else:
            a.next_due_at = None
            detail["assignment_id"] = a.id
            note(db, ticket.id, alert.org_id, "Backup started again; ProofOS will check the result.")
    else:
        try:
            run = queue_command(db, alert.org_id, device.id, _command(key, device, alert), WHO)
        except Exception as exc:  # noqa: BLE001 - remote execution off, kill switch, ...
            fix.detail = json.dumps(detail)
            db.flush()
            _close(db, fix, "failed", f"Could not start the fix: {getattr(exc, 'detail', exc)}", close_ticket=False)
            db.commit()
            return fix
        fix.run_id = run.id
        note(db, ticket.id, alert.org_id, f"Running on {device.hostname}: {PLAYBOOKS[key][0]} (run #{run.id}).")
    fix.detail = json.dumps(detail)
    db.commit()
    emit(db, "autofix.started", {"autofix_id": fix.id, "playbook": key, "mode": mode, "alert_id": alert.id, "ticket_id": ticket.id},
         WHO, {"org_id": alert.org_id, "device_id": device.id}, {"reason": reason[:300]})
    return fix


def _size(n) -> str:
    return "unknown" if n is None else f"{n / 1024 ** 2:,.0f} MB" if abs(n) < 1024 ** 3 else f"{n / 1024 ** 3:,.2f} GB"


def follow(db: Session, fix: AutoFix) -> None:
    """Check a running fix and finish it."""
    detail = json.loads(fix.detail or "{}")
    alert = db.get(Alert, fix.alert_id)
    if fix.status == "verifying":
        _verify(db, fix, detail, alert)
        return
    if fix.mode == "approval":
        ap = db.get(Approval, fix.approval_id) if fix.approval_id else None
        if ap is None or ap.status == "pending":
            return
        if ap.status == "denied":
            _close(db, fix, "declined", f"Not applied: {ap.decided_by or 'a person'} declined the change.", close_ticket=True)
        elif fix.playbook != "firewall_block" and fix.run_id:  # approved because the client is on "ask": still measure the result
            fix.mode, fix.status = "auto", "running"
            detail["approved_at"] = _aware(ap.decided_at).isoformat() if ap.decided_at else _now().isoformat()
            fix.detail = json.dumps(detail)
        else:
            _close(db, fix, "fixed", f"Approved by {ap.decided_by or 'a person'}; the change was sent to the endpoint and recorded.", close_ticket=True)
        db.commit()
        return
    if fix.playbook == "backup_retry":
        run = (db.query(BackupRun).filter(BackupRun.assignment_id == detail.get("assignment_id"), BackupRun.kind == "backup",
                                          BackupRun.created_at >= fix.created_at).order_by(BackupRun.id.desc()).first())
        if run is None or run.status in ("queued", "running"):
            if _now() - _aware(fix.created_at) > dt.timedelta(hours=6):
                _close(db, fix, "failed", "The retried backup did not run within 6 hours.", close_ticket=False)
                db.commit()
            return
        ok = run.status == "success"
        _close(db, fix, "fixed" if ok else "failed",
               "Backup retried and succeeded; the failure alert is cleared." if ok else f"The retried backup failed too: {run.error[:500]}",
               close_ticket=ok)
        db.commit()
        return
    run = db.get(ScriptRun, fix.run_id) if fix.run_id else None
    if run is None:
        return
    if run.status not in ("completed", "failed", "cancelled", "expired"):
        began = dt.datetime.fromisoformat(detail["approved_at"]) if detail.get("approved_at") else _aware(fix.created_at)
        if _now() - began > RUN_TIMEOUT:
            _close(db, fix, "failed", "The endpoint did not run the fix within 30 minutes.", close_ticket=False)
            db.commit()
        return
    if fix.playbook == "service_restart":
        state = next((x.split("|", 1)[1].strip().lower() for x in (run.output or "").splitlines() if x.startswith("SERVICE|")), "")
        ok = run.exit_code == 0 and state in ("running", "active")
        detail.update({"exit_code": run.exit_code, "service_state": state})
        if ok:
            detail["check_after"] = (_now() + SERVICE_SETTLE).isoformat()
            fix.status = "verifying"
            note(db, fix.ticket_id, fix.org_id, "The service was started. It will be checked again in 3 minutes before this ticket is closed.")
        fix.detail = json.dumps(detail)
        if not ok:
            _close(db, fix, "failed", f"The service did not start (state: {state or 'unknown'}). Output:\n{(run.output or '')[-1500:]}", close_ticket=False)
        db.commit()
        return
    freed = next((int(x.split("|")[1]) for x in (run.output or "").splitlines()
                  if x.startswith("FREED|") and x.split("|")[1].strip().lstrip("-").isdigit()), None)
    detail.update({"exit_code": run.exit_code, "freed_bytes": freed})
    fix.detail = json.dumps(detail)
    if run.exit_code != 0 or freed is None:
        _close(db, fix, "failed", f"The fix did not complete (exit code {run.exit_code}). Output:\n{(run.output or '')[-1500:]}", close_ticket=False)
    elif freed <= 0:
        _close(db, fix, "failed", "The cleanup ran but freed no space; a person should look at what is filling the disk "
                                  "(Storage → Investigate → Largest folders).", close_ticket=False)
    else:
        before = detail.get("free_before")
        after = None if before is None else before + freed
        detail["free_after"] = after
        detail["check_after"] = _now().isoformat()
        fix.detail = json.dumps(detail)
        fix.status = "verifying"
        note(db, fix.ticket_id, fix.org_id, f"Freed {_size(freed)} (free space {_size(before)} → {_size(after)}). Freed space is not the same as enough space, so the disk is measured before this ticket is closed.")
    db.commit()


def sweep(db: Session) -> dict:
    out = {"started": 0, "finished": 0}
    for fix in db.query(AutoFix).filter(AutoFix.status.in_(("running", "verifying", "awaiting_approval"))).all():
        try:
            follow(db, fix)
            if fix.status not in ("running", "verifying", "awaiting_approval"):
                out["finished"] += 1
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("auto-fix %s follow-up failed", fix.id)
    enabled = {s.org_id: s for s in db.query(AutoFixSetting).filter(AutoFixSetting.enabled.is_(True)).all()
               if not kill_switch.engaged(db, s.org_id)}
    if not enabled:
        return out
    since = _now() - LOOKBACK
    done = db.query(AutoFix.alert_id).filter(AutoFix.created_at >= since - LOOKBACK)
    alerts = (db.query(Alert).filter(Alert.org_id.in_(list(enabled)), Alert.acked.is_(False), Alert.device_id.isnot(None),
                                     Alert.kind.in_(sorted({k for v in PLAYBOOKS.values() for k in v[1]})), Alert.created_at >= since, ~Alert.id.in_(done)).order_by(Alert.id).limit(50).all())
    for alert in alerts:
        try:
            if start(db, alert, enabled[alert.org_id]) is not None:
                out["started"] += 1
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("auto-fix for alert %s failed", alert.id)
    return out


def undo(db: Session, fix: AutoFix, actor: dict) -> ScriptRun:
    """Remove the firewall rule an approved fix added. Only that change has an exact reverse."""
    detail = json.loads(fix.detail or "{}")
    if fix.playbook != "firewall_block" or fix.status != "fixed":
        raise ValueError("only an applied firewall block can be undone")
    if detail.get("undo_run_id"):
        raise ValueError("this fix has already been undone")
    alert, device = db.get(Alert, fix.alert_id), db.get(Device, fix.device_id)
    svc = _exposed_service(alert.message) if alert else None
    if not svc or device is None:
        raise ValueError("the original alert or endpoint no longer exists")
    port = EXPOSED[svc]
    if storage.is_windows(device.os):
        body = storage.PS + f"Remove-NetFirewallRule -DisplayName 'ProofOS: block {svc.upper()} (approved auto-fix)' -ErrorAction Stop; 'UNBLOCKED|{port}'"
    else:
        body = f"iptables -D INPUT -p tcp --dport {port} -j DROP && echo 'UNBLOCKED|{port}'"
    run = queue_command(db, fix.org_id, device.id, body, actor)
    detail["undo_run_id"] = run.id
    fix.detail = json.dumps(detail)
    note(db, fix.ticket_id, fix.org_id, f"Undo requested by {actor.get('actor_id', 'a person')}: removing the block on port {port} (run #{run.id}).")
    emit(db, "autofix.undo", {"autofix_id": fix.id, "run_id": run.id}, actor, {"org_id": fix.org_id, "device_id": device.id}, {"reason": "undo firewall block"})
    db.commit()
    return run


def overview(db: Session, org_id: int) -> dict:
    s = settings_for(db, org_id)
    db.commit()
    rows = db.query(AutoFix).filter(AutoFix.org_id == org_id).order_by(AutoFix.id.desc()).limit(100).all()
    names = {d.id: d.hostname for d in db.query(Device.id, Device.hostname).filter(Device.id.in_({r.device_id for r in rows if r.device_id}))}
    on = json.loads(s.playbooks or "[]")
    return {
        "enabled": s.enabled, "updated_by": s.updated_by,
        "playbooks": [{"key": k, "label": v[0], "alerts": sorted(v[1]), "mode": v[2], "description": v[3], "enabled": k in on}
                      for k, v in PLAYBOOKS.items()],
        "limits": {"per_endpoint": "1 per hour", "per_day": DAILY_CAP},
        "fixes": [{"id": r.id, "hostname": names.get(r.device_id, ""), "playbook": r.playbook,
                   "label": PLAYBOOKS.get(r.playbook, ("No fix",))[0], "mode": r.mode, "status": r.status, "reason": r.reason,
                   "detail": json.loads(r.detail or "{}"), "ticket_id": r.ticket_id, "approval_id": r.approval_id,
                   "created_at": _aware(r.created_at), "finished_at": _aware(r.finished_at)} for r in rows],
    }


def report(db: Session, org_id: int, days: int = 30) -> dict:
    """Per-playbook results over a period, suitable for a monthly service report."""
    since = _now() - dt.timedelta(days=days)
    rows = db.query(AutoFix).filter(AutoFix.org_id == org_id, AutoFix.created_at >= since).all()
    by: dict[str, dict] = {}
    for r in rows:
        b = by.setdefault(r.playbook or "none", {"playbook": r.playbook, "label": PLAYBOOKS.get(r.playbook, ("No fix",))[0],
                                                  "total": 0, "fixed": 0, "failed": 0, "declined": 0, "skipped": 0, "waiting": 0, "_secs": []})
        b["total"] += 1
        key = r.status if r.status in ("fixed", "failed", "declined", "skipped") else "waiting"
        b[key] += 1
        if r.status == "fixed" and r.finished_at and r.created_at:
            b["_secs"].append((_aware(r.finished_at) - _aware(r.created_at)).total_seconds())
    out = []
    for b in sorted(by.values(), key=lambda x: -x["total"]):
        secs = b.pop("_secs")
        done = b["fixed"] + b["failed"]
        b["success_rate"] = round(100 * b["fixed"] / done) if done else None
        b["avg_seconds_to_fix"] = round(sum(secs) / len(secs)) if secs else None
        out.append(b)
    total = sum(b["total"] for b in out)
    fixed = sum(b["fixed"] for b in out)
    failed = sum(b["failed"] for b in out)
    return {"days": days, "total": total, "fixed": fixed, "failed": failed,
            "success_rate": round(100 * fixed / (fixed + failed)) if fixed + failed else None,
            "tickets_opened": sum(1 for r in rows if r.ticket_id), "playbooks": out,
            "note": "Success rate counts only fixes that finished (fixed or failed). Declined, skipped and waiting items are listed separately."}
