"""Autotask PSA: ProofOS tickets mirrored as Autotask tickets (REST API), with status read back on sync.

Outbound: a ticket becomes an Autotask ticket for one company; resolving it sets your "complete" status; replies and notes
become ticket notes. Inbound: Autotask has no simple callback, so "sync" reads the status of linked tickets back.
Status, priority and queue values are numeric IDs that differ per Autotask setup, so they are settings with common
defaults. Not yet tried against a live Autotask instance: test with a sandbox company first.
"""
from __future__ import annotations

import datetime as dt
import json
import re

import httpx
from sqlalchemy.orm import Session

from app.models.models import Connector, ExternalLink, Ticket, TicketComment
from app.services import vault

MARK = "[ProofOS]"
_SITE = re.compile(r"^https://webservices[0-9]*\.autotask\.net/?$")
API = "/ATServicesRest/V1.0"
PRIORITY = {"urgent": 4, "high": 1, "normal": 2, "low": 3}  # common defaults: 1 High, 2 Medium, 3 Low, 4 Critical
STATUS_NEW, STATUS_COMPLETE = 1, 5


def valid_site(url: str) -> bool:
    return bool(_SITE.match(url or ""))


def _client(conn: Connector, transport=None) -> httpx.Client:
    cfg = json.loads(conn.config or "{}")
    sec = json.loads(vault.decrypt(conn.secret_enc))
    return httpx.Client(base_url=cfg["site_url"].rstrip("/") + API, timeout=20, transport=transport,
                        headers={"ApiIntegrationCode": cfg["integration_code"], "UserName": cfg["username"], "Secret": sec["secret"],
                                 "Accept": "application/json", "Content-Type": "application/json"})


def _fail(r: httpx.Response, what: str) -> None:
    if r.status_code in (401, 403):
        raise RuntimeError("Autotask rejected the API user, secret or integration code.")
    if r.status_code >= 400:
        try:
            msg = "; ".join(r.json().get("errors") or []) or r.text
        except ValueError:
            msg = r.text
        raise RuntimeError(f"Autotask refused {what}: {str(msg)[:250]}")


def test_connection(conn: Connector, transport=None) -> str:
    cfg = json.loads(conn.config)
    with _client(conn, transport) as c:
        r = c.get(f"/Companies/{int(cfg['company_id'])}")
        _fail(r, "the company lookup")
        item = r.json().get("item") or {}
        if not item:
            raise RuntimeError(f"Connected, but company {cfg['company_id']} was not found.")
    return f"Connected to Autotask; company {item.get('companyName', cfg['company_id'])} found."


def _ids(cfg: dict) -> tuple[int, int, dict]:
    new, done = int(cfg.get("status_new") or STATUS_NEW), int(cfg.get("status_complete") or STATUS_COMPLETE)
    return new, done, {k: int(cfg.get(f"priority_{k}") or v) for k, v in PRIORITY.items()}


def push_ticket(db: Session, conn: Connector, ticket: Ticket, transport=None) -> ExternalLink:
    cfg = json.loads(conn.config)
    new, done, prio = _ids(cfg)
    link = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id, ExternalLink.local_kind == "ticket", ExternalLink.local_id == ticket.id).first()
    text = f"{ticket.body or ''}\n\n{MARK} Ticket #{ticket.id}. Every action on it is signed in ProofOS."
    with _client(conn, transport) as c:
        if link:
            body = {"id": int(link.external_id), "title": ticket.title[:255]}
            if ticket.status in {"resolved", "closed", "cancelled"}:
                body["status"] = done
            _fail(c.patch("/Tickets", json=body), "the ticket update")
        else:
            body = {"companyID": int(cfg["company_id"]), "title": ticket.title[:255], "description": text[:8000], "status": new,
                    "priority": prio.get(ticket.priority, prio["normal"])}
            if cfg.get("queue_id"):
                body["queueID"] = int(cfg["queue_id"])
            r = c.post("/Tickets", json=body)
            _fail(r, "the new ticket")
            tid = str(r.json().get("itemId") or "")
            if not tid:
                raise RuntimeError("Autotask did not return a ticket id.")
            link = ExternalLink(org_id=ticket.org_id, connector_id=conn.id, local_kind="ticket", local_id=ticket.id, external_id=tid, external_number=f"AT-{tid}")
            db.add(link)
    link.synced_at = dt.datetime.now(dt.timezone.utc)
    return link


def push_comment(db: Session, conn: Connector, comment: TicketComment, transport=None) -> bool:
    link = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id, ExternalLink.local_kind == "ticket", ExternalLink.local_id == comment.ticket_id).first()
    if not link or comment.author == "Autotask" or comment.body.startswith(MARK):
        return False
    with _client(conn, transport) as c:
        _fail(c.post(f"/Tickets/{int(link.external_id)}/Notes", json={"title": "ProofOS", "description": f"{MARK} {comment.author}:\n{comment.body}"[:30000],
                                                                         "noteType": 1, "publish": 1 if comment.public else 2}), "the note")
    return True


def pull_status(db: Session, conn: Connector, transport=None) -> dict:
    """Read the status of every linked, not-yet-resolved ticket back from Autotask."""
    cfg = json.loads(conn.config)
    new, done, _ = _ids(cfg)
    links = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id, ExternalLink.local_kind == "ticket").limit(500).all()
    changed = checked = 0
    with _client(conn, transport) as c:
        for link in links:
            ticket = db.get(Ticket, link.local_id)
            if ticket is None or ticket.status in {"resolved", "closed", "cancelled"}:
                continue
            r = c.get(f"/Tickets/{int(link.external_id)}")
            if r.status_code != 200:
                continue
            checked += 1
            status_id = (r.json().get("item") or {}).get("status")
            status = "resolved" if status_id == done else ("open" if status_id == new else "in_progress")
            if status != ticket.status:
                db.info["external_inbound"] = True
                ticket.status = status
                changed += 1
            link.synced_at = dt.datetime.now(dt.timezone.utc)
    return {"checked": checked, "changed": changed}
