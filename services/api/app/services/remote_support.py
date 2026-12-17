"""Ending remote support sessions: by a person, when their approval is revoked or runs out, or when the link's time is up.

Removing a MeshCentral guest link disconnects a technician who is already connected, so ending the link ends the access.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Device, RemoteSession, ScriptRun, Ticket, TicketComment
from app.services import meshcentral
from app.services.privileged import grant_is_live, utc

log = logging.getLogger("proofos")
_SYSTEM = {"actor_id": "remote-support", "actor_type": "system"}


def checksums_of(db: Session, s: RemoteSession) -> list[dict]:
    out = []
    for item in json.loads(s.checksums or "[]"):
        run = db.get(ScriptRun, item["run_id"])
        status, digest = "waiting", None
        if run and run.status not in ("pending", "running", "cancelling"):
            found = re.search(r"\b[0-9a-fA-F]{64}\b", run.output or "") if run.exit_code == 0 else None
            status, digest = ("done", found.group(0).lower()) if found else ("failed", None)
        out.append({"path": item["path"], "status": status, "sha256": digest})
    return out


def _summary(db: Session, s: RemoteSession, ended_by: str, summary: str) -> str:
    def stamp(value: dt.datetime | None) -> str:
        return utc(value).strftime("%Y-%m-%d %H:%M UTC") if value else "unknown"

    dev = db.get(Device, s.device_id)
    seconds = int((utc(s.ended_at) - utc(s.created_at)).total_seconds()) if s.created_at else 0
    length = f"{seconds} seconds" if seconds < 60 else f"{round(seconds / 60)} min"
    what = {"kvm": "screen", "files": "file transfer"}.get(s.kind, s.kind)
    lines = [f"Remote support ({what}) on {dev.hostname if dev else f'computer {s.device_id}'}",
             f"Technician: {s.opened_by or ended_by}", f"Authorization: {s.approval or 'see the activity record'}",
             f"Started {stamp(s.created_at)}, ended {stamp(s.ended_at)} ({length})", f"Ended by: {ended_by}"]
    for c in checksums_of(db, s):
        result = c["sha256"] or ("not reported yet" if c["status"] == "waiting" else "could not be read")
        lines.append(f"SHA-256 of {c['path']}: {result}")
    if summary.strip():
        lines += ["", "What was done:", summary.strip()]
    return "\n".join(lines)


def end(db: Session, s: RemoteSession, who: dict, ended_by: str, reason: str, summary: str = "") -> None:
    """Switch off the link, then record the end. Raises MeshError (and changes nothing) if the link cannot be removed."""
    if (s.token or "").startswith("share:"):
        dev = db.get(Device, s.device_id)
        meshcentral.revoke_link(dev.remote_node_id if dev else "", s.token.removeprefix("share:"))
    s.status = "ended"
    s.ended_at = dt.datetime.now(dt.timezone.utc)
    if s.ticket_id is not None:
        ticket = db.get(Ticket, s.ticket_id)
        if ticket and ticket.org_id == s.org_id:
            db.add(TicketComment(ticket_id=ticket.id, org_id=s.org_id, author=ended_by, public=False, body=_summary(db, s, ended_by, summary)))
    db.commit()
    emit(db, "remote.session.ended", {"session_id": s.id, "device_id": s.device_id, "grant_id": s.grant_id,
         "files": checksums_of(db, s)}, who, {"org_id": s.org_id}, {"reason": reason})


def close_stale(db: Session, grant_id: int | None = None) -> int:
    """End link sessions whose time is up or whose approval is no longer live. A link that cannot be removed is retried next sweep."""
    q = db.query(RemoteSession).filter(RemoteSession.status == "active", RemoteSession.token.like("share:%"))
    if grant_id is not None:
        q = q.filter(RemoteSession.grant_id == grant_id)
    now, closed = dt.datetime.now(dt.timezone.utc), 0
    for s in q.limit(500).all():
        if s.grant_id is not None and not grant_is_live(db, s.grant_id):
            reason = "the approval was revoked or expired"
        elif s.expires_at is not None and utc(s.expires_at) <= now:
            reason = "the session time limit was reached"
        else:
            continue
        try:
            end(db, s, _SYSTEM, f"ProofOS ({reason})", reason)
            closed += 1
        except meshcentral.MeshError as exc:
            db.rollback()
            log.warning("remote session %s is over but its link could not be removed yet: %s", s.id, exc)
    return closed
