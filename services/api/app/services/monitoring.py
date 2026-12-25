"""Scheduled monitors, alert deduplication and maintenance-window mutes."""
from __future__ import annotations

import datetime as dt
import hashlib
from fnmatch import fnmatchcase

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.pubsub import publish
from app.models.models import Alert, AlertMute, HeldAlert, MonitorCheck, MonitorDefinition
from app.services import probes


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _aware(t: dt.datetime | None) -> dt.datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def fingerprint(org_id: int, device_id: int | None, kind: str, key: str) -> str:
    return hashlib.sha256(f"{org_id}|{device_id}|{kind}|{key}".encode()).hexdigest()


# What a maintenance window can hold back, as people choose it. A window stores the key, one exact alert kind, or "" for all.
GROUPS: dict[str, tuple[str, tuple[str, ...]]] = {
    "group:offline": ("Computer offline or silent", ("device_offline", "device_stale")),
    "group:limits": ("CPU, memory and disk limits", ("threshold_*",)),
    "group:checks": ("Monitor checks", ("monitor.*", "ping", "tcp", "http", "snmp", "port")),
    "group:storage": ("Disk space and disk health", ("storage.*",)),
    "group:backup": ("Backups and restore tests", ("backup.*",)),
    "group:network": ("Network devices", ("network.*",)),
    "group:power": ("Power control", ("power.*",)),
    "group:changes": ("Configuration drift and change checks", ("continuum.*", "change.*")),
    "group:ansible": ("Ansible playbooks", ("ansible",)),
    "group:services": ("Service objectives", ("slo_breach",)),
    "group:external": ("Grafana and Alertmanager", ("grafana", "alertmanager")),
    "group:automations": ("Automation alerts", ("ticket.*", "device.*")),
    "group:reviews": ("Security review findings", ("security",)),
    "group:attacks": ("Security incidents and automatic containment", ("security.*",)),
    "group:home": ("New home devices and apps", ("home.new_*",)),
}
# A window over "all alerts" does not cover an attack: planned work is a good time to hide one. It has to be chosen by name.
BY_NAME_ONLY = ("security.incident", "security.auto_response")
NEVER_HELD = ("home.help",)  # a person asking for help
# These describe the planned work itself and stay on record elsewhere, so the window counts them and nothing is raised later.
EXPECTED = ("network.restarted", "network.config", "continuum.drift", "home.new_app")


def covers(m: AlertMute, device_id: int | None, kind: str) -> bool:
    """Is this alert one the window is about? (Not whether the window is open.)"""
    if kind in NEVER_HELD or m.device_id not in (None, device_id):
        return False
    if not m.kind:
        return kind not in BY_NAME_ONLY
    if m.kind in GROUPS:
        return any(fnmatchcase(kind, pattern) for pattern in GROUPS[m.kind][1])
    return m.kind == kind


def active_mute(db: Session, org_id: int, device_id: int | None, kind: str) -> AlertMute | None:
    now = _now()
    open_now = db.query(AlertMute).filter(AlertMute.org_id == org_id, AlertMute.ends_at >= now, AlertMute.starts_at <= now)
    return next((m for m in open_now.order_by(AlertMute.id) if covers(m, device_id, kind)), None)


def held_back(db: Session, org_id: int, device_id: int | None, kind: str, severity: str, message: str, fp: str) -> bool:
    """True when a maintenance window covers this alert, which is then kept until the window ends. For alerts about something
    that happens once; a source that checks again and again can just count, because its next check raises the alert."""
    mute = active_mute(db, org_id, device_id, kind)
    if mute is None:
        return False
    mute.suppressed += 1
    if kind in EXPECTED:
        return True
    if db.query(Alert.id).filter(Alert.org_id == org_id, Alert.fingerprint == fp, Alert.acked.is_(False)).first():
        return True  # people already see it
    held = db.query(HeldAlert).filter(HeldAlert.org_id == org_id, HeldAlert.fingerprint == fp).first()
    if held is None:
        try:
            with db.begin_nested():
                db.add(HeldAlert(org_id=org_id, device_id=device_id, mute_id=mute.id, kind=kind, severity=severity,
                                 message=message[:2000], fingerprint=fp, occurrences=1, first_seen_at=_now(), last_seen_at=_now()))
            return True
        except IntegrityError:  # the same event arrived twice at once
            held = db.query(HeldAlert).filter(HeldAlert.org_id == org_id, HeldAlert.fingerprint == fp).one()
    held.occurrences += 1
    held.last_seen_at, held.message = _now(), message[:2000]
    if severity == "critical":
        held.severity = "critical"
    db.flush()
    return True


def drop_held(db: Session, org_id: int, fp: str) -> bool:
    """The problem cleared before the window ended: nobody needs to hear about it."""
    return bool(db.query(HeldAlert).filter(HeldAlert.org_id == org_id, HeldAlert.fingerprint == fp).delete(synchronize_session=False))


def release_held(db: Session) -> int:
    """Raise what was held back by windows that are over. Called by the scheduler before notifications go out."""
    from app.core.proof import emit

    released: dict[int, list[int]] = {}
    for held in db.query(HeldAlert).order_by(HeldAlert.first_seen_at, HeldAlert.id).with_for_update(skip_locked=True).all():
        if active_mute(db, held.org_id, held.device_id, held.kind) is not None:
            continue
        alert = db.query(Alert).filter(Alert.org_id == held.org_id, Alert.fingerprint == held.fingerprint, Alert.acked.is_(False)).first()
        if alert is not None:
            alert.occurrences += held.occurrences
        else:
            reason = db.get(AlertMute, held.mute_id).reason
            alert = Alert(org_id=held.org_id, device_id=held.device_id, kind=held.kind, severity=held.severity, fingerprint=held.fingerprint,
                          message=f"{held.message} (Held back during maintenance: {reason})", occurrences=held.occurrences, last_seen_at=held.last_seen_at)
            db.add(alert)
        db.delete(held)
        db.flush()
        released.setdefault(held.org_id, []).append(alert.id)
    db.commit()
    for org_id, ids in released.items():
        emit(db, "alert.held.released", {"alert_ids": ids[:200], "count": len(ids)}, {"actor_id": "maintenance", "actor_type": "system"},
             {"org_id": org_id}, {"reason": "maintenance window ended"})
        publish({"type": "alert", "org_id": org_id})
    return sum(len(ids) for ids in released.values())


def raise_alert(db: Session, org_id: int, device_id: int | None, kind: str, severity: str, message: str, key: str, *,
                recurring: bool = False) -> tuple[Alert | None, str]:
    """One open alert per fingerprint. Returns (alert, outcome) with outcome new | repeat | muted.

    recurring: the caller checks this again by itself while the problem lasts, so during a maintenance window it is only
    counted. Anything else is held and raised when the window ends, unless resolve_alert is called first."""
    fp = fingerprint(org_id, device_id, kind, key)
    if recurring:
        mute = active_mute(db, org_id, device_id, kind)
        if mute is not None:
            mute.suppressed += 1
            return None, "muted"
    elif held_back(db, org_id, device_id, kind, severity, message, fp):
        return None, "muted"
    existing = db.query(Alert).filter(Alert.org_id == org_id, Alert.fingerprint == fp, Alert.acked.is_(False)).first()
    if existing:
        existing.occurrences += 1
        existing.last_seen_at = _now()
        existing.message = message[:2000]
        if severity == "critical":
            existing.severity = "critical"
        return existing, "repeat"
    alert = Alert(org_id=org_id, device_id=device_id, kind=kind, severity=severity, message=message[:2000],
                  fingerprint=fp, occurrences=1, last_seen_at=_now())
    db.add(alert)
    db.flush()
    return alert, "new"


def resolve_alert(db: Session, org_id: int, device_id: int | None, kind: str, key: str) -> bool:
    fp = fingerprint(org_id, device_id, kind, key)
    drop_held(db, org_id, fp)
    open_alert = db.query(Alert).filter(Alert.org_id == org_id, Alert.fingerprint == fp, Alert.acked.is_(False)).first()
    if open_alert:
        open_alert.acked = True
        return True
    return False


def probe(m: MonitorDefinition) -> probes.ProbeResult:
    try:
        if m.kind == "ping":
            return probes.ping(m.host)
        if m.kind == "tcp":
            return probes.tcp(m.host, m.port)
        if m.kind == "http":
            return probes.http(m.url, expect_status=m.expect_status or None)
        if m.kind == "snmp":
            return probes.snmp_get(m.host, m.snmp_oid, m.snmp_community or "public", m.port or 161)
    except probes.ProbeBlocked as exc:
        return probes.ProbeResult("unknown", detail=f"blocked: {exc}")
    return probes.ProbeResult("unknown", detail=f"unknown monitor kind {m.kind}")


def run_definition(db: Session, m: MonitorDefinition) -> dict:
    """Run one monitor from the server, record the result, and raise or resolve its alert."""
    return apply_result(db, m, probe(m))


def apply_result(db: Session, m: MonitorDefinition, result: probes.ProbeResult) -> dict:
    """Record a result (from the server or an agent) and raise or resolve the monitor's alert."""
    from app.services.notifier import send_alert

    status = result.status
    if status == "ok" and m.threshold_ms and result.latency_ms > m.threshold_ms:
        status = "warning"
    m.last_status, m.last_detail = status, result.detail[:300]
    m.last_value, m.last_latency_ms, m.last_run_at = (result.value or "")[:300], result.latency_ms, _now()
    target = m.url if m.kind == "http" else f"{m.host}:{m.port}" if m.port else m.host
    if m.device_id:
        db.add(MonitorCheck(org_id=m.org_id, device_id=m.device_id, kind=m.kind, target=target[:255], status=status,
                            latency_ms=result.latency_ms, threshold_ms=m.threshold_ms))
    key = f"monitor:{m.id}"
    outcome = "none"
    if status in ("critical", "unknown"):
        m.consecutive_failures += 1
        if m.consecutive_failures >= max(1, m.failures_to_alert):
            alert, outcome = raise_alert(db, m.org_id, m.device_id, f"monitor.{m.kind}", "critical",
                                         f"{m.name}: {result.detail or status} ({m.consecutive_failures} consecutive failures)", key, recurring=True)
            if outcome == "new" and alert is not None:
                db.commit()
                send_alert({"id": alert.id, "org_id": alert.org_id, "device_id": alert.device_id, "kind": alert.kind,
                            "severity": alert.severity, "message": alert.message}, db)
    elif status == "warning":
        m.consecutive_failures = 0
        _, outcome = raise_alert(db, m.org_id, m.device_id, f"monitor.{m.kind}", "warning",
                                 f"{m.name}: latency {result.latency_ms} ms above {m.threshold_ms:g} ms", key, recurring=True)
    else:
        m.consecutive_failures = 0
        if resolve_alert(db, m.org_id, m.device_id, f"monitor.{m.kind}", key):
            outcome = "resolved"
    db.commit()
    return {"id": m.id, "status": status, "latency_ms": result.latency_ms, "detail": result.detail, "value": result.value,
            "consecutive_failures": m.consecutive_failures, "alert": outcome}


def due(db: Session, now: dt.datetime | None = None) -> list[MonitorDefinition]:
    now = now or _now()
    out = []
    for m in db.query(MonitorDefinition).filter(MonitorDefinition.enabled.is_(True), MonitorDefinition.run_from == "server").all():
        last = _aware(m.last_run_at)
        if last is None or (now - last).total_seconds() >= max(30, m.interval_s):
            out.append(m)
    return out
