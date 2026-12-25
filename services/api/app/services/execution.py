"""Executes approved state-changing actions (remote commands, script runs)."""
from __future__ import annotations

import json
import hashlib
import time

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Approval, Device, Script, ScriptRun
from app.services import kill_switch


def queue_command(db: Session, org_id: int, device_id: int, body: str, who: dict, approval_id: int | None = None,
                  record: bool = True, script: Script | None = None) -> ScriptRun:
    """Queue an ad-hoc shell command for a device's agent (via the script queue)."""
    kill_switch.require_disengaged(db, org_id)
    dev = db.query(Device).filter(Device.id == device_id, Device.org_id == org_id).first()
    if not dev:
        raise HTTPException(status_code=404, detail="device not found in organization")
    if not dev.agent_exec_enabled:
        raise HTTPException(status_code=409, detail="remote execution is disabled for this endpoint")
    s = script
    if s is None:
        s = Script(org_id=org_id, name=f"adhoc-{int(time.time())}", body=body, version="1.0.0")
        db.add(s)
        db.flush()
    run = ScriptRun(org_id=org_id, device_id=device_id, script_id=s.id, status="pending")
    db.add(run)
    db.flush()
    if not record:  # the caller writes one proof record for the whole bulk action
        return run
    emit(
        db,
        "command.queued",
        {"device_id": device_id, "run_id": run.id, "body": body[:200], "approval_id": approval_id,
         "command_sha256": hashlib.sha256(body.encode()).hexdigest()},
        who,
        {"org_id": org_id, "device_id": device_id},
        {"reason": "remote command"},
    )
    return run


def execute_approval(db: Session, approval: Approval) -> dict:
    """Execute a pending approval's action. Assumes the approval is already committed."""
    kill_switch.require_disengaged(db, approval.org_id)
    payload = json.loads(approval.payload or "{}")
    who = {"actor_id": approval.decided_by or "approver", "actor_type": "user"}
    if approval.kind in {"command", "upgrade"}:
        run = queue_command(db, approval.org_id, payload.get("device_id"), payload.get("body", ""), who, approval_id=approval.id)
        if payload.get("autofix_id"):
            from app.models.models import AutoFix

            fix = db.get(AutoFix, payload["autofix_id"])
            if fix is not None and fix.org_id == approval.org_id and fix.approval_id == approval.id:
                fix.run_id = run.id
                db.commit()
        return {"run_id": run.id}
    if approval.kind == "script":
        device_id = payload.get("device_id")
        script_id = payload.get("script_id")
        if not db.query(Device).filter(Device.id == device_id, Device.org_id == approval.org_id).first():
            raise HTTPException(status_code=404, detail="device not found in organization")
        if not db.query(Script).filter(Script.id == script_id, Script.org_id == approval.org_id).first():
            raise HTTPException(status_code=404, detail="script not found in organization")
        run = ScriptRun(
            org_id=approval.org_id,
            device_id=device_id,
            script_id=script_id,
            status="pending",
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        emit(
            db,
            "script.queued",
            {"script_id": run.script_id, "run_id": run.id, "device_id": run.device_id},
            who,
            {"org_id": approval.org_id, "device_id": run.device_id},
            {"reason": "approved execution"},
        )
        return {"run_id": run.id}
    if approval.kind == "defence":
        from app.services import secrespond

        return secrespond.approved(db, approval)
    if approval.kind == "power":
        from app.services import power

        return power.approved(db, approval)
    if approval.kind == "recover":
        from app.services import recover

        return recover.approved(db, approval)
    return {"skipped": approval.kind}
