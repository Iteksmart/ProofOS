"""Scheduled monitors, alert deduplication and maintenance-window mutes."""
from __future__ import annotations

import datetime as dt
import hashlib

from sqlalchemy.orm import Session

from app.models.models import Alert, AlertMute, MonitorCheck, MonitorDefinition
from app.services import probes


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _aware(t: dt.datetime | None) -> dt.datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def fingerprint(org_id: int, device_id: int | None, kind: str, key: str) -> str:
    return hashlib.sha256(f"{org_id}|{device_id}|{kind}|{key}".encode()).hexdigest()


def active_mute(db: Session, org_id: int, device_id: int | None, kind: str) -> AlertMute | None:
    now = _now()
    for m in db.query(AlertMute).filter(AlertMute.org_id == org_id).all():
        if _aware(m.starts_at) <= now <= _aware(m.ends_at) and (m.device_id in (None, device_id)) and (not m.kind or m.kind == kind):
            return m
    return None


def raise_alert(db: Session, org_id: int, device_id: int | None, kind: str, severity: str, message: str, key: str) -> tuple[Alert | None, str]:
    """One open alert per fingerprint. Returns (alert, outcome) with outcome new | repeat | muted."""
    mute = active_mute(db, org_id, device_id, kind)
    if mute is not None:
        mute.suppressed += 1
        return None, "muted"
    fp = fingerprint(org_id, device_id, kind, key)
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
                                         f"{m.name}: {result.detail or status} ({m.consecutive_failures} consecutive failures)", key)
            if outcome == "new" and alert is not None:
                db.commit()
                send_alert({"id": alert.id, "org_id": alert.org_id, "device_id": alert.device_id, "kind": alert.kind,
                            "severity": alert.severity, "message": alert.message}, db)
    elif status == "warning":
        m.consecutive_failures = 0
        _, outcome = raise_alert(db, m.org_id, m.device_id, f"monitor.{m.kind}", "warning",
                                 f"{m.name}: latency {result.latency_ms} ms above {m.threshold_ms:g} ms", key)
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
