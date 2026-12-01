"""Plans: the public price list, the workspace's current plan and usage, and plan changes."""
from __future__ import annotations

import os
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Device, Org
from app.services import plans

router = APIRouter()
PlanKey = Literal["community", "essentials", "professional", "assured"]


def _platform_admin(user) -> bool:
    """Who may change a workspace's plan: the operators named in PROOFOS_PLATFORM_ADMINS (comma-separated emails)."""
    allowed = {e.strip().lower() for e in os.getenv("PROOFOS_PLATFORM_ADMINS", "").split(",") if e.strip()}
    return user.email.lower() in allowed


@router.get("/catalogue")
def catalogue():
    """Public price list."""
    return plans.catalogue()


@router.get("/quote")
def quote(plan: PlanKey, endpoints: int = Query(ge=0, le=1_000_000), annual: bool = False):
    return plans.quote(plan, endpoints, annual)


@router.get("/current")
def current(db: Session = Depends(get_db), user=Depends(get_current_user)):
    plan = plans.org_plan(db, user.org_id)
    endpoints = db.query(Device).filter(Device.org_id == user.org_id).count()
    info = plans.PLANS[plan]
    return {"plan": plan, "name": info["name"], "endpoints": endpoints, "endpoint_limit": info["endpoint_limit"],
            "quote": plans.quote(plan, endpoints), "can_change": _platform_admin(user),
            "features": {f: plans.includes(plan, f) for f in plans.FEATURES}}


class PlanChange(BaseModel):
    plan: PlanKey
    reason: str = Field(min_length=3, max_length=300)


@router.put("/current")
def change(payload: PlanChange, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if not _platform_admin(user):
        raise HTTPException(status_code=403, detail="Plan changes are made by iTechSmart after billing is set up. Use Request upgrade.")
    org = db.get(Org, user.org_id)
    before = org.plan
    org.plan = payload.plan
    db.commit()
    emit(db, "plan.changed", {"from": before, "to": payload.plan}, actor_of(user), {"org_id": org.id}, {"reason": payload.reason})
    return current(db, user)


class UpgradeRequest(BaseModel):
    plan: PlanKey
    note: str = Field(default="", max_length=1000)


@router.post("/upgrade-request", status_code=202)
def request_upgrade(payload: UpgradeRequest, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Records the request in the proof ledger and opens a ticket so it is followed up."""
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin or manager only")
    from app.models.models import Ticket

    endpoints = db.query(Device).filter(Device.org_id == user.org_id).count()
    q = plans.quote(payload.plan, endpoints)
    t = Ticket(org_id=user.org_id, title=f"Plan upgrade request: {plans.PLANS[payload.plan]['name']}",
               body=f"{user.email} asked to move to {plans.PLANS[payload.plan]['name']} for {endpoints} endpoints "
                    f"(estimated ${q['monthly']:.2f}/month).\n\n{payload.note}".strip(), priority="normal")
    db.add(t)
    db.commit()
    emit(db, "plan.upgrade_requested", {"plan": payload.plan, "endpoints": endpoints, "ticket_id": t.id, "monthly": q["monthly"]},
         actor_of(user), {"org_id": user.org_id}, {"reason": "customer requested plan change"})
    return {"ticket_id": t.id, "quote": q, "detail": "Request recorded. iTechSmart will contact you to set up billing."}
