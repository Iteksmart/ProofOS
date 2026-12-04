"""Turn package-manager listings returned by the agent into patch records."""
from __future__ import annotations

import datetime as dt
import hashlib
import re

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Patch, Script, ScriptRun
from app.services.agent_jobs import PATCH_SCAN_TIMEOUT

SCAN_PREFIX = "patch-scan"
COMPLETE_MARKER = "PROOFOS_PATCH_SCAN_COMPLETE"
PARTIAL_MARKER = "PROOFOS_PATCH_SCAN_PARTIAL"
RESULT_GRACE = dt.timedelta(minutes=5)
REENROLLED_REASON = "The agent credential changed during the scan. No final result was received."
DEADLINE_REASON = "The scan's execution and result delivery window elapsed without a final result."


def _active_scans(db: Session, before: dt.datetime):
    return db.query(ScriptRun).join(Script, Script.id == ScriptRun.script_id).filter(
        Script.name == SCAN_PREFIX,
        ScriptRun.status.in_(("running", "cancelling")),
        ScriptRun.completed_at.is_(None),
        ScriptRun.started_at < before,
    )


def interrupt_scans(db: Session, org_id: int, device_id: int, *, before: dt.datetime,
                    reason: str, run_id: int | None = None) -> list[dict]:
    """Record lost scans without treating partial output as an agent result. Caller commits with proof."""
    query = _active_scans(db, before).filter(ScriptRun.org_id == org_id, ScriptRun.device_id == device_id)
    if run_id is not None:
        query = query.filter(ScriptRun.id == run_id)
    now = dt.datetime.now(dt.timezone.utc)
    interrupted = []
    for run in query.order_by(ScriptRun.id).with_for_update(of=ScriptRun):
        run.status = "interrupted"
        run.completed_at = now
        run.exit_code = None
        previous_output = run.output or ""
        separator = "\n\n" if previous_output else ""
        run.output = f"{previous_output}{separator}[ProofOS] {reason}"
        interrupted.append({"run_id": run.id, "output_sha256": hashlib.sha256(run.output.encode()).hexdigest()})
    return interrupted


def interrupt_overdue_scans(db: Session, now: dt.datetime | None = None) -> int:
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = now - dt.timedelta(seconds=PATCH_SCAN_TIMEOUT) - RESULT_GRACE
    endpoints = (_active_scans(db, cutoff).with_entities(ScriptRun.org_id, ScriptRun.device_id)
        .distinct().order_by(ScriptRun.org_id, ScriptRun.device_id).limit(100).all())
    total = 0
    for org_id, device_id in endpoints:
        affected = interrupt_scans(db, org_id, device_id, before=cutoff, reason=DEADLINE_REASON)
        if affected:
            emit(db, "patch.scan.interrupted", {"runs": affected, "reason": DEADLINE_REASON},
                 {"actor_id": "patch-scan-scheduler", "actor_type": "system"},
                 {"org_id": org_id, "device_id": device_id}, {"reason": "patch scan result deadline elapsed"})
            total += len(affected)
    return total


def authoritative(output: str) -> bool:
    # Rows from partial/legacy scans are useful candidates, but cannot attest
    # that every repository/provider was checked successfully.
    lines = output.splitlines()
    return COMPLETE_MARKER in lines and PARTIAL_MARKER not in lines and "WU-ERROR|" not in output
_APT = re.compile(r"^(?P<name>[a-z0-9][a-z0-9+.\-]*)/(?P<repo>\S+)\s+(?P<available>\S+)\s+\S+\s+\[upgradable from:\s*(?P<current>[^\]]+)\]")
_YUM = re.compile(r"^(?P<name>[A-Za-z0-9][\w+.\-]*)\.(?P<arch>x86_64|noarch|i686|aarch64|ppc64le|s390x)\s+(?P<available>\S+)\s+(?P<repo>\S+)\s*$")


def parse_apt(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        m = _APT.match(line.strip())
        if m:
            security = "security" in m.group("repo")
            out.append({"name": m.group("name"), "current_version": m.group("current").strip(), "available_version": m.group("available"),
                "category": "security" if security else "os", "severity": "important" if security else "moderate"})
    return out


def parse_yum(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        m = _YUM.match(line.strip())
        if m:
            security = "security" in m.group("repo").lower()
            out.append({"name": m.group("name"), "current_version": "", "available_version": m.group("available"),
                "category": "security" if security else "os", "severity": "important" if security else "moderate"})
    return out


def parse_winget(text: str) -> list[dict]:
    """winget prints a fixed-width table; column starts come from the header row."""
    lines = [re.sub(r"[\r\x08]|\x1b\[[0-9;]*[A-Za-z]", "", l) for l in text.splitlines()]
    header_index = next((i for i, l in enumerate(lines) if re.search(r"\bName\s+Id\s+Version\s+Available\b", l)), None)
    if header_index is None:
        return []
    header = lines[header_index]
    header = header[header.index("Name"):]
    offset = lines[header_index].index("Name")
    cols = {key: header.index(key) for key in ("Name", "Id", "Version", "Available")}
    source = header.find("Source")
    out = []
    for raw in lines[header_index + 1:]:
        line = raw[offset:] if len(raw) > offset else raw
        if not line.strip() or set(line.strip()) <= {"-"} or re.match(r"^\d+ upgrades? available", line.strip()):
            continue
        if len(line) < cols["Available"]:
            continue
        name = line[: cols["Id"]].strip()
        package_id = line[cols["Id"]: cols["Version"]].strip()
        current = line[cols["Version"]: cols["Available"]].strip()
        available = (line[cols["Available"]: source] if source > 0 else line[cols["Available"]:]).strip()
        if name and available and package_id:
            out.append({"name": f"{name} [{package_id}]", "current_version": current, "available_version": available.split()[0],
                "category": "third_party", "severity": "moderate"})
    return out


_SEVERITY = {"critical": "critical", "important": "important", "moderate": "moderate", "low": "low"}


def parse_windows_update(text: str) -> list[dict]:
    """Lines written by the scan script: WU|KB<id>|<MsrcSeverity>|<categories>|<title>."""
    out = []
    for line in text.splitlines():
        parts = line.strip().split("|", 4)
        if len(parts) != 5 or parts[0] != "WU":
            continue
        kb, severity, categories, title = parts[1], parts[2].strip().lower(), parts[3].lower(), parts[4].strip()
        security = "security" in categories or "critical updates" in categories
        out.append({"name": f"{title} ({kb})" if kb not in ("KB", "") and kb not in title else title,
            "current_version": "", "available_version": kb if kb != "KB" else "",
            "category": "security" if security else "os", "severity": _SEVERITY.get(severity, "important" if security else "moderate")})
    return out


_MAC_LABEL = re.compile(r"^\*\s*Label:\s*(?P<label>.+?)\s*$")
_MAC_TITLE = re.compile(r"Title:\s*(?P<title>[^,]+),\s*Version:\s*(?P<version>[^,]+)")


def parse_softwareupdate(text: str) -> list[dict]:
    """macOS `softwareupdate --list`: a "* Label:" line followed by "Title: ..., Version: ..., Action: restart"."""
    out, label = [], None
    for raw in text.splitlines():
        line = raw.strip()
        m = _MAC_LABEL.match(line)
        if m:
            label = m.group("label")
            continue
        t = _MAC_TITLE.search(line)
        if label and t:
            title = t.group("title").strip()
            security = any(word in title.lower() for word in ("security", "macos", "xprotect", "rapid"))
            out.append({"name": f"{title} [mac:{label}]", "current_version": "", "available_version": t.group("version").strip(),
                "category": "security" if security else "os",
                "severity": "important" if security or "recommended: yes" in line.lower() else "moderate"})
            label = None
    return out


def parse(output: str) -> list[dict]:
    rows = parse_windows_update(output)
    for parser in (parse_apt, parse_winget, parse_yum, parse_softwareupdate):
        found = parser(output)
        if found:
            return rows + found
    return rows


def apply(db: Session, org_id: int, device_id: int, rows: list[dict]) -> dict:
    """Create new patch records and refresh versions on open ones; never touches installed history."""
    created = updated = 0
    open_by_name = {p.name: p for p in db.query(Patch).filter(Patch.org_id == org_id, Patch.device_id == device_id,
        Patch.status.in_(["pending", "failed", "deploying"])).all()}
    for row in rows:
        existing = open_by_name.get(row["name"])
        if existing:
            if existing.available_version != row["available_version"] and existing.status != "deploying":
                existing.available_version = row["available_version"]
                existing.current_version = row["current_version"] or existing.current_version
                updated += 1
            continue
        patch = Patch(org_id=org_id, device_id=device_id, **row)
        db.add(patch)
        open_by_name[row["name"]] = patch
        created += 1
    return {"found": len(rows), "created": created, "updated": updated}
