"""Storage management: volumes across the fleet, largest folders, and fixed cleanup actions."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import actor_of, get_current_user
from app.models.models import Device, ScriptRun
from app.services import storage
from app.services.execution import queue_command

router = APIRouter()
SAFE_PATH = re.compile(r"^[A-Za-z]:\\[^\"`$;|&<>\r\n]{0,500}$|^/[^\"`$;|&<>\r\n']{0,500}$")


def _device(db: Session, user, device_id: int) -> Device:
    d = db.query(Device).filter(Device.id == device_id, Device.org_id == user.org_id).first()
    if d is None:
        raise HTTPException(status_code=404, detail="device not found")
    if not d.agent_version:
        raise HTTPException(status_code=409, detail="this endpoint has no agent")
    return d


@router.get("")
def overview(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return storage.fleet(db, user.org_id)


class FoldersIn(BaseModel):
    path: str = Field(min_length=1, max_length=500)


@router.post("/devices/{device_id}/largest-folders", status_code=202)
def largest_folders(device_id: int, payload: FoldersIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Measure the 20 largest folders under a path. Read-only; the command is fixed, only the path varies."""
    dev = _device(db, user, device_id)
    path = payload.path.strip()
    if not SAFE_PATH.fullmatch(path):
        raise HTTPException(status_code=422, detail="give an absolute folder path such as C:\\ or /var")
    run = queue_command(db, user.org_id, dev.id, storage.largest_folders_command(dev.os, path), actor_of(user))
    return {"run_id": run.id}


@router.get("/runs/{run_id}")
def folder_result(run_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    run = db.query(ScriptRun).filter(ScriptRun.id == run_id, ScriptRun.org_id == user.org_id).first()
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    freed = next((int(x.split("|")[1]) for x in (run.output or "").splitlines() if x.startswith("FREED|") and x.split("|")[1].lstrip("-").isdigit()), None)
    return {"status": run.status, "exit_code": run.exit_code, "folders": storage.parse_folders(run.output or ""), "freed_bytes": freed}


@router.get("/devices/{device_id}/cleanups")
def cleanups(device_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    dev = _device(db, user, device_id)
    return {"options": [{"key": k, "label": v[0]} for k, v in storage.cleanup_options(dev.os).items()]}


class CleanupIn(BaseModel):
    action: str = Field(pattern="^[a-z_]{2,30}$")


@router.post("/devices/{device_id}/cleanup", status_code=202)
def cleanup(device_id: int, payload: CleanupIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Run one fixed cleanup (admins and managers). Signed, recorded, and it reports the space it freed."""
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    dev = _device(db, user, device_id)
    options = storage.cleanup_options(dev.os)
    if payload.action not in options:
        raise HTTPException(status_code=422, detail="that cleanup is not available for this operating system")
    run = queue_command(db, user.org_id, dev.id, options[payload.action][1], actor_of(user))
    return {"run_id": run.id, "action": options[payload.action][0]}
