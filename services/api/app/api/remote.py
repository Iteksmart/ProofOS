from __future__ import annotations

import secrets as _secrets
from urllib.parse import quote
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Device, RemoteSession, Ticket, TicketComment
from app.schemas.schemas import RemoteSessionIn, RemoteSessionOut
from app.services.execution import queue_command
from app.services import meshcentral
from app.services.privileged import terminal_approval

settings = get_settings()
router = APIRouter()


def _scope(user, org_id: int) -> None:
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")


@router.get("", response_model=list[RemoteSessionOut])
def list_sessions(org_id: int, status: str | None = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, org_id)
    q = db.query(RemoteSession).filter(RemoteSession.org_id == org_id)
    if status:
        q = q.filter(RemoteSession.status == status)
    return q.order_by(RemoteSession.created_at.desc()).all()


@router.post("/devices/{device_id}/remote-session", status_code=201)
def open_session(device_id: int, payload: RemoteSessionIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    dev = db.query(Device).filter(Device.id == device_id).first()
    if not dev:
        raise HTTPException(status_code=404, detail="device not found")
    _scope(user, dev.org_id)
    if user.role not in {"admin", "manager", "engineer"}:
        raise HTTPException(status_code=403, detail="staff only for remote sessions")
    # Terminal and desktop need the same time-limited grant from a second admin or manager.
    approval, grant = terminal_approval(db, dev.org_id, user.id, device_id)
    if payload.ticket_id is not None:
        ticket = db.get(Ticket, payload.ticket_id)
        if not ticket or ticket.org_id != dev.org_id:
            raise HTTPException(status_code=404, detail="ticket not found")
        if ticket.device_id != dev.id:
            raise HTTPException(status_code=409, detail="That ticket is about a different computer.")
    share_url = None
    token = _secrets.token_urlsafe(24)
    if payload.provider == "meshcentral" and payload.kind in meshcentral.PROTOCOLS and meshcentral.configured():
        if not meshcentral.allowed(dev.org_id):
            raise HTTPException(status_code=403, detail="Remote desktop is not switched on for this workspace yet.")
        if not dev.remote_node_id:
            raise HTTPException(status_code=409, detail="Link this computer to its remote desktop agent first.")
        try:
            share_url, share_id = meshcentral.create_link(dev.remote_node_id, payload.kind, f"ProofOS user {user.id}")
        except meshcentral.MeshError as exc:
            raise HTTPException(status_code=502, detail=f"Could not start the session: {exc}") from exc
        token = f"share:{share_id}"
    elif payload.kind == "files":
        raise HTTPException(status_code=409, detail="File transfer needs remote desktop to be set up on this server.")
    s = RemoteSession(org_id=dev.org_id, device_id=device_id, kind=payload.kind, provider=payload.provider, token=token,
                      ticket_id=payload.ticket_id, opened_by=user.email,
                      approval=f"approved by a second person (grant {grant.id})" if grant else "no second admin or manager in this workspace to approve")
    db.add(s)
    db.commit()
    db.refresh(s)

    ws_url = f"/v1/ws/terminal/{device_id}?session={token}" if s.kind == "console" else None
    connect_url = None
    note = None

    if share_url:
        connect_url = share_url
        note = f"Opens in a new tab. The link works for this computer only and stops after {meshcentral.MINUTES} minutes or when you end the session."
    elif s.kind == "kvm":
        if s.provider == "meshcentral":
            if settings.meshcentral_url:
                base = settings.meshcentral_url.rstrip("/")
                if dev.remote_node_id:
                    # viewmode=11 is MeshCentral's remote desktop; hide=31 removes its own chrome inside the frame.
                    connect_url = f"{base}/?viewmode=11&hide=31&gotonode={quote(dev.remote_node_id, safe='')}"
                    note = "Desktop sessions are recorded by MeshCentral (meshcentral-recordings volume)."
                else:
                    connect_url = f"{base}/"
                    note = "Link this device to its MeshCentral node (device page → Remote desktop) to open its desktop directly."
            else:
                note = "MeshCentral not configured — set MESHCENTRAL_URL."
        elif s.provider == "vnc":
            is_windows = (dev.os or "").lower().startswith("windows")
            if is_windows:
                note = "Windows: use RDP (mstsc) or configure MeshCentral for screen KVM."
            else:
                cmd = f"nohup x11vnc -forever -shared -rfbport {settings.vnc_port} -passwd {token} >/dev/null 2>&1 &"
                queue_command(db, dev.org_id, device_id, cmd, actor_of(user))
                connect_url = f"vnc://{dev.ip or 'host'}:{settings.vnc_port}"
                note = "x11vnc launch queued on the agent; connect with a VNC client."
        else:
            note = "Provider unsupported for kvm; use meshcentral or vnc."

    emit(db, "remote.session.opened", {"session_id": s.id, "device_id": device_id, "kind": s.kind, "provider": s.provider,
        "approval": approval, "grant_id": grant.id if grant else None}, actor_of(user), {"org_id": dev.org_id, "device_id": device_id}, {"reason": "remote control"})
    return {
        "session_id": s.id,
        "device_id": device_id,
        "kind": s.kind,
        "provider": s.provider,
        "token": None if share_url else token,
        "new_tab": bool(share_url),
        "ws_url": ws_url,
        "connect_url": connect_url,
        "note": note,
    }


class NodeIn(BaseModel):
    remote_node_id: str = Field(default="", max_length=200, pattern=r"^$|^node/[A-Za-z0-9@$._/-]+$")


@router.put("/devices/{device_id}/node")
def link_node(device_id: int, payload: NodeIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Link a ProofOS device to its MeshCentral node id (shown in MeshCentral as node//...)."""
    dev = db.query(Device).filter(Device.id == device_id, Device.org_id == user.org_id).first()
    if not dev:
        raise HTTPException(status_code=404, detail="device not found")
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    dev.remote_node_id = payload.remote_node_id
    db.commit()
    emit(db, "remote.node.linked", {"device_id": dev.id, "remote_node_id": dev.remote_node_id}, actor_of(user),
         {"org_id": dev.org_id, "device_id": dev.id}, {"reason": "link device to remote desktop node"})
    return {"device_id": dev.id, "remote_node_id": dev.remote_node_id}


class EndIn(BaseModel):
    summary: str = Field(default="", max_length=4000)


def _ticket_summary(s: RemoteSession, dev: Device | None, ended_by: str, summary: str) -> str:
    def stamp(value: datetime | None) -> str:
        return value.strftime("%Y-%m-%d %H:%M UTC") if value else "unknown"

    start = s.created_at.replace(tzinfo=timezone.utc) if s.created_at and s.created_at.tzinfo is None else s.created_at
    seconds = int((s.ended_at - start).total_seconds()) if start else 0
    length = f"{seconds} seconds" if seconds < 60 else f"{round(seconds / 60)} min"
    what = {"kvm": "screen", "files": "file transfer"}.get(s.kind, s.kind)
    lines = [f"Remote support ({what}) on {dev.hostname if dev else f'computer {s.device_id}'}",
             f"Technician: {s.opened_by or ended_by}", f"Authorization: {s.approval or 'see the activity record'}",
             f"Started {stamp(start)}, ended {stamp(s.ended_at)} ({length})", f"Ended by: {ended_by}"]
    if summary.strip():
        lines += ["", "What was done:", summary.strip()]
    return "\n".join(lines)


@router.post("/{sid}/end")
def end_session(sid: int, payload: EndIn | None = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    s = db.query(RemoteSession).filter(RemoteSession.id == sid).first()
    if not s:
        raise HTTPException(status_code=404, detail="session not found")
    _scope(user, s.org_id)
    if s.status != "active":
        raise HTTPException(status_code=409, detail=f"already {s.status}")
    if (s.token or "").startswith("share:"):
        dev = db.get(Device, s.device_id)
        try:
            meshcentral.revoke_link(dev.remote_node_id if dev else "", s.token.removeprefix("share:"))
        except meshcentral.MeshError as exc:
            raise HTTPException(status_code=502, detail=f"The session link could not be switched off: {exc}. Try again.") from exc
    s.status = "ended"
    s.ended_at = datetime.now(timezone.utc)
    if s.ticket_id is not None:
        ticket = db.get(Ticket, s.ticket_id)
        if ticket and ticket.org_id == s.org_id:
            db.add(TicketComment(ticket_id=ticket.id, org_id=s.org_id, author=user.email, public=False,
                                 body=_ticket_summary(s, db.get(Device, s.device_id), user.email, payload.summary if payload else "")))
    db.commit()
    db.refresh(s)
    emit(db, "remote.session.ended", {"session_id": s.id, "device_id": s.device_id}, actor_of(user), {"org_id": s.org_id}, {"reason": "remote control end"})
    return {"session_id": s.id, "status": s.status}
