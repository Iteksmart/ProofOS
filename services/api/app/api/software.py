"""Third-party app catalogue and staged rollouts."""
from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Device, Patch, Rollout
from app.services import app_catalog, plans, rollouts

router = APIRouter()


def _operator(user) -> None:
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


@router.get("/catalog")
def catalog(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return {"apps": app_catalog.coverage(db, user.org_id)}


class RolloutIn(BaseModel):
    name: str = Field(min_length=3, max_length=200)
    kind: Literal["app", "patch"]
    app_key: str | None = Field(default=None, max_length=40)
    action: Literal["install", "update", "uninstall"] = "update"
    patch_name: str | None = Field(default=None, max_length=255)
    reboot: Literal["never", "if_required", "always"] = "if_required"
    device_ids: list[int] = Field(min_length=1, max_length=5000)
    pilot_device_ids: list[int] = Field(default_factory=list, max_length=200)
    ring_percents: list[int] = Field(default_factory=lambda: [10, 50, 100], min_length=1, max_length=6)
    failure_threshold: float = Field(default=5.0, ge=0, le=100)
    soak_minutes: int = Field(default=60, ge=0, le=10080)
    start: bool = True

    @model_validator(mode="after")
    def _check(self):
        if self.kind == "app" and self.app_key not in app_catalog.CATALOG:
            raise ValueError("choose an app from the catalogue")
        if self.kind == "patch" and not self.patch_name:
            raise ValueError("patch_name is required for a patch rollout")
        if any(p < 1 or p > 100 for p in self.ring_percents) or self.ring_percents != sorted(self.ring_percents) or self.ring_percents[-1] != 100:
            raise ValueError("ring percentages must rise and end at 100, e.g. [10, 50, 100]")
        return self


def _own(db: Session, user, rollout_id: int) -> Rollout:
    r = db.query(Rollout).filter(Rollout.id == rollout_id, Rollout.org_id == user.org_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="rollout not found")
    return r


@router.get("/rollouts")
def list_rollouts(db: Session = Depends(get_db), user=Depends(get_current_user)):
    rows = db.query(Rollout).filter(Rollout.org_id == user.org_id).order_by(Rollout.id.desc()).limit(100).all()
    return [rollouts.out(db, r) for r in rows]


@router.post("/rollouts", status_code=201)
def create_rollout(payload: RolloutIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _operator(user)
    plans.require(db, user.org_id, "rollouts")
    ids = list(dict.fromkeys(payload.device_ids))
    devices = db.query(Device).filter(Device.org_id == user.org_id, Device.id.in_(ids)).all()
    if len(devices) != len(ids):
        raise HTTPException(status_code=404, detail="one or more endpoints are not in this organization")
    if payload.kind == "patch" and not db.query(Patch).filter(Patch.org_id == user.org_id, Patch.name == payload.patch_name,
                                                              Patch.device_id.in_(ids)).first():
        raise HTTPException(status_code=404, detail="none of these endpoints reports that patch")
    rings = rollouts.plan_rings(ids, payload.ring_percents, payload.pilot_device_ids)
    r = Rollout(org_id=user.org_id, name=payload.name, kind=payload.kind, app_key=payload.app_key or "", action=payload.action,
                patch_name=payload.patch_name or "", reboot=payload.reboot, rings=json.dumps(rings),
                ring_percents=json.dumps(payload.ring_percents), failure_threshold=payload.failure_threshold,
                soak_minutes=payload.soak_minutes, status="draft", created_by=user.id)
    db.add(r)
    db.flush()
    emit(db, "rollout.created", {"rollout_id": r.id, "kind": r.kind, "target": payload.app_key or payload.patch_name, "action": r.action,
         "rings": [len(x) for x in rings], "failure_threshold": r.failure_threshold, "soak_minutes": r.soak_minutes},
         actor_of(user), {"org_id": user.org_id}, {"reason": "staged rollout planned"})
    db.commit()
    if payload.start:
        rollouts.start_ring(db, r, 0, actor_of(user))
    return rollouts.out(db, r)


@router.get("/rollouts/{rollout_id}")
def get_rollout(rollout_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    r = _own(db, user, rollout_id)
    if r.status == "running":
        rollouts.advance(db, r, actor_of(user))  # cheap: only moves on when the ring is finished and soaked
    return rollouts.out(db, r)


@router.post("/rollouts/{rollout_id}/{action}")
def act(rollout_id: int, action: Literal["start", "promote", "pause", "resume", "cancel", "rollback"], db: Session = Depends(get_db), user=Depends(get_current_user)):
    _operator(user)
    r = _own(db, user, rollout_id)
    who = actor_of(user)
    if action == "start":
        if r.status != "draft":
            raise HTTPException(status_code=409, detail="rollout already started")
        rollouts.start_ring(db, r, 0, who)
    elif action == "promote":
        if r.status not in {"running", "paused"}:
            raise HTTPException(status_code=409, detail="only a running or paused rollout can be promoted")
        if not rollouts.ring_status(db, r, r.current_ring)["finished"]:
            raise HTTPException(status_code=409, detail="the current ring is still running")
        if r.status == "paused":
            r.status = "running"  # an operator accepts the failures and moves on; recorded as forced
        rollouts.advance(db, r, who, force=True)
    elif action == "pause":
        if r.status != "running":
            raise HTTPException(status_code=409, detail="rollout is not running")
        r.status, r.note = "paused", "Paused by an operator."
        emit(db, "rollout.paused", {"rollout_id": r.id, "by": "operator"}, who, {"org_id": r.org_id}, {"reason": "operator pause"})
        db.commit()
    elif action == "resume":
        if r.status != "paused":
            raise HTTPException(status_code=409, detail="rollout is not paused")
        r.status, r.note = "running", ""
        emit(db, "rollout.resumed", {"rollout_id": r.id}, who, {"org_id": r.org_id}, {"reason": "operator resume"})
        db.commit()
        rollouts.advance(db, r, who)
    elif action == "rollback":
        try:
            back = rollouts.rollback(db, r, {**who, "user_id": user.id})
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"rolled_back": rollouts.out(db, r), "rollback": rollouts.out(db, back)}
    else:
        if r.status in {"completed", "cancelled"}:
            raise HTTPException(status_code=409, detail=f"rollout already {r.status}")
        r.status, r.note = "cancelled", "Cancelled by an operator; rings not yet started will not run."
        emit(db, "rollout.cancelled", {"rollout_id": r.id}, who, {"org_id": r.org_id}, {"reason": "operator cancel"})
        db.commit()
    return rollouts.out(db, r)
