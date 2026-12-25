"""Round-the-clock security monitoring: Nemotron reviews each protected workspace on a schedule.

Alerts come from facts, not from the model's wording. Each review turns the workspace's facts into
stable "signals" (an actively exploited vulnerability on an endpoint, a failed posture check, an
exposed remote-access port, a critical Active Directory finding, a missing critical patch). A signal
that was not in the previous review raises one alert, which goes out through the workspace's alert
channels (Slack, Teams, PagerDuty, email). Nemotron's ranked review is stored alongside, so the
alert links to an explanation and a fix. Nothing on an endpoint is changed.

A review runs when the facts changed since the last one, and at least once a day regardless.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Alert, Device, HeldAlert, Org, SecurityReview
from app.services import monitoring, plans, security_ai

log = logging.getLogger("proofos.security_monitor")
ALERT_KIND = "security"
DAILY = dt.timedelta(hours=24)


def signals(facts: dict) -> list[dict]:
    """Stable, comparable risk facts. The key is what makes a signal 'the same' between reviews."""
    out = []
    for v in facts.get("open_vulnerabilities", []):
        if v.get("actively_exploited"):
            for e in v["endpoints"]:
                out.append({"key": f"kev:{v['id']}:{v['package']}:{e}", "severity": "critical", "endpoint": e,
                            "title": f"{e}: {v['id']} in {v['package']} is being exploited in the wild"})
        elif v.get("severity") == "critical":
            for e in v["endpoints"]:
                out.append({"key": f"vuln:{v['id']}:{v['package']}:{e}", "severity": "high", "endpoint": e,
                            "title": f"{e}: critical vulnerability {v['id']} in {v['package']}"})
    for p in facts.get("posture_failures", []):
        for check in p["failing"]:
            out.append({"key": f"posture:{p['endpoint']}:{check}", "severity": "high", "endpoint": p["endpoint"],
                        "title": f"{p['endpoint']}: security check failing: {check}"})
    for e in facts.get("exposed_services", []):
        for s in e["services"]:
            if s in {"rdp", "smb", "vnc"}:
                out.append({"key": f"exposed:{e['ip']}:{s}", "severity": "high", "endpoint": e.get("hostname") or e["ip"],
                            "title": f"{(e.get('hostname') or e['ip'])}: {s.upper()} is reachable on the network"})
    for f in ((facts.get("active_directory") or {}).get("findings") or []):
        if f["severity"] == "critical":
            out.append({"key": f"ad:{f['title']}", "severity": "critical", "endpoint": "", "title": f"Active Directory: {f['title']}"})
    for p in facts.get("missing_important_patches", []):
        if p.get("severity") == "critical":
            for e in p["endpoints"]:
                out.append({"key": f"patch:{p['patch']}:{e}", "severity": "high", "endpoint": e,
                            "title": f"{e}: critical update not installed: {p['patch']}"})
    return out


def protected_orgs(db: Session) -> list[int]:
    """Workspaces whose plan includes security monitoring and that have at least one endpoint."""
    ids = []
    for org in db.query(Org).all():
        if plans.includes(plans.org_plan(db, org.id), "security") and db.query(Device.id).filter(Device.org_id == org.id).first():
            ids.append(org.id)
    return ids


def _aware(value: dt.datetime) -> dt.datetime:
    return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def review(db: Session, org_id: int, trigger: str = "scheduled", force: bool = False) -> SecurityReview | None:
    """Review one workspace. Returns None when nothing changed and the last review is under a day old."""
    facts = security_ai.gather(db, org_id)
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True, default=str).encode()).hexdigest()
    last = db.query(SecurityReview).filter(SecurityReview.org_id == org_id).order_by(SecurityReview.id.desc()).first()
    now = dt.datetime.now(dt.timezone.utc)
    if not force and last and last.facts_sha256 == digest and now - _aware(last.created_at) < DAILY:
        return None
    current = signals(facts)
    seen = {s["key"] for s in json.loads(last.signals)} if last else set()
    new = [s for s in current if s["key"] not in seen]
    result = security_ai.assess(db, org_id, facts=facts)
    row = SecurityReview(org_id=org_id, trigger=trigger, engine=result["engine"] or "", model=result["model"] or "",
                         risk_level=result["risk_level"], summary=result["summary"], findings=json.dumps(result["findings"]),
                         signals=json.dumps(current), new_signals=json.dumps(new), facts_sha256=digest, created_at=now)
    db.add(row)
    hosts = {d.hostname: d.id for d in db.query(Device).filter(Device.org_id == org_id).all()}
    # a finding held by a maintenance window and fixed during it is forgotten
    still_true = {hashlib.sha256(f"{org_id}:{s['key']}".encode()).hexdigest() for s in current}
    for held in db.query(HeldAlert).filter(HeldAlert.org_id == org_id, HeldAlert.kind == ALERT_KIND).all():
        if held.fingerprint not in still_true:
            db.delete(held)
    for s in new:
        fingerprint = hashlib.sha256(f"{org_id}:{s['key']}".encode()).hexdigest()
        if db.query(Alert).filter(Alert.org_id == org_id, Alert.fingerprint == fingerprint, Alert.acked.is_(False)).first():
            continue
        device_id, severity = hosts.get(s["endpoint"]), "critical" if s["severity"] == "critical" else "warning"
        message = f"{s['title']}. Security review: {result['summary'][:300]}"
        if not monitoring.held_back(db, org_id, device_id, ALERT_KIND, severity, message, fingerprint):
            db.add(Alert(org_id=org_id, device_id=device_id, kind=ALERT_KIND, fingerprint=fingerprint, severity=severity,
                         message=message, last_seen_at=now))
    db.commit()
    emit(db, "security.monitor.reviewed", {"review_id": row.id, "trigger": trigger, "engine": row.engine, "model": row.model,
         "risk_level": row.risk_level, "signals": len(current), "new_signals": [s["key"] for s in new][:50], "facts_sha256": digest},
         {"actor_id": "security-monitor", "actor_type": "system"}, {"org_id": org_id}, {"reason": "24/7 security monitoring"})
    return row


def sweep(db: Session) -> int:
    done = 0
    for org_id in protected_orgs(db):
        try:
            if review(db, org_id) is not None:
                done += 1
        except Exception as exc:  # noqa: BLE001 - one workspace must not stop the others
            db.rollback()
            log.warning("security review failed org=%s: %s", org_id, type(exc).__name__)
    return done


def out(row: SecurityReview, full: bool = False) -> dict:
    data = {"id": row.id, "trigger": row.trigger, "engine": row.engine, "model": row.model, "risk_level": row.risk_level,
            "summary": row.summary, "new_signals": json.loads(row.new_signals), "signal_count": len(json.loads(row.signals)),
            "created_at": _aware(row.created_at)}
    if full:
        data["findings"] = json.loads(row.findings)
        data["signals"] = json.loads(row.signals)
    return data
