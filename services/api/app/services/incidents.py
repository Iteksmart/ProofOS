"""Related alerts become one incident, given to whoever is on call.

Alerts are related when they come from the same office (or, without one, the same client, or the same
computer) within WINDOW of each other. A lone alert stays a plain alert. An incident closes by itself
once every alert on it has been acknowledged or has recovered.
"""
from __future__ import annotations

import datetime as dt
import json
import logging

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import (Alert, AlertIncident, AutoFix, Connector, Customer, Device, DeviceMetric, OnCallShift,
                               Site, TelemetryEvent, User, WebPushSubscription)
from app.services import alert_channels, monitoring, webpush

log = logging.getLogger("proofos.incidents")
WINDOW = dt.timedelta(minutes=15)
LOOKBACK = dt.timedelta(hours=1)
TRANSPORT = None
SYSTEM = {"actor_id": "incidents", "actor_type": "system"}


def _aware(t: dt.datetime | None) -> dt.datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _scope_of(device: Device) -> str:
    if device.site_id:
        return f"site:{device.site_id}"
    if device.customer_id:
        return f"customer:{device.customer_id}"
    return f"device:{device.id}"


def _place(db: Session, scope: str) -> str:
    kind, _, raw = scope.partition(":")
    row = db.get({"site": Site, "customer": Customer, "device": Device}[kind], int(raw))
    if row is None:
        return "a removed location" if kind != "device" else "a removed computer"
    if kind == "site":
        customer = db.get(Customer, row.customer_id)
        return f"{customer.name}, {row.name}" if customer else row.name
    return row.hostname if kind == "device" else row.name


def on_call_user(db: Session, org_id: int, now: dt.datetime) -> User | None:
    return (db.query(User).join(OnCallShift, OnCallShift.user_id == User.id)
            .filter(OnCallShift.org_id == org_id, User.org_id == org_id, User.disabled_at.is_(None), OnCallShift.starts_at <= now, OnCallShift.ends_at > now)
            .order_by(OnCallShift.starts_at.desc(), OnCallShift.id.desc()).first())


def _last_alert_at(db: Session, incident: AlertIncident) -> dt.datetime:
    latest = db.query(func.max(Alert.created_at)).filter(Alert.incident_id == incident.id).scalar()
    return _aware(latest or incident.created_at)


def group(db: Session, now: dt.datetime) -> list[AlertIncident]:
    """Attach recent ungrouped alerts to incidents. Returns the incidents opened by this call."""
    rows = (db.query(Alert, Device).join(Device, (Device.id == Alert.device_id) & (Device.org_id == Alert.org_id))
            .filter(Alert.acked.is_(False), Alert.incident_id.is_(None), Alert.no_group.is_(False),
                    Alert.severity.in_(("warning", "critical")), Alert.created_at >= now - LOOKBACK)
            .order_by(Alert.created_at, Alert.id).all())
    buckets: dict[tuple[int, str], list[Alert]] = {}
    for alert, device in rows:
        if monitoring.active_mute(db, alert.org_id, alert.device_id, alert.kind) is None:
            buckets.setdefault((alert.org_id, _scope_of(device)), []).append(alert)
    opened: list[AlertIncident] = []
    for (org_id, scope), alerts in buckets.items():
        current = (db.query(AlertIncident).filter(AlertIncident.org_id == org_id, AlertIncident.scope == scope,
                   AlertIncident.status == "open").order_by(AlertIncident.id.desc()).first())
        last = _last_alert_at(db, current) if current else None
        cluster: list[Alert] = []
        for alert in alerts:
            at = _aware(alert.created_at)
            if current is not None and abs(at - last) <= WINDOW:
                alert.incident_id = current.id
                last = max(last, at)
                continue
            if cluster and at - _aware(cluster[-1].created_at) > WINDOW:
                cluster = []
            cluster.append(alert)
            if len(cluster) >= 2:
                current = AlertIncident(org_id=org_id, scope=scope, title=f"Several problems at {_place(db, scope)}"[:300], created_at=now)
                db.add(current)
                db.flush()
                for member in cluster:
                    member.incident_id = current.id
                opened.append(current)
                last, cluster = at, []
    db.commit()
    for incident in opened:
        emit(db, "incident.opened", {"incident_id": incident.id, "scope": incident.scope}, SYSTEM, {"org_id": incident.org_id}, {"reason": "related alerts"})
    return opened


def notify(db: Session, incident: AlertIncident, person: User) -> None:
    alerts = db.query(Alert).filter(Alert.incident_id == incident.id).order_by(Alert.id).all()
    summary = f"{incident.title}: {len(alerts)} related alerts"
    lines = "\n".join(f"- [{a.severity}] {a.message}" for a in alerts[:25])
    from app.services.escalation import _email

    try:
        _email(person.email, f"ProofOS incident {incident.id}: {incident.title}", f"You are on call and this is assigned to you.\n\n{summary}\n\n{lines}")
    except Exception as exc:  # noqa: BLE001
        log.warning("incident %s email failed: %s", incident.id, type(exc).__name__)
    for sub in db.query(WebPushSubscription).filter(WebPushSubscription.org_id == incident.org_id, WebPushSubscription.user_id == person.id).all():
        try:
            webpush.send(db, sub, {"title": "Incident assigned to you", "body": summary[:180], "tag": f"incident-{incident.id}", "url": "/app?m=alerts"})
        except Exception as exc:  # noqa: BLE001
            log.warning("incident %s push failed: %s", incident.id, type(exc).__name__)
    severity = "critical" if any(a.severity == "critical" for a in alerts) else "warning"
    for conn in db.query(Connector).filter(Connector.org_id == incident.org_id, Connector.enabled.is_(True), Connector.kind.in_(("slack", "teams"))).all():
        if not alert_channels.wants(conn, severity):
            continue
        try:
            alert_channels.alert_opened(conn, {"id": incident.id, "org_id": incident.org_id, "kind": "incident", "severity": severity,
                                               "message": f"{summary}. On call: {person.email}"}, "", TRANSPORT)
        except Exception as exc:  # noqa: BLE001
            log.warning("incident %s to %s failed: %s", incident.id, conn.kind, type(exc).__name__)


def sweep(db: Session, now: dt.datetime | None = None) -> int:
    now = now or dt.datetime.now(dt.timezone.utc)
    opened = group(db, now)
    for incident in db.query(AlertIncident).filter(AlertIncident.status == "open").all():
        if not db.query(Alert.id).filter(Alert.incident_id == incident.id, Alert.acked.is_(False)).first():
            incident.status, incident.resolved_at = "resolved", now
            db.commit()
            emit(db, "incident.resolved", {"incident_id": incident.id, "how": "every alert cleared"}, SYSTEM, {"org_id": incident.org_id}, {"reason": "alerts cleared"})
        elif incident.notified_at is None and incident.acked_at is None:
            person = on_call_user(db, incident.org_id, now)
            if person is None:
                continue  # tried again next sweep, so a shift that starts later still gets it
            incident.assigned_user_id, incident.notified_at = person.id, now
            db.commit()  # marked first: a failing channel must not send again every 15 seconds
            notify(db, incident, person)
            emit(db, "incident.assigned", {"incident_id": incident.id, "user_id": person.id}, SYSTEM, {"org_id": incident.org_id}, {"reason": "on call"})
    return len(opened)


def timeline(db: Session, incident: AlertIncident) -> dict:
    """Alerts, automatic actions, error logs, service-objective breaches and load around the incident."""
    alerts = db.query(Alert).filter(Alert.incident_id == incident.id).order_by(Alert.created_at, Alert.id).all()
    times = [_aware(a.created_at) for a in alerts] or [_aware(incident.created_at)]
    start = min(times) - WINDOW
    end = (_aware(incident.resolved_at) or dt.datetime.now(dt.timezone.utc)) + dt.timedelta(minutes=1)
    end = min(end, start + dt.timedelta(days=1))
    org = incident.org_id
    ids = {a.device_id for a in alerts if a.device_id}
    devices = {d.id: d for d in db.query(Device).filter(Device.org_id == org, Device.id.in_(ids)).all()} if ids else {}
    events = [{"at": _aware(a.created_at), "type": "alert", "text": a.message, "where": devices[a.device_id].hostname if a.device_id in devices else "",
               "severity": a.severity, "alert_id": a.id, "cleared": a.acked} for a in alerts]
    load = []
    truncated = False
    if devices:
        for f in db.query(AutoFix).filter(AutoFix.org_id == org, AutoFix.device_id.in_(devices), AutoFix.created_at >= start, AutoFix.created_at <= end).order_by(AutoFix.id):
            events.append({"at": _aware(f.created_at), "type": "action", "text": f"Automatic fix {f.playbook.replace('_', ' ')}: {f.status.replace('_', ' ')}", "where": devices[f.device_id].hostname})
        hosts = {d.hostname.lower(): d.hostname for d in devices.values()}
        logs = (db.query(TelemetryEvent).filter(TelemetryEvent.org_id == org, TelemetryEvent.kind == "log", TelemetryEvent.observed_at >= start,
                TelemetryEvent.observed_at <= end, func.upper(TelemetryEvent.severity).in_(("ERROR", "FATAL", "CRITICAL")))
                .order_by(TelemetryEvent.observed_at).limit(2000).all())
        matched = []
        for row in logs:
            try:
                host = str((json.loads(row.attributes or "{}") or {}).get("host.name", ""))
            except (ValueError, AttributeError):
                host = ""
            name = hosts.get(host.lower()) or hosts.get(row.service.lower())
            if name:
                matched.append({"at": _aware(row.observed_at), "type": "log", "text": (row.body or row.name)[:500], "where": name})
        truncated = len(matched) > 200
        events += matched[:200]
        stats = (db.query(DeviceMetric.device_id, func.max(DeviceMetric.cpu), func.max(DeviceMetric.mem), func.max(DeviceMetric.disk), func.count(DeviceMetric.id))
                 .filter(DeviceMetric.org_id == org, DeviceMetric.device_id.in_(devices), DeviceMetric.created_at >= start, DeviceMetric.created_at <= end)
                 .group_by(DeviceMetric.device_id).all())
        load = [{"hostname": devices[i].hostname, "cpu": round(c or 0), "mem": round(m or 0), "disk": round(k or 0), "samples": n} for i, c, m, k, n in stats]
    for a in db.query(Alert).filter(Alert.org_id == org, Alert.kind == "slo_breach", Alert.created_at >= start, Alert.created_at <= end).all():
        events.append({"at": _aware(a.created_at), "type": "slo", "text": a.message, "where": "whole workspace"})
    events.sort(key=lambda e: e["at"])
    return {"from": start, "to": end, "events": events, "load": load, "logs_truncated": truncated}
