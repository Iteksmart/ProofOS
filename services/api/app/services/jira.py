"""Jira Cloud: ProofOS tickets mirrored as issues (REST API v3), and issue changes back.

Outbound: a ticket is created/updated as an issue in the configured project; resolving it moves the
issue to a "done" status through an available transition; replies and notes become comments.
Inbound: a Jira webhook sends issue updates and new comments. "[ProofOS]" markers stop loops.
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
_SITE = re.compile(r"^https://[A-Za-z0-9\-]+\.atlassian\.net/?$")
CATEGORY_TO_STATUS = {"new": "open", "indeterminate": "in_progress", "done": "resolved"}


def valid_site(url: str) -> bool:
    return bool(_SITE.match(url or ""))


def adf(text: str) -> dict:
    """Plain text as Atlassian Document Format (one paragraph per line)."""
    paras = [{"type": "paragraph", "content": [{"type": "text", "text": line}]} if line else {"type": "paragraph", "content": []}
             for line in (text or " ").splitlines()]
    return {"type": "doc", "version": 1, "content": paras or [{"type": "paragraph", "content": []}]}


def adf_text(node) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if node.get("type") == "text":
            return node.get("text", "")
        sep = "\n" if node.get("type") in {"doc"} else ""
        return sep.join(adf_text(c) for c in node.get("content", []))
    return ""


def _client(conn: Connector, transport=None) -> httpx.Client:
    cfg = json.loads(conn.config or "{}")
    secret = json.loads(vault.decrypt(conn.secret_enc))
    return httpx.Client(base_url=cfg["site_url"].rstrip("/"), auth=(cfg["email"], secret["api_token"]), timeout=20, transport=transport,
                        headers={"Accept": "application/json", "Content-Type": "application/json"})


def test_connection(conn: Connector, transport=None) -> str:
    cfg = json.loads(conn.config)
    with _client(conn, transport) as c:
        r = c.get(f"/rest/api/3/project/{cfg['project_key']}")
    if r.status_code == 401:
        raise RuntimeError("Jira rejected the email or API token (401).")
    if r.status_code == 404:
        raise RuntimeError(f"Project {cfg['project_key']} was not found, or the account cannot see it.")
    r.raise_for_status()
    return f"Connected to project {r.json().get('name', cfg['project_key'])}."


def _fields(ticket: Ticket, cfg: dict, new: bool) -> dict:
    fields = {"summary": ticket.title[:250],
              "description": adf(f"{ticket.body or ''}\n\n{MARK} Ticket #{ticket.id}, priority {ticket.priority}. Every action on it is signed in ProofOS.")}
    if new:
        fields.update(project={"key": cfg["project_key"]}, issuetype={"name": cfg.get("issue_type") or "Task"},
                      labels=["proofos", f"proofos-{ticket.priority}"])
    return fields


def _move_to(c: httpx.Client, key: str, category: str) -> bool:
    transitions = c.get(f"/rest/api/3/issue/{key}/transitions").json().get("transitions", [])
    match = next((t for t in transitions if ((t.get("to") or {}).get("statusCategory") or {}).get("key") == category), None)
    if match:
        c.post(f"/rest/api/3/issue/{key}/transitions", json={"transition": {"id": match["id"]}}).raise_for_status()
    return bool(match)


def push_ticket(db: Session, conn: Connector, ticket: Ticket, transport=None) -> ExternalLink:
    cfg = json.loads(conn.config)
    link = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id, ExternalLink.local_kind == "ticket",
                                         ExternalLink.local_id == ticket.id).first()
    with _client(conn, transport) as c:
        if link:
            c.put(f"/rest/api/3/issue/{link.external_number}", json={"fields": _fields(ticket, cfg, False)}).raise_for_status()
        else:
            r = c.post("/rest/api/3/issue", json={"fields": _fields(ticket, cfg, True)})
            if r.status_code == 400:
                raise RuntimeError(f"Jira refused the issue: {json.dumps(r.json().get('errors') or r.json())[:300]}")
            r.raise_for_status()
            link = ExternalLink(org_id=ticket.org_id, connector_id=conn.id, local_kind="ticket", local_id=ticket.id,
                                external_id=str(r.json()["id"]), external_number=r.json()["key"])
            db.add(link)
        if ticket.status in {"resolved", "closed", "cancelled"}:
            _move_to(c, link.external_number, "done")
    link.synced_at = dt.datetime.now(dt.timezone.utc)
    return link


def push_comment(db: Session, conn: Connector, comment: TicketComment, transport=None) -> bool:
    link = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id, ExternalLink.local_kind == "ticket",
                                         ExternalLink.local_id == comment.ticket_id).first()
    if not link or comment.author == "Jira" or comment.body.startswith(MARK):
        return False
    kind = "Reply to customer" if comment.public else "Internal note"
    with _client(conn, transport) as c:
        c.post(f"/rest/api/3/issue/{link.external_number}/comment",
               json={"body": adf(f"{MARK} {kind} from {comment.author}:\n{comment.body}")}).raise_for_status()
    return True


def apply_inbound(db: Session, conn: Connector, payload: dict) -> dict:
    issue = payload.get("issue") or {}
    key, iid = str(issue.get("key") or ""), str(issue.get("id") or "")
    link = db.query(ExternalLink).filter(ExternalLink.connector_id == conn.id,
                                         (ExternalLink.external_number == key) | (ExternalLink.external_id == iid)).first() if (key or iid) else None
    if link is None:
        return {"ignored": "issue is not linked to a ProofOS ticket"}
    ticket = db.get(Ticket, link.local_id)
    if ticket is None or ticket.org_id != conn.org_id:
        return {"ignored": "ticket not found"}
    db.info["external_inbound"] = True
    changed = []
    fields = issue.get("fields") or {}
    category = ((fields.get("status") or {}).get("statusCategory") or {}).get("key")
    status = CATEGORY_TO_STATUS.get(category or "")
    if status and status != ticket.status and not (status == "resolved" and ticket.status in {"closed", "cancelled"}):
        ticket.status = status
        changed.append("status")
    assignee = ((fields.get("assignee") or {}).get("displayName") or "")[:255]
    if assignee and assignee != ticket.assignee:
        ticket.assignee = assignee
        changed.append("assignee")
    comment = payload.get("comment") or {}
    if comment and str(payload.get("webhookEvent", "")).startswith("comment_created"):
        text = adf_text(comment.get("body")).strip()
        if text and MARK not in text:
            author = ((comment.get("author") or {}).get("displayName") or "Jira")[:200]
            db.add(TicketComment(ticket_id=ticket.id, org_id=ticket.org_id, author="Jira", body=f"{author}: {text}"[:20000], public=False))
            changed.append("comment")
    link.synced_at = dt.datetime.now(dt.timezone.utc)
    return {"ticket_id": ticket.id, "changed": changed, "key": link.external_number}
