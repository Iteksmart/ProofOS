"""What the patch records say: results per update, why installs fail, and whether agents are checking in.

Every number here is counted from this workspace's own rows. Nothing is estimated.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import Device, Patch, Rollout, Script, ScriptRun

# First match wins, so the more specific causes come first. (code, what happened, what to do, pattern)
_REASONS = [
    ("disk_full", "Not enough disk space", "Free up space on the computer, then try again.",
     r"no space left|not enough (disk )?space|disk (is )?full|0x80070070"),
    ("busy", "Another install was already running", "Wait for the other install to finish, then try again.",
     r"could not get lock|dpkg frontend lock|another (installation|install) is (already )?in progress|\b1618\b|0x80070652|waiting for process with pid"),
    ("damaged", "Update files or the update system are damaged", "Run the system's update repair (DISM and SFC on Windows, dpkg --configure -a on Debian or Ubuntu).",
     r"dpkg was interrupted|hash (sum )?mismatch|checksum (error|mismatch|failed)|0x800f081f|0x80073712"),
    ("network", "Could not download the update", "Check the computer's internet connection, DNS and any proxy or firewall.",
     r"could not resolve|temporary failure (in name resolution|resolving)|connection (timed out|refused|reset)|failed to fetch|network is unreachable|0x80072ee|0x80072efe"),
    ("permission", "The agent was not allowed to install it", "Check the ProofOS agent runs as administrator or root on this computer.",
     r"permission denied|access is denied|0x80070005|must be root|are you root|a password is required"),
    ("not_found", "The update is no longer offered", "Scan the computer again; the update may have been replaced by a newer one.",
     r"unable to locate package|no package .{0,80}available|no (applicable|matching) (update|package)|no package found|0x80240017"),
    ("restart", "A restart is needed first", "Restart the computer, then try again.",
     r"(reboot|restart) (is )?(required|pending)|pending (reboot|restart)|\b3010\b"),
]
_COMPILED = [(code, label, fix, re.compile(pattern, re.IGNORECASE)) for code, label, fix, pattern in _REASONS]
NO_ANSWER = ("no_answer", "The computer did not pick up the job in time", "Check it is switched on and its agent is checking in.")
OTHER = ("other", "Failed for another reason", "Open the run in Scripts, then Run history, to read what the computer reported.")


def classify(status: str, output: str) -> tuple[str, str, str]:
    if status == "expired":
        return NO_ANSWER
    text = (output or "")[-20000:]
    for code, label, fix, pattern in _COMPILED:
        if pattern.search(text):
            return code, label, fix
    return OTHER


def _failed(run: ScriptRun) -> bool:
    return run.status == "expired" or (run.status == "completed" and run.exit_code != 0)


def failures(db: Session, org_id: int, now: dt.datetime, days: int = 90) -> dict:
    rows = (db.query(ScriptRun, Device.hostname).join(Script, Script.id == ScriptRun.script_id).join(Device, Device.id == ScriptRun.device_id)
            .filter(ScriptRun.org_id == org_id, Device.org_id == org_id, Script.name.like("patch-deploy:%"),
                    ScriptRun.status.in_(["completed", "expired"]), ScriptRun.created_at >= now - dt.timedelta(days=days))
            .order_by(ScriptRun.id.desc()).limit(5000).all())
    reasons: dict[str, dict] = {}
    for run, hostname in rows:
        if not _failed(run):
            continue
        code, label, fix = classify(run.status, run.output)
        entry = reasons.setdefault(code, {"code": code, "reason": label, "what_to_do": fix, "count": 0, "endpoints": []})
        entry["count"] += 1
        if hostname not in entry["endpoints"] and len(entry["endpoints"]) < 10:
            entry["endpoints"].append(hostname)
    ordered = sorted(reasons.values(), key=lambda r: (-r["count"], r["code"]))
    return {"days": days, "runs": len(rows), "failed": sum(r["count"] for r in ordered), "reasons": ordered}


def catalog(db: Session, org_id: int, limit: int = 100) -> list[dict]:
    rows = (db.query(Patch.name, Patch.status, func.count(Patch.id), func.count(func.distinct(Patch.device_id)))
            .filter(Patch.org_id == org_id).group_by(Patch.name, Patch.status).all())
    out: dict[str, dict] = {}
    for name, status, count, _devices in rows:
        entry = out.setdefault(name, {"name": name, "installed": 0, "failed": 0, "waiting": 0})
        bucket = {"installed": "installed", "failed": "failed", "pending": "waiting", "deploying": "waiting"}.get(status)
        if bucket:
            entry[bucket] += int(count)
    for entry in out.values():
        attempts = entry["installed"] + entry["failed"]
        entry["success_percent"] = round(entry["installed"] / attempts * 100, 1) if attempts else None
    kept = [e for e in out.values() if e["installed"] or e["failed"] or e["waiting"]]
    return sorted(kept, key=lambda e: (-e["failed"], -e["waiting"], -e["installed"], e["name"].lower()))[:limit]


def agents(db: Session, org_id: int, now: dt.datetime) -> dict:
    rows = db.query(Device.hostname, Device.agent_version, Device.last_seen).filter(Device.org_id == org_id, Device.agent_version != "").all()
    silent, versions = [], {}
    for hostname, version, seen in rows:
        versions[version] = versions.get(version, 0) + 1
        if seen is not None and seen.tzinfo is None:
            seen = seen.replace(tzinfo=dt.timezone.utc)
        if seen is None or seen < now - dt.timedelta(hours=24):
            silent.append({"hostname": hostname, "last_seen": seen.isoformat() if seen else None})
    silent.sort(key=lambda d: d["last_seen"] or "")
    return {"installed": len(rows), "checked_in_24h": len(rows) - len(silent), "silent": silent[:25],
            "versions": [{"version": v, "count": n} for v, n in sorted(versions.items(), key=lambda x: (-x[1], x[0]))]}


def ring_failures(db: Session, r: Rollout, index: int) -> list[dict]:
    ring = json.loads(r.rings)[index]
    runs = json.loads(r.runs or "{}")
    ids = {runs.get(str(d)): d for d in ring if runs.get(str(d))}
    if not ids:
        return []
    out = []
    for run, hostname in (db.query(ScriptRun, Device.hostname).join(Device, Device.id == ScriptRun.device_id)
                          .filter(ScriptRun.org_id == r.org_id, ScriptRun.id.in_(list(ids))).order_by(ScriptRun.id).all()):
        if _failed(run) or run.status == "cancelled":
            code, label, fix = classify(run.status, run.output) if run.status != "cancelled" else ("cancelled", "The job was cancelled", "Run it again if it is still wanted.")
            out.append({"device_id": run.device_id, "hostname": hostname, "run_id": run.id, "exit_code": run.exit_code,
                        "code": code, "reason": label, "what_to_do": fix})
    return out
