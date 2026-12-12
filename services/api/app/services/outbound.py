"""Outbound sync: one place that watches tickets, comments and alerts as they are saved, and sends them
to every enabled connector (ServiceNow, Jira, Slack, Teams, PagerDuty) after the transaction commits.

Watching the session catches every path that opens or clears an alert or changes a ticket, not only
the ones that call the notifier. Changes that arrived from an outside system are not sent back.
Delivery runs on a background thread and never fails the request; errors are recorded on the connector.
"""
from __future__ import annotations

import datetime as dt
import logging
import threading

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from app.models.models import Alert, Connector, Device, Ticket, TicketComment

log = logging.getLogger("proofos.outbound")
SYNC_ENABLED = True  # tests switch this off and call the services directly
TICKET_KINDS = ("servicenow", "jira", "connectwise", "autotask")
ALERT_KINDS = ("slack", "teams", "pagerduty")
TRANSPORT = None


def _mark(conn: Connector, ok: bool, message: str) -> None:
    conn.last_status = "ok" if ok else "error"
    conn.last_message = message[:500]
    conn.last_sync_at = dt.datetime.now(dt.timezone.utc)


def deliver(work: dict) -> None:
    from app.core.db import SessionLocal
    from app.services import alert_channels, autotask, connectwise, jira, servicenow

    trackers = {"servicenow": servicenow, "jira": jira, "connectwise": connectwise, "autotask": autotask}
    with SessionLocal() as db:
        def connectors(org_id: int, kinds) -> list[Connector]:
            return db.query(Connector).filter(Connector.org_id == org_id, Connector.kind.in_(kinds), Connector.enabled.is_(True)).all()

        for tid in work.get("tickets", ()):
            t = db.get(Ticket, tid)
            if not t:
                continue
            for conn in connectors(t.org_id, TICKET_KINDS):
                try:
                    trackers[conn.kind].push_ticket(db, conn, t, TRANSPORT)
                    _mark(conn, True, f"Synced ticket #{tid}")
                except Exception as exc:  # noqa: BLE001
                    _mark(conn, False, f"Ticket #{tid}: {type(exc).__name__}: {exc}")
                db.commit()
        for tid in work.get("new_tickets", ()):
            t = db.get(Ticket, tid)
            if not t or t.priority not in {"urgent", "high"}:
                continue
            for conn in connectors(t.org_id, ("slack", "teams")):
                try:
                    alert_channels.ticket_opened(conn, {"id": t.id, "title": t.title, "body": t.body, "priority": t.priority}, TRANSPORT)
                    _mark(conn, True, f"Posted ticket #{tid}")
                except Exception as exc:  # noqa: BLE001
                    _mark(conn, False, f"Ticket #{tid}: {type(exc).__name__}: {exc}")
                db.commit()
        for cid in work.get("comments", ()):
            cm = db.get(TicketComment, cid)
            if not cm:
                continue
            for conn in connectors(cm.org_id, TICKET_KINDS):
                try:
                    trackers[conn.kind].push_comment(db, conn, cm, TRANSPORT)
                except Exception as exc:  # noqa: BLE001
                    _mark(conn, False, f"Comment #{cid}: {exc}")
                db.commit()
        for aid, change in work.get("alerts", {}).items():
            a = db.get(Alert, aid)
            if not a:
                continue
            host = db.get(Device, a.device_id).hostname if a.device_id and db.get(Device, a.device_id) else ""
            payload = {"id": a.id, "org_id": a.org_id, "kind": a.kind, "severity": a.severity, "message": a.message}
            for conn in connectors(a.org_id, ALERT_KINDS):
                if conn.kind in work.get("skip_kinds", ()) or not alert_channels.wants(conn, a.severity):
                    continue
                try:
                    (alert_channels.alert_opened if change == "opened" else alert_channels.alert_resolved)(conn, payload, host, TRANSPORT)
                    _mark(conn, True, f"Alert #{aid} {change}")
                except Exception as exc:  # noqa: BLE001
                    _mark(conn, False, f"Alert #{aid}: {type(exc).__name__}: {exc}")
                db.commit()


@event.listens_for(Session, "after_flush")
def _collect(session, flush_context) -> None:
    inbound = session.info.get("external_inbound") or session.info.get("servicenow_inbound")
    work = session.info.setdefault("outbound", {"tickets": set(), "new_tickets": set(), "comments": set(), "alerts": {}, "skip_kinds": set()})
    work["skip_kinds"] |= set(session.info.get("skip_alert_kinds", ()))
    for obj in session.new:
        if isinstance(obj, Alert) and obj.id and not obj.acked:
            work["alerts"][obj.id] = "opened"
        elif inbound:
            continue
        elif isinstance(obj, Ticket) and obj.id:
            work["tickets"].add(obj.id)
            work["new_tickets"].add(obj.id)
        elif isinstance(obj, TicketComment) and obj.id:
            work["comments"].add(obj.id)
    for obj in session.dirty:
        if isinstance(obj, Alert) and obj.id:
            hist = inspect(obj).attrs.acked.history
            if hist.has_changes() and obj.acked and work["alerts"].get(obj.id) != "opened":
                work["alerts"][obj.id] = "resolved"
            elif hist.has_changes() and not obj.acked:
                work["alerts"][obj.id] = "opened"  # re-fired
        elif isinstance(obj, Ticket) and obj.id and not inbound and session.is_modified(obj, include_collections=False):
            work["tickets"].add(obj.id)


@event.listens_for(Session, "after_commit")
def _after_commit(session) -> None:
    work = session.info.pop("outbound", None)
    session.info.pop("external_inbound", None)
    session.info.pop("servicenow_inbound", None)
    session.info.pop("skip_alert_kinds", None)
    if not work or not SYNC_ENABLED or not any(v for k, v in work.items() if k != "skip_kinds"):
        return
    threading.Thread(target=_safe_deliver, args=(work,), daemon=True, name="outbound-sync").start()


def _safe_deliver(work: dict) -> None:
    try:
        deliver(work)
    except Exception as exc:  # noqa: BLE001 - e.g. tables missing during a migration
        log.warning("outbound delivery failed: %s", exc)


@event.listens_for(Session, "after_rollback")
def _forget(session) -> None:
    for key in ("outbound", "external_inbound", "servicenow_inbound", "skip_alert_kinds"):
        session.info.pop(key, None)
