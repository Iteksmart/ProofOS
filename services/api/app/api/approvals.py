from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Alert, Approval, Customer, Device, ProofRecord, Script, ScriptRun, Ticket
from app.services import ai_autonomy, script_check
from app.schemas.schemas import ApprovalOut
from app.services.execution import execute_approval

router = APIRouter()


def _scope(user, org_id: int) -> None:
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")


def _require_admin(user) -> None:
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


@router.get("", response_model=list[ApprovalOut])
def list_approvals(
    org_id: int,
    status: str | None = None,
    limit: int = Query(100, le=500),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    _scope(user, org_id)
    q = db.query(Approval).filter(Approval.org_id == org_id)
    if status:
        q = q.filter(Approval.status == status)
    return q.order_by(Approval.created_at.desc()).limit(limit).all()


@router.get("/{aid}/details")
def details(aid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """What this approval would touch, and once decided, the receipt: who decided, what ran, how it ended."""
    a = db.query(Approval).filter(Approval.id == aid, Approval.org_id == user.org_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="approval not found")
    try:
        payload = json.loads(a.payload or "{}")
    except ValueError:
        payload = {}
    device_id = payload.get("device_id") or (a.target_id if a.target_type == "device" else None)
    device = db.query(Device).filter(Device.id == device_id, Device.org_id == user.org_id).first() if device_id else None
    body = payload.get("body") or ""
    if a.kind == "script" and payload.get("script_id"):
        script = db.query(Script).filter(Script.id == payload["script_id"], Script.org_id == user.org_id).first()
        body = script.body if script else ""
    blast = None
    if device is not None:
        customer = db.query(Customer).filter(Customer.id == device.customer_id, Customer.org_id == user.org_id).first() if device.customer_id else None
        blast = {"endpoints": 1, "hostname": device.hostname, "os": device.os, "device_type": device.device_type,
                 "client": customer.name if customer else None, "ai_autonomy": ai_autonomy.for_device(db, device),
                 "open_alerts": db.query(Alert).filter(Alert.org_id == user.org_id, Alert.device_id == device.id, Alert.acked.is_(False)).count(),
                 "open_tickets": db.query(Ticket).filter(Ticket.org_id == user.org_id, Ticket.device_id == device.id, Ticket.status.notin_(["closed", "resolved", "cancelled"])).count()}
    runs, records = [], []
    if a.status != "pending":
        for rec in (db.query(ProofRecord).filter(ProofRecord.org_id == user.org_id, ProofRecord.what.in_(["approval.approved", "approval.denied", "command.queued", "script.queued"]))
                    .order_by(ProofRecord.created_at.desc()).limit(2000)):
            signed = json.loads(base64.urlsafe_b64decode(rec.canonical_bytes + "=="))["payload"]
            mine = (rec.what.startswith("approval.") and signed.get("id") == a.id) or (rec.what == "command.queued" and signed.get("approval_id") == a.id)
            if mine:
                records.append({"id": rec.id, "what": rec.what, "at": rec.created_at, "digest": rec.payload_digest})
                run_id = (signed.get("result") or {}).get("run_id") or signed.get("run_id")
                run = db.query(ScriptRun).filter(ScriptRun.id == run_id, ScriptRun.org_id == user.org_id).first() if run_id else None
                if run is not None and all(r["id"] != run.id for r in runs):
                    runs.append({"id": run.id, "status": run.status, "exit_code": run.exit_code, "completed_at": run.completed_at})
    return {"id": a.id, "status": a.status, "description": a.description, "requested_by": a.requester_kind, "created_at": a.created_at,
            "decided_by": a.decided_by, "decided_at": a.decided_at, "command": body[:8000],
            "command_sha256": hashlib.sha256(body.encode()).hexdigest() if body else "",
            "check": script_check.check(body) if body else None, "blast_radius": blast, "runs": runs, "proof": records}


@router.post("/{aid}/approve")
def approve(aid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    a = db.query(Approval).filter(Approval.id == aid).with_for_update().first()
    if not a:
        raise HTTPException(status_code=404, detail="approval not found")
    _scope(user, a.org_id)
    _require_admin(user)
    if a.status != "pending":
        raise HTTPException(status_code=409, detail=f"already {a.status}")
    a.status = "approved"
    a.decided_by = user.email
    a.decided_at = datetime.now(timezone.utc)
    result = execute_approval(db, a)
    emit(
        db,
        "approval.approved",
        {"id": a.id, "kind": a.kind, "result": result},
        actor_of(user),
        {"org_id": a.org_id},
        {"reason": "human approval"},
    )
    return {"id": a.id, "status": a.status, "result": result}


@router.post("/{aid}/deny")
def deny(aid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    a = db.query(Approval).filter(Approval.id == aid).first()
    if not a:
        raise HTTPException(status_code=404, detail="approval not found")
    _scope(user, a.org_id)
    _require_admin(user)
    if a.status != "pending":
        raise HTTPException(status_code=409, detail=f"already {a.status}")
    a.status = "denied"
    a.decided_by = user.email
    a.decided_at = datetime.now(timezone.utc)
    db.commit()
    if a.kind == "power":
        from app.services import power

        power.denied(db, a)
    if a.kind == "defence":
        from app.services import secrespond

        secrespond.denied(db, a)
    if a.kind == "recover":
        from app.services import recover

        recover.denied(db, a)
    db.refresh(a)
    emit(
        db,
        "approval.denied",
        {"id": a.id, "kind": a.kind},
        actor_of(user),
        {"org_id": a.org_id},
        {"reason": "human denial"},
    )
    return {"id": a.id, "status": a.status}
