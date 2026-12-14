"""Endpoint attack detection: fixed rules over agent telemetry, correlated into incidents.

No AI is involved here, so detection keeps working when Nemotron is unreachable. Each rule gives an event a severity
and a confidence; events on one endpoint inside a short window form one incident whose confidence grows as independent
rules agree. Telemetry is untrusted text (an attacker controls process and file names), so it is stored as data and
never executed or interpreted as instructions.
"""
from __future__ import annotations

import datetime as dt
import json
import logging

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Device, SecurityEvent, SecurityIncident
from app.services.monitoring import raise_alert

log = logging.getLogger("proofos.secdetect")
KINDS = {"process_start", "new_listener", "new_destination", "admin_added", "admin_removed", "file_changed", "failed_logins",
         "agent_unclean_restart", "agent_files_changed"}
OFFICE = {"winword.exe", "excel.exe", "powerpnt.exe", "outlook.exe", "onenote.exe", "acrord32.exe", "acrobat.exe"}
SHELLS = {"powershell.exe", "pwsh.exe", "cmd.exe", "wscript.exe", "cscript.exe", "mshta.exe", "rundll32.exe", "regsvr32.exe", "bash", "sh", "zsh", "python", "python3"}
LOLBINS = {"certutil.exe", "bitsadmin.exe", "mshta.exe", "regsvr32.exe", "rundll32.exe", "wmic.exe", "msiexec.exe", "installutil.exe", "curl", "wget", "nc", "ncat"}
CRITICAL_PATHS = ("hosts", "authorized_keys", "sudoers", "ld.so.preload", "startup", "sshd_config", "launchdaemons", "launchagents", "passwd", "shadow")
WINDOW = dt.timedelta(minutes=30)
INCIDENT_MIN_CONFIDENCE = 0.5
RATE_PER_HOUR = 1500          # stored events per endpoint per hour: a flooded or hostile agent cannot fill the database
RETENTION_DAYS = 30
SEV_ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3}


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def aware(t):
    return t.replace(tzinfo=dt.timezone.utc) if t is not None and t.tzinfo is None else t


def _base(name: str) -> str:
    return str(name or "").replace("\\", "/").rsplit("/", 1)[-1].lower()


def judge(e: dict) -> list[tuple[str, str, float]]:
    """(rule, severity, confidence) for one event. Several rules may apply."""
    k, d = e["kind"], e.get("data") or {}
    out: list[tuple[str, str, float]] = []
    if k == "process_start":
        name, parent = _base(d.get("name", "")), _base(d.get("parent", ""))
        risky = bool(d.get("risky_location"))
        if parent in OFFICE and name in SHELLS:
            out.append(("office_spawned_shell", "high", 0.8))
        if risky and name in LOLBINS | SHELLS:
            out.append(("script_host_from_risky_location", "high", 0.65))
        elif risky and d.get("first_time_seen"):
            out.append(("new_program_from_risky_location", "medium", 0.35))
        elif name in LOLBINS and d.get("first_time_seen"):
            out.append(("rarely_used_admin_tool", "low", 0.2))
    elif k == "new_destination":
        if d.get("risky_location"):
            out.append(("risky_program_new_internet_connection", "high", 0.7))
        elif _base(d.get("proc", "")) in SHELLS | LOLBINS:
            out.append(("shell_tool_new_internet_connection", "medium", 0.5))
    elif k == "new_listener":
        if d.get("exposed") and (bool(RISKY(d.get("exe", ""))) or _base(d.get("proc", "")) in SHELLS | LOLBINS):
            out.append(("backdoor_style_listener", "high", 0.7))
        elif d.get("exposed"):
            out.append(("new_exposed_listener", "low", 0.2))
    elif k == "admin_added":
        out.append(("new_local_admin", "high", 0.6))
    elif k == "admin_removed":
        out.append(("admin_removed", "low", 0.15))
    elif k == "file_changed":
        crit = any(c in (d.get("path") or "").lower() for c in CRITICAL_PATHS)
        out.append(("critical_file_changed", "high", 0.55) if crit else ("watched_file_changed", "medium", 0.3))
    elif k == "failed_logins":
        try:
            n = int(d.get("count") or 0)
        except (TypeError, ValueError):
            n = 0
        if n >= 20:
            out.append(("brute_force_logins", "high", 0.65 if len(d.get("sources") or {}) <= 3 else 0.55))
        else:
            out.append(("repeated_failed_logins", "medium", 0.3))
    elif k == "agent_unclean_restart":
        out.append(("agent_stopped_uncleanly", "medium", 0.3))
    elif k == "agent_files_changed":
        out.append(("agent_tampered", "high", 0.6))
    return out


def RISKY(path: str) -> bool:  # noqa: N802 - same patterns as the agent's risky-location test
    import re

    return bool(re.search(r"(\\temp\\|\\tmp\\|/tmp/|/var/tmp/|/dev/shm/|\\downloads\\|/downloads/|\\appdata\\local\\temp|\\users\\public\\)", path or "", re.I))


def combine(confidences: list[float]) -> float:
    """Independent signals reinforce each other (noisy-or), capped below certainty."""
    p = 1.0
    for c in confidences:
        p *= 1.0 - max(0.0, min(c, 0.95))
    return round(min(0.97, 1.0 - p), 2)


def _title(rules: list[str], hostname: str) -> str:
    nice = {"office_spawned_shell": "an Office program started a command shell", "script_host_from_risky_location": "a script host ran from a temp or downloads folder",
            "risky_program_new_internet_connection": "a program from a risky folder reached out to the internet", "backdoor_style_listener": "an unexpected program opened a listening port",
            "new_local_admin": "a new local administrator appeared", "critical_file_changed": "a critical system file changed", "brute_force_logins": "many failed sign-ins (possible password guessing)",
            "agent_tampered": "the ProofOS agent's files were changed"}
    for r in rules:
        if r in nice:
            return f"{hostname}: {nice[r]}"[:200]
    return f"{hostname}: suspicious activity ({len(rules)} signal{'s' if len(rules) != 1 else ''})"[:200]


def ingest(db: Session, device: Device, events: list[dict]) -> dict:
    """Store events (bounded), judge them, and create or extend incidents. Returns counts."""
    now = _now()
    recent = db.query(SecurityEvent.id).filter(SecurityEvent.device_id == device.id, SecurityEvent.created_at >= now - dt.timedelta(hours=1)).count()
    room = max(0, RATE_PER_HOUR - recent)
    stored, flagged, new_incidents = 0, 0, []
    for raw in events[:room]:
        kind = raw.get("kind")
        if not isinstance(kind, str) or kind not in KINDS or not isinstance(raw.get("data", {}), dict):
            continue
        data = {k: v for k, v in list((raw.get("data") or {}).items())[:30]}
        e = {"kind": kind, "summary": str(raw.get("summary", ""))[:300], "data": data}
        verdicts = judge(e)
        sev = max((v[1] for v in verdicts), key=lambda s: SEV_ORDER[s], default="info")
        row = SecurityEvent(org_id=device.org_id, device_id=device.id, kind=kind, summary=e["summary"], data=json.dumps(data, default=str)[:6000],
                            severity=sev, rule=",".join(v[0] for v in verdicts)[:60])
        db.add(row)
        db.flush()
        stored += 1
        if not verdicts:
            continue
        flagged += 1
        inc = (db.query(SecurityIncident).filter(SecurityIncident.device_id == device.id, SecurityIncident.status == "open",
                                                  SecurityIncident.last_event_at >= now - WINDOW).order_by(SecurityIncident.id.desc()).first())
        known = json.loads(inc.rules) if inc else []
        rules_conf = {r["rule"]: r["confidence"] for r in known}
        for rule, _sev, conf in verdicts:
            rules_conf[rule] = max(conf, rules_conf.get(rule, 0))
        conf_all = combine(list(rules_conf.values()))
        worst = max([sev] + ([inc.severity] if inc else []), key=lambda s: SEV_ORDER[s])
        if inc is None and conf_all < INCIDENT_MIN_CONFIDENCE and worst != "high":
            continue  # a weak, lone signal is kept as an event but does not wake anyone
        if inc is None:
            inc = SecurityIncident(org_id=device.org_id, device_id=device.id, title=_title(list(rules_conf), device.hostname), severity=worst,
                                   confidence=conf_all, rules="[]")
            db.add(inc)
            db.flush()
            new_incidents.append(inc)
        if len(rules_conf) != len(known):
            inc.ai_verdict, inc.ai_actions = "", "[]"  # new evidence: ask for a fresh second opinion
        inc.rules = json.dumps([{"rule": r, "confidence": c} for r, c in rules_conf.items()])
        inc.confidence, inc.severity, inc.last_event_at = conf_all, worst, now
        if inc not in new_incidents:
            inc.title = _title(list(rules_conf), device.hostname)
        row.incident_id = inc.id
    db.commit()
    for inc in new_incidents:
        raise_alert(db, inc.org_id, inc.device_id, "security.incident", "critical" if inc.severity == "high" else "warning",
                    f"{inc.title} (confidence {int(inc.confidence * 100)}%). Open Security to review.", f"secinc:{inc.id}")
        emit(db, "security.incident.opened", {"incident_id": inc.id, "device_id": inc.device_id, "severity": inc.severity, "confidence": inc.confidence,
                                               "rules": [r["rule"] for r in json.loads(inc.rules)]},
             {"actor_id": "proofos-detect", "actor_type": "system"}, {"org_id": inc.org_id, "device_id": inc.device_id}, {"reason": "attack detection rules"})
    db.commit()
    return {"stored": stored, "flagged": flagged, "dropped": max(0, len(events) - room), "new_incidents": [i.id for i in new_incidents]}


def prune(db: Session) -> int:
    n = db.query(SecurityEvent).filter(SecurityEvent.created_at < _now() - dt.timedelta(days=RETENTION_DAYS)).delete(synchronize_session=False)
    db.commit()
    return n


PLAIN = {
    "office_spawned_shell": "A document opened a command window. This is a common way malware starts.",
    "script_host_from_risky_location": "A scripting tool ran from a folder where downloads and temporary files land.",
    "new_program_from_risky_location": "A program not seen before ran from a downloads or temporary folder.",
    "rarely_used_admin_tool": "An admin tool ran that this computer does not normally use.",
    "risky_program_new_internet_connection": "A program from a risky folder connected to a new place on the internet.",
    "shell_tool_new_internet_connection": "A command tool connected to a new place on the internet.",
    "backdoor_style_listener": "Something started waiting for incoming connections in a way backdoors do.",
    "new_exposed_listener": "A program started accepting connections from the network.",
    "new_local_admin": "Someone was added as an administrator on this computer.",
    "admin_removed": "An administrator was removed from this computer.",
    "critical_file_changed": "A file that controls how this computer works was changed.",
    "watched_file_changed": "A watched file was changed.",
    "brute_force_logins": "Many failed sign-ins in a short time. Someone may be guessing passwords.",
    "repeated_failed_logins": "Several failed sign-ins.",
    "agent_stopped_uncleanly": "The ProofOS agent stopped unexpectedly.",
    "agent_tampered": "The ProofOS agent's own files were changed.",
}


def plain(rules: str) -> str:
    """One everyday sentence per rule that matched."""
    return " ".join(PLAIN[r] for r in (rules or "").split(",") if r in PLAIN)
