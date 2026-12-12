"""ConnectWise Manage: ProofOS tickets mirrored as service tickets (REST API), and ticket changes back.

Outbound: a ticket becomes a service ticket on the chosen board for one company; resolving it moves the ticket to your
"closed" status; replies and notes become ticket notes. Inbound: a ConnectWise callback (System, Callbacks, type
"ticket") tells ProofOS a ticket changed; ProofOS then reads the ticket from ConnectWise itself rather than trusting the
callback body. "[ProofOS]" markers stop loops. Board, status and priority names must match your ConnectWise setup.
Not yet tried against a live ConnectWise instance: test with a sandbox company first.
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
_SITE = re.compile(r"^https://[A-Za-z0-9\-]+\.myconnectwise\.net/?$")
API = "/v4_6_release/apis/3.0"
PRIORITY = {"urgent": "Priority 1 - Critical", "high": "Priority 2 - High", "normal": "Priority 3 - Medium", "low": "Priority 4 - Low"}


def valid_site(url: str) -> bool:
    return bool(_SITE.match(url or ""))


def _client(conn: Connector, transport=None) -> httpx.Client:
    cfg = json.loads(conn.config or "{}")
    sec = json.loads(vault.decrypt(conn.secret_enc))
    return httpx.Client(base_url=cfg["site_url"].rstrip("/") + API, auth=(f"{cfg['company_id']}+{sec['public_key']}", sec["private_key"]), timeout=20,
                        transport=transport, headers={"clientId": cfg["client_id"], "Accept": "application/json", "Content-Type": "application/json"})


def _fail(r: httpx.Response, what: str) -> None:
    if r.status_code in (401, 403):
        raise RuntimeError("ConnectWise rejected the API keys, company ID or client ID (check the API member's security role).")
    if r.status_code >= 400:
        try:
            msg = r.json().get("message") or r.text
        except ValueError:
            msg = r.text
        raise RuntimeError(f"ConnectWise refused {what}: {str(msg)[:250]}")


def test_connection(conn: Connector, transport=None) -> str:
    cfg = json.loads(conn.config)
    with _client(conn, transport) as c:
        r = c.get("/system/info")
        _fail(r, "the connection test")
        b = c.get("/service/boards", params={"conditions": f'name="{cfg["board"]}"', "pageSize": 1})
        _fail(b, "the board lookup")
        if not b.json():
            raise RuntimeError(f'Connected, but the board "{cfg["board"]}" was not found.')
    return f"Connected to ConnectWise Manage ({r.json().get('version', 'version unknown')}); board {cfg['board']} found."


def _priority(cfg: dict, ticket: Ticket) -> str:
    return cfg.get(f"priority_{ticket.priority}") or PRIORITY.get(ticket.priority, PRIORITY["normal"])


def push_ticket(db: Session, conn: Connector, ticket: Ticket, transport=None) -> ExternalLink:
    cfg = json.loads(conn.config)
    link = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id, ExternalLink.local_kind == "ticket", ExternalLink.local_id == ticket.id).first()
    text = f"{ticket.body or ''}\n\n{MARK} Ticket #{ticket.id}. Every action on it is signed in ProofOS."
    with _client(conn, transport) as c:
        if link:
            ops = [{"op": "replace", "path": "/summary", "value": ticket.title[:100]}]
            if ticket.status in {"resolved", "closed", "cancelled"}:
                ops.append({"op": "replace", "path": "/status", "value": {"name": cfg.get("status_closed") or "Closed"}})
            _fail(c.patch(f"/service/tickets/{link.external_id}", json=ops), "the ticket update")
        else:
            body = {"summary": ticket.title[:100], "board": {"name": cfg["board"]}, "company": {"identifier": cfg["company_identifier"]},
                    "initialDescription": text[:7000], "priority": {"name": _priority(cfg, ticket)}}
            if cfg.get("status_new"):
                body["status"] = {"name": cfg["status_new"]}
            r = c.post("/service/tickets", json=body)
            _fail(r, "the new ticket")
            link = ExternalLink(org_id=ticket.org_id, connector_id=conn.id, local_kind="ticket", local_id=ticket.id,
                                external_id=str(r.json()["id"]), external_number=f"CW-{r.json()['id']}")
            db.add(link)
    link.synced_at = dt.datetime.now(dt.timezone.utc)
    return link


def push_comment(db: Session, conn: Connector, comment: TicketComment, transport=None) -> bool:
    link = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id, ExternalLink.local_kind == "ticket", ExternalLink.local_id == comment.ticket_id).first()
    if not link or comment.author == "ConnectWise" or comment.body.startswith(MARK):
        return False
    with _client(conn, transport) as c:
        _fail(c.post(f"/service/tickets/{link.external_id}/notes", json={"text": f"{MARK} {comment.author}:\n{comment.body}"[:30000],
                                                                             "detailDescriptionFlag": bool(comment.public), "internalAnalysisFlag": not comment.public}), "the note")
    return True


def status_from(name: str) -> str:
    n = (name or "").lower()
    if any(w in n for w in ("closed", "resolved", "complete", "cancel")):
        return "resolved"
    return "open" if n in {"new", "new (email connector)", ""} else "in_progress"


def apply_inbound(db: Session, conn: Connector, payload: dict, transport=None) -> dict:
    """A callback names a ticket; read that ticket from ConnectWise (never trust the body) and mirror status and owner."""
    try:
        tid = str(int(payload.get("ID") or payload.get("id") or 0))
    except (TypeError, ValueError):
        return {"ignored": "no ticket id"}
    link = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id, ExternalLink.external_id == tid).first()
    if link is None:
        return {"ignored": "ticket is not linked to a ProofOS ticket"}
    ticket = db.get(Ticket, link.local_id)
    if ticket is None or ticket.org_id != conn.org_id:
        return {"ignored": "ticket not found"}
    with _client(conn, transport) as c:
        r = c.get(f"/service/tickets/{tid}")
        _fail(r, "the ticket read")
        remote = r.json()
    db.info["external_inbound"] = True
    changed = []
    status = status_from((remote.get("status") or {}).get("name", ""))
    if status != ticket.status and not (status == "resolved" and ticket.status in {"closed", "cancelled"}):
        ticket.status = status
        changed.append("status")
    owner = ((remote.get("owner") or {}).get("name") or "")[:255]
    if owner and owner != ticket.assignee:
        ticket.assignee = owner
        changed.append("assignee")
    link.synced_at = dt.datetime.now(dt.timezone.utc)
    return {"ticket_id": ticket.id, "changed": changed, "key": link.external_number}
