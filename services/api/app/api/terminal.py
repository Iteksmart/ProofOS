"""Interactive terminal: browser <-> server <-> agent relay with signed authorization and recording.

The browser connects to /v1/ws/terminal/{device_id}?session=<remote-session token>&token=<user JWT>.
The server signs a short-lived terminal envelope for that device and session, sends it to the agent
over its push channel, and relays keystrokes and output both ways. Every byte is hashed into a
running SHA-256 and kept (up to MAX_TRANSCRIPT) as the session recording; closing the session
stores the recording and emits a signed proof receipt with its hash.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import secrets

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.db import SessionLocal, get_db
from app.core.proof import emit
from app.core.security import decode_token, get_current_user, session_ok
from app.core.workspace import bind
from app.models.models import Device, Org, RemoteSession, User
from app.services import agent_jobs, push_bridge
from app.services.privileged import grant_is_live, terminal_approval

router = APIRouter()
TERMINAL_PURPOSE = "proofos.agent.terminal.v1"
MAX_TRANSCRIPT = 1_000_000
STAFF = {"admin", "manager", "engineer"}  # all need a second-person grant, see terminal_approval
GRANT_RECHECK_SECONDS = 5


class _Live:
    def __init__(self, browser: WebSocket, session_id: int, device_id: int) -> None:
        self.browser = browser
        self.session_id = session_id
        self.device_id = device_id
        self.digest = hashlib.sha256()
        self.chunks: list[str] = []
        self.size = 0
        self.bytes_in = 0
        self.bytes_out = 0
        self.exit_reason = ""
        self.done = asyncio.Event()

    def record(self, direction: str, data: str) -> None:
        line = json.dumps({"t": dt.datetime.now(dt.timezone.utc).isoformat(), "d": direction, "data": data}) + "\n"
        self.digest.update(line.encode())
        if self.size < MAX_TRANSCRIPT:
            self.chunks.append(line)
            self.size += len(line)


LIVE: dict[int, _Live] = {}
_LOOP: asyncio.AbstractEventLoop | None = None


def _from_bridge(payload: dict) -> None:
    msg, device_id = payload.get("msg") or {}, payload.get("device_id")
    if isinstance(device_id, int) and msg.get("session") in LIVE and _LOOP and not _LOOP.is_closed():
        asyncio.run_coroutine_threadsafe(from_agent(device_id, msg), _LOOP)


push_bridge.on("term", _from_bridge)


async def from_agent(device_id: int, msg: dict) -> None:
    """Called by the agent push-channel handler for term.* messages."""
    live = LIVE.get(msg.get("session")) if isinstance(msg.get("session"), int) else None
    if live is None:
        # The browser may be attached to another API process.
        push_bridge.publish("term", {"device_id": device_id, "msg": msg})
        return
    if live.device_id != device_id:
        return
    if msg.get("type") == "term.output" and isinstance(msg.get("data"), str):
        data = msg["data"][:65536]
        live.bytes_out += len(data.encode())
        live.record("out", data)
        try:
            await live.browser.send_text(json.dumps({"type": "output", "data": data}))
        except Exception:  # noqa: BLE001
            live.done.set()
    elif msg.get("type") == "term.exit":
        live.exit_reason = str(msg.get("reason") or "shell exited")[:200]
        try:
            await live.browser.send_text(json.dumps({"type": "exit", "reason": live.exit_reason}))
        except Exception:  # noqa: BLE001
            pass
        live.done.set()


def _authorize(token: str, session_token: str, device_id: int):
    with SessionLocal() as db:
        claims = decode_token(token)
        if claims.get("purpose"):
            raise PermissionError("not a sign-in token")
        user = db.query(User).filter(User.id == int(claims.get("sub", 0))).first() if str(claims.get("sub", "")).isdigit() \
            else db.query(User).filter(User.email == claims.get("sub")).first()
        if not session_ok(user, claims) or user.role not in STAFF:
            raise PermissionError("a live staff session is required")
        bind(db, user.org_id)
        if not user.totp_enabled and claims.get("auth_method", "password") == "password" and db.get(Org, user.org_id).require_mfa:
            raise PermissionError("multi-factor sign-in required")
        s = db.query(RemoteSession).filter(RemoteSession.token == session_token).first()
        if not s or s.device_id != device_id or s.kind != "console" or s.status != "active" or s.org_id != user.org_id:
            raise PermissionError("no active console session for this device")
        from app.services.plans import includes, org_plan

        if not includes(org_plan(db, s.org_id), "remote"):
            raise PermissionError("remote access needs the Professional plan")
        mode, grant = terminal_approval(db, s.org_id, user.id, device_id)
        return {"session_id": s.id, "org_id": s.org_id, "user_email": user.email, "user_id": user.id, "claims": claims,
                "approval": mode, "grant_id": grant.id if grant else None,
                "approver_id": grant.approver_id if grant else None}


def _finish(info: dict, live: _Live, started: dt.datetime) -> None:
    with SessionLocal() as db:
        bind(db, info["org_id"])
        s = db.get(RemoteSession, info["session_id"])
        if s is None:
            return
        s.status, s.ended_at = "ended", dt.datetime.now(dt.timezone.utc)
        s.transcript = "".join(live.chunks)
        s.transcript_sha256 = live.digest.hexdigest()
        s.bytes_in, s.bytes_out = live.bytes_in, live.bytes_out
        db.commit()
        emit(db, "remote.terminal.closed", {
            "session_id": s.id, "device_id": s.device_id, "transcript_sha256": s.transcript_sha256,
            "bytes_in": live.bytes_in, "bytes_out": live.bytes_out,
            "seconds": round((s.ended_at - started).total_seconds(), 1), "recording_truncated": live.size >= MAX_TRANSCRIPT,
            "reason": live.exit_reason or "closed by operator"},
            {"actor_id": info["user_email"], "actor_type": "user"}, {"org_id": s.org_id, "device_id": s.device_id},
            {"reason": "interactive terminal session recorded"})


@router.websocket("/v1/ws/terminal/{device_id}")
async def terminal_socket(ws: WebSocket, device_id: int):
    try:
        info = await asyncio.to_thread(_authorize, ws.query_params.get("token", ""), ws.query_params.get("session", ""), device_id)
    except Exception:  # noqa: BLE001 - any auth failure closes with policy violation
        await ws.close(code=1008)
        return
    await ws.accept()
    if not agent_jobs.hub.connected(device_id):
        await ws.send_text(json.dumps({"type": "exit", "reason": "the agent on this device is not connected (push channel offline)"}))
        await ws.close()
        return
    global _LOOP
    _LOOP = asyncio.get_running_loop()
    live = _Live(ws, info["session_id"], device_id)
    LIVE[info["session_id"]] = live
    started = dt.datetime.now(dt.timezone.utc)
    cols = int(ws.query_params.get("cols", "120") or 120)
    rows = int(ws.query_params.get("rows", "32") or 32)
    env = {"purpose": TERMINAL_PURPOSE, "device_id": device_id, "session_id": info["session_id"],
           "requested_by": info["user_email"], "cols": max(20, min(cols, 400)), "rows": max(5, min(rows, 200)),
           "issued_at": started.isoformat(), "expires_at": (started + dt.timedelta(seconds=60)).isoformat(),
           "nonce": secrets.token_hex(8)}
    agent_jobs.hub.notify(device_id, {"type": "term.open", "envelope": env, "signature": agent_jobs.sign(env)})
    with SessionLocal() as db:
        bind(db, info["org_id"])
        emit(db, "remote.terminal.opened", {"session_id": info["session_id"], "device_id": device_id,
             "approval": info["approval"], "grant_id": info["grant_id"], "approver_id": info["approver_id"]},
             {"actor_id": info["user_email"], "actor_type": "user"}, {"org_id": info["org_id"], "device_id": device_id},
             {"reason": "interactive terminal requested"})

    async def pump_browser():
        try:
            while not live.done.is_set():
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if msg.get("type") == "input" and isinstance(msg.get("data"), str):
                    data = msg["data"][:8192]
                    live.bytes_in += len(data.encode())
                    live.record("in", data)
                    agent_jobs.hub.notify(device_id, {"type": "term.input", "session": info["session_id"], "data": data})
                elif msg.get("type") == "resize":
                    agent_jobs.hub.notify(device_id, {"type": "term.resize", "session": info["session_id"],
                                                      "cols": int(msg.get("cols") or 120), "rows": int(msg.get("rows") or 32)})
                elif msg.get("type") == "close":
                    break
        except (WebSocketDisconnect, RuntimeError):
            pass
        live.done.set()

    def why_stop() -> str:
        with SessionLocal() as db:
            bind(db, info["org_id"])
            person = db.get(User, info["user_id"])
            if not session_ok(person, info["claims"]) or person.role not in STAFF:
                return "this person's access was ended"
            if info["grant_id"] and not grant_is_live(db, info["grant_id"]):
                return "access grant expired or was revoked"
        return ""

    async def watch_access():
        """Ending the person's access, or revoking or expiring the grant, ends the live session."""
        while not live.done.is_set():
            await asyncio.sleep(GRANT_RECHECK_SECONDS)
            if reason := await asyncio.to_thread(why_stop):
                live.exit_reason = reason
                try:
                    await ws.send_text(json.dumps({"type": "exit", "reason": live.exit_reason}))
                except Exception:  # noqa: BLE001
                    pass
                live.done.set()

    reader = asyncio.create_task(pump_browser())
    watcher = asyncio.create_task(watch_access())
    await live.done.wait()
    reader.cancel()
    watcher.cancel()
    agent_jobs.hub.notify(device_id, {"type": "term.close", "session": info["session_id"]})
    LIVE.pop(info["session_id"], None)
    await asyncio.to_thread(_finish, info, live, started)
    try:
        await ws.close()
    except Exception:  # noqa: BLE001
        pass


class RetentionIn(BaseModel):
    days: int


RETENTION_CHOICES = (0, 30, 90, 180, 365, 730)


@router.get("/v1/remote-recordings/retention")
def get_retention(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return {"days": db.get(Org, user.org_id).recording_retention_days}


@router.put("/v1/remote-recordings/retention")
def set_retention(payload: RetentionIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role != "admin":  # a shorter period deletes evidence
        raise HTTPException(status_code=403, detail="only an admin can change how long recordings are kept")
    if payload.days not in RETENTION_CHOICES:
        raise HTTPException(status_code=422, detail="choose 30, 90, 180, 365 or 730 days, or 0 to keep recordings")
    org = db.get(Org, user.org_id)
    before, org.recording_retention_days = org.recording_retention_days, payload.days
    db.commit()
    emit(db, "remote.recording.retention", {"days": payload.days, "previous_days": before},
         {"actor_id": user.email, "actor_type": "user"}, {"org_id": org.id}, {"reason": "recording retention policy"})
    return {"days": payload.days}


@router.get("/v1/remote/{sid}/recording")
def recording(sid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """The recorded transcript of an ended terminal session, with its integrity hash and receipt check."""
    if user.role not in {"admin", "manager", "auditor"}:
        raise HTTPException(status_code=403, detail="admin, manager or auditor only")
    s = db.query(RemoteSession).filter(RemoteSession.id == sid, RemoteSession.org_id == user.org_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="session not found")
    if not s.transcript_sha256:
        raise HTTPException(status_code=409, detail="no recording for this session")
    events = [json.loads(line) for line in (s.transcript or "").splitlines() if line.strip()]
    return {"session_id": s.id, "device_id": s.device_id, "status": s.status, "started_at": s.created_at, "ended_at": s.ended_at,
            "bytes_in": s.bytes_in, "bytes_out": s.bytes_out, "transcript_sha256": s.transcript_sha256,
            "recording_complete": hashlib.sha256((s.transcript or "").encode()).hexdigest() == s.transcript_sha256,
            "deleted": not s.transcript and bool(s.bytes_in or s.bytes_out),
            "events": events}
