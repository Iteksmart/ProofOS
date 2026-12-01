"""ServiceNow: ProofOS tickets mirrored as incidents through the Table API, and incident updates back.

Outbound: a new or changed ticket is created/updated as an incident; replies to the customer go
to the incident's "comments", internal notes to "work_notes". Inbound: a ServiceNow business rule
posts incident changes to ProofOS. Text written by one side carries a "[ProofOS]" marker, and
inbound changes are applied without being pushed back, so updates never loop.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading

import httpx
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.models import Connector, ExternalLink, Ticket, TicketComment
from app.services import vault

log = logging.getLogger("proofos.servicenow")
MARK = "[ProofOS]"
STATE_TO_SN = {"open": "1", "in_progress": "2", "pending": "3", "resolved": "6", "closed": "7", "cancelled": "8"}
STATE_FROM_SN = {"1": "open", "2": "in_progress", "3": "pending", "6": "resolved", "7": "closed", "8": "cancelled"}
URGENCY = {"urgent": ("1", "1"), "high": ("2", "2"), "normal": ("3", "2"), "low": ("3", "3")}  # (urgency, impact)
PRIORITY_FROM_SN = {"1": "urgent", "2": "high", "3": "normal", "4": "low", "5": "low"}
_INSTANCE = re.compile(r"^https://[A-Za-z0-9.\-]+(:\d+)?/?$")


def valid_instance(url: str) -> bool:
    return bool(_INSTANCE.match(url or ""))


def _client(conn: Connector, transport=None) -> httpx.Client:
    cfg = json.loads(conn.config or "{}")
    secret = json.loads(vault.decrypt(conn.secret_enc)) if conn.secret_enc else {}
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    auth = None
    if secret.get("oauth_token"):
        headers["Authorization"] = f"Bearer {secret['oauth_token']}"
    else:
        auth = (secret.get("username", ""), secret.get("password", ""))
    return httpx.Client(base_url=cfg["instance_url"].rstrip("/"), headers=headers, auth=auth, timeout=20, transport=transport)


def incident_fields(ticket: Ticket, proof_url: str = "") -> dict:
    urgency, impact = URGENCY.get(ticket.priority, ("3", "2"))
    fields = {
        "short_description": ticket.title[:160],
        "description": f"{ticket.body or ''}\n\n{MARK} Ticket #{ticket.id}. Every action on it is signed in ProofOS.{f' {proof_url}' if proof_url else ''}".strip(),
        "urgency": urgency, "impact": impact, "state": STATE_TO_SN.get(ticket.status, "1"),
        "correlation_id": f"proofos:{ticket.org_id}:{ticket.id}", "correlation_display": "ProofOS",
    }
    if ticket.status in {"resolved", "closed"}:  # ServiceNow requires a resolution code and notes
        fields.update(close_code="Solved (Permanently)", close_notes=f"{MARK} Resolved in ProofOS.")
    return fields


def test_connection(conn: Connector, transport=None) -> str:
    with _client(conn, transport) as c:
        r = c.get("/api/now/table/incident", params={"sysparm_limit": "1", "sysparm_fields": "sys_id"})
    if r.status_code == 401:
        raise RuntimeError("ServiceNow rejected the credentials (401).")
    if r.status_code == 403:
        raise RuntimeError("The ServiceNow user cannot read incidents (403). Give it the itil role.")
    r.raise_for_status()
    return "Connected: the account can read incidents."


def push_ticket(db: Session, conn: Connector, ticket: Ticket, transport=None) -> ExternalLink:
    link = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id, ExternalLink.local_kind == "ticket",
                                         ExternalLink.local_id == ticket.id).first()
    with _client(conn, transport) as c:
        if link:
            r = c.patch(f"/api/now/table/incident/{link.external_id}", json=incident_fields(ticket))
        else:
            r = c.post("/api/now/table/incident", json=incident_fields(ticket))
        r.raise_for_status()
    result = r.json().get("result", {})
    if not link:
        link = ExternalLink(org_id=ticket.org_id, connector_id=conn.id, local_kind="ticket", local_id=ticket.id,
                            external_id=result["sys_id"], external_number=result.get("number", ""))
        db.add(link)
    link.synced_at = dt.datetime.now(dt.timezone.utc)
    return link


def push_comment(db: Session, conn: Connector, comment: TicketComment, transport=None) -> bool:
    link = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id, ExternalLink.local_kind == "ticket",
                                         ExternalLink.local_id == comment.ticket_id).first()
    if not link or comment.body.startswith(MARK) or comment.author == "ServiceNow":
        return False
    field = "comments" if comment.public else "work_notes"
    with _client(conn, transport) as c:
        c.patch(f"/api/now/table/incident/{link.external_id}", json={field: f"{MARK} {comment.author}: {comment.body}"}).raise_for_status()
    return True


def apply_inbound(db: Session, conn: Connector, payload: dict) -> dict:
    """Apply an incident change sent by the ServiceNow business rule. Never pushes back."""
    sys_id = str(payload.get("sys_id") or "")
    link = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id, ExternalLink.external_id == sys_id).first()
    if link is None:
        return {"ignored": "incident is not linked to a ProofOS ticket"}
    ticket = db.get(Ticket, link.local_id)
    if ticket is None or ticket.org_id != conn.org_id:
        return {"ignored": "ticket not found"}
    db.info["servicenow_inbound"] = True  # suppress the outbound push for this transaction
    changed = []
    state = STATE_FROM_SN.get(str(payload.get("state") or ""))
    if state and state != ticket.status:
        ticket.status = state
        changed.append("status")
    priority = PRIORITY_FROM_SN.get(str(payload.get("priority") or ""))
    if priority and priority != ticket.priority:
        ticket.priority = priority
        changed.append("priority")
    assignee = str(payload.get("assigned_to") or "")[:255]
    if assignee and assignee != ticket.assignee:
        ticket.assignee = assignee
        changed.append("assignee")
    for field, public in (("comments", True), ("work_notes", False)):
        text = str(payload.get(field) or "").strip()
        if text and MARK not in text:
            db.add(TicketComment(ticket_id=ticket.id, org_id=ticket.org_id, author="ServiceNow", body=text[:20000], public=public))
            changed.append(field)
    link.synced_at = dt.datetime.now(dt.timezone.utc)
    return {"ticket_id": ticket.id, "changed": changed, "number": link.external_number}


# ----------------------------------------------------------------------------- automatic sync

def _enabled_connector(db: Session, org_id: int) -> Connector | None:
    return db.query(Connector).filter(Connector.org_id == org_id, Connector.kind == "servicenow", Connector.enabled.is_(True)).first()


def _sync(ticket_ids: set[int], comment_ids: set[int]) -> None:
    from app.core.db import SessionLocal

    with SessionLocal() as db:
        for tid in ticket_ids:
            ticket = db.get(Ticket, tid)
            conn = _enabled_connector(db, ticket.org_id) if ticket else None
            if not conn:
                continue
            try:
                push_ticket(db, conn, ticket)
                conn.last_status, conn.last_message, conn.last_sync_at = "ok", f"Synced ticket #{tid}", dt.datetime.now(dt.timezone.utc)
            except Exception as exc:  # noqa: BLE001 - recorded on the connector, never breaks ticket work
                conn.last_status, conn.last_message = "error", f"Ticket #{tid}: {type(exc).__name__}: {str(exc)[:300]}"
            db.commit()
        for cid in comment_ids:
            comment = db.get(TicketComment, cid)
            conn = _enabled_connector(db, comment.org_id) if comment else None
            if conn:
                try:
                    push_comment(db, conn, comment)
                except Exception as exc:  # noqa: BLE001
                    conn.last_status, conn.last_message = "error", f"Comment #{cid}: {str(exc)[:300]}"
                    db.commit()


@event.listens_for(Session, "after_flush")
def _collect(session, flush_context) -> None:
    if session.info.get("servicenow_inbound"):
        return
    for obj in list(session.new) + list(session.dirty):
        if isinstance(obj, Ticket) and obj.id:
            session.info.setdefault("sn_tickets", set()).add(obj.id)
        elif isinstance(obj, TicketComment) and obj.id and obj in session.new:
            session.info.setdefault("sn_comments", set()).add(obj.id)


@event.listens_for(Session, "after_commit")
def _after_commit(session) -> None:
    tickets, comments = session.info.pop("sn_tickets", set()), session.info.pop("sn_comments", set())
    session.info.pop("servicenow_inbound", None)
    if (tickets or comments) and SYNC_ENABLED:
        threading.Thread(target=_sync, args=(tickets, comments), daemon=True, name="servicenow-sync").start()


@event.listens_for(Session, "after_rollback")
def _forget(session) -> None:
    for key in ("sn_tickets", "sn_comments", "servicenow_inbound"):
        session.info.pop(key, None)


SYNC_ENABLED = True  # tests switch this off and call push_ticket directly
