"""Nemotron auto-fix: settings and history."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import AutoFix
from app.services import autofix

router = APIRouter()


@router.get("")
def overview(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return autofix.overview(db, user.org_id)


@router.get("/report")
def report(days: int = 30, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return autofix.report(db, user.org_id, max(1, min(days, 365)))


@router.post("/{fix_id}/undo")
def undo(fix_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    fix = db.query(AutoFix).filter(AutoFix.id == fix_id, AutoFix.org_id == user.org_id).with_for_update().first()
    if fix is None:
        raise HTTPException(status_code=404, detail="fix not found in organization")
    try:
        run = autofix.undo(db, fix, actor_of(user))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"run_id": run.id}


class SettingsIn(BaseModel):
    enabled: bool
    playbooks: list[str] = Field(default_factory=list, max_length=20)


@router.put("/settings")
def save(payload: SettingsIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="admins only")
    unknown = [k for k in payload.playbooks if k not in autofix.PLAYBOOKS]
    if unknown:
        raise HTTPException(status_code=422, detail=f"unknown playbooks: {', '.join(unknown)}")
    s = autofix.settings_for(db, user.org_id)
    s.enabled = payload.enabled
    s.playbooks = json.dumps(sorted(set(payload.playbooks)))
    s.updated_by = user.email
    db.commit()
    emit(db, "autofix.settings", {"enabled": s.enabled, "playbooks": json.loads(s.playbooks)}, actor_of(user), {"org_id": user.org_id},
         {"reason": "auto-fix settings changed"})
    return autofix.overview(db, user.org_id)
