"""An alert nobody acknowledges is sent again, so it is not lost because one person missed it.

Each alert escalates once: to the workspace's Slack, Teams and PagerDuty connectors, and by email to
one named person on the team. Only alerts raised after escalation was switched on are considered.
"""
from __future__ import annotations

import datetime as dt
import logging
from email.message import EmailMessage

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.proof import emit
from app.models.models import Alert, Connector, Device, OnCallShift, Org, User, WebPushSubscription
from app.services import alert_channels, monitoring, webpush

log = logging.getLogger("proofos.escalation")
TRANSPORT = None
BATCH = 20  # per workspace per sweep, so a site outage does not become a flood


def _email(to: str, subject: str, body: str) -> None:
    from app.services.password_reset import deliver

    settings = get_settings()
    if not settings.smtp_host:
        return
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, settings.smtp_from or settings.smtp_user, to
    msg.set_content(body)
    deliver(msg)


def sweep(db: Session, now: dt.datetime | None = None) -> int:
    now = now or dt.datetime.now(dt.timezone.utc)
    total = 0
    for org in db.query(Org).filter(Org.escalate_after_minutes > 0, Org.escalate_since.isnot(None)).all():
        minutes = org.escalate_after_minutes
        due = db.query(Alert).filter(
            Alert.org_id == org.id, Alert.acked.is_(False), Alert.escalated_at.is_(None),
            Alert.created_at >= org.escalate_since, Alert.created_at <= now - dt.timedelta(minutes=minutes),
        ).order_by(Alert.id).limit(BATCH).all()
        due = [a for a in due if monitoring.active_mute(db, org.id, a.device_id, a.kind) is None]
        if not due:
            continue
        for a in due:
            a.escalated_at = now
        db.commit()  # marked first: a failing channel must not send the same alert every 15 seconds
        connectors = db.query(Connector).filter(Connector.org_id == org.id, Connector.enabled.is_(True),
                                                Connector.kind.in_(("slack", "teams", "pagerduty"))).all()
        lines = []
        for a in due:
            device = db.get(Device, a.device_id) if a.device_id else None
            host = device.hostname if device else ""
            text = f"Not acknowledged after {minutes} minutes: {a.message}"
            lines.append(f"- [{a.severity}] {host or 'no device'}: {a.message}")
            payload = {"id": a.id, "org_id": org.id, "kind": a.kind, "severity": a.severity, "message": text}
            for conn in connectors:
                if not alert_channels.wants(conn, a.severity):
                    continue
                try:
                    alert_channels.alert_opened(conn, payload, host, TRANSPORT)
                except Exception as exc:  # noqa: BLE001
                    log.warning("escalation of alert %s to %s failed: %s", a.id, conn.kind, type(exc).__name__)
        on_call = [email for (email,) in db.query(User.email).join(OnCallShift, OnCallShift.user_id == User.id).filter(
            OnCallShift.org_id == org.id, User.org_id == org.id, User.disabled_at.is_(None), OnCallShift.starts_at <= now, OnCallShift.ends_at > now).all()]
        for recipient in sorted({e.lower() for e in [org.escalate_email, *on_call] if e}):
            try:
                _email(recipient, f"ProofOS: {len(due)} alert(s) not acknowledged",
                       f"Nobody has acknowledged these for {minutes} minutes:\n\n" + "\n".join(lines))
            except Exception as exc:  # noqa: BLE001
                log.warning("escalation email failed: %s", type(exc).__name__)
        # phones too: the people named or on call, or everyone subscribed when none of them is
        subs = db.query(WebPushSubscription).filter(WebPushSubscription.org_id == org.id).all()
        wanted = {e.lower() for e in [org.escalate_email, *on_call] if e}
        ids = {i for (i, email) in db.query(User.id, User.email).filter(User.org_id == org.id, User.disabled_at.is_(None)).all() if email.lower() in wanted}
        for sub in [s for s in subs if s.user_id in ids] or subs:
            try:
                webpush.send(db, sub, {"title": "Alert not acknowledged", "body": due[0].message[:180], "tag": f"escalated-{due[0].id}", "url": "/app?m=alerts"})
            except Exception as exc:  # noqa: BLE001
                log.warning("escalation push failed: %s", type(exc).__name__)
        emit(db, "alert.escalated", {"alert_ids": [a.id for a in due], "after_minutes": minutes},
             {"actor_id": "escalation", "actor_type": "system"}, {"org_id": org.id}, {"reason": "not acknowledged"})
        db.commit()
        total += len(due)
    return total
