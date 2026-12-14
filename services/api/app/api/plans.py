"""Plans: the public price list, the workspace's current plan and usage, and plan changes."""
from __future__ import annotations

import os
from typing import Literal

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Device, Org
from app.core.config import get_settings
from app.services import licensing, plans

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
    org = db.get(Org, user.org_id)
    endpoints = db.query(Device).filter(Device.org_id == user.org_id).count()
    info = plans.PLANS[plan]
    return {"plan": plan, "name": info["name"], "endpoints": endpoints, "endpoint_limit": plans.endpoint_limit(db, user.org_id),
            "quote": plans.quote(plan, endpoints), "can_change": _platform_admin(user),
            "can_pay": licensing.stripe_configured() and user.role in {"admin", "manager"},
            "kind": org.kind,
            "trial": {"active": plans.trial_active(org), "ends_at": org.trial_ends_at, "days": plans.TRIAL_DAYS,
                      "available": org.kind == "business" and org.trial_ends_at is None and user.role == "admin" and plans.ORDER.index(plan) < plans.ORDER.index(plans.TRIAL_PLAN)},
            "billing_status": org.billing_status or None, "license_key": org.license_key or None,
            "license_expires_at": org.license_expires_at,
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


@router.post("/trial")
def start_trial(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Professional free for 14 days, once per workspace, no card."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="only an admin can start the trial")
    org = db.query(Org).filter(Org.id == user.org_id).with_for_update().first()
    if org.kind == "home":
        raise HTTPException(status_code=409, detail="the Professional trial is for business workspaces")
    if org.trial_ends_at is not None:
        raise HTTPException(status_code=409, detail="this workspace has already used its trial")
    if plans.ORDER.index(plans.org_plan(db, org.id)) >= plans.ORDER.index(plans.TRIAL_PLAN):
        raise HTTPException(status_code=409, detail="your plan already includes Professional")
    org.trial_ends_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=plans.TRIAL_DAYS)
    db.commit()
    emit(db, "plan.trial.started", {"plan": plans.TRIAL_PLAN, "days": plans.TRIAL_DAYS}, actor_of(user), {"org_id": org.id}, {"reason": "self-serve trial"})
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


class LicenseIn(BaseModel):
    token: str = Field(min_length=20, max_length=4000)


@router.post("/license")
def activate_license(payload: LicenseIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Apply a license from the iTechSmart license server (self-hosted installs). Verified offline."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="admin only")
    try:
        lic = licensing.verify_token(payload.token)
    except licensing.LicenseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if licensing.online_status(lic["license_key"]) is False:
        raise HTTPException(status_code=422, detail="This license has been revoked.")
    org = db.get(Org, user.org_id)
    before = plans.org_plan(db, org.id)
    org.plan, org.license_token, org.license_key = lic["plan"], payload.token.strip(), lic["license_key"]
    org.license_expires_at = dt.datetime.fromisoformat(lic["expires_at"]).replace(tzinfo=dt.timezone.utc) if "+" not in lic["expires_at"] else dt.datetime.fromisoformat(lic["expires_at"])
    org.licensed_endpoints = lic.get("endpoint_limit")
    db.commit()
    emit(db, "plan.license.activated", {"license_key": lic["license_key"], "from": before, "to": lic["plan"],
         "endpoint_limit": lic.get("endpoint_limit"), "expires_at": lic["expires_at"]}, actor_of(user), {"org_id": org.id},
         {"reason": "license activated"})
    return current(db, user)


class CheckoutIn(BaseModel):
    plan: Literal["essentials", "professional", "assured"]
    endpoints: int = Field(ge=1, le=100000)
    annual: bool = False


@router.post("/checkout")
def checkout(payload: CheckoutIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Start a Stripe Checkout for this workspace. The browser is sent to Stripe's hosted payment page."""
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin or manager only")
    if not licensing.stripe_configured():
        raise HTTPException(status_code=503, detail="Online payment is not set up yet. Use Request upgrade and iTechSmart will invoice you.")
    in_use = db.query(Device).filter(Device.org_id == user.org_id).count()
    endpoints = max(payload.endpoints, in_use)
    org = db.get(Org, user.org_id)
    try:
        url = licensing.create_checkout(org.id, org.name, user.email, payload.plan, endpoints, payload.annual, get_settings().web_url)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    emit(db, "plan.checkout.started", {"plan": payload.plan, "endpoints": endpoints, "annual": payload.annual},
         actor_of(user), {"org_id": org.id}, {"reason": "customer started payment"})
    return {"url": url, "quote": plans.quote(payload.plan, endpoints, payload.annual)}


@router.post("/stripe/webhook")
async def stripe_webhook(request: Request, db: Session = Depends(get_db)):
    """Stripe calls this; the signature proves it. Payment moves the plan; cancellation returns to Community."""
    raw = await request.body()
    try:
        event = licensing.verify_webhook(raw, request.headers.get("stripe-signature", ""))
    except licensing.LicenseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    kind, obj = event.get("type"), (event.get("data") or {}).get("object") or {}
    who = {"actor_id": "stripe", "actor_type": "integration"}
    if kind == "checkout.session.completed":
        meta = obj.get("metadata") or {}
        org = db.get(Org, int(meta.get("org_id") or obj.get("client_reference_id") or 0))
        if org is None or meta.get("plan") not in plans.PLANS:
            return {"ignored": "unknown workspace or plan"}
        endpoints, annual = int(meta.get("endpoints") or 0), meta.get("annual") == "1"
        org.plan, org.billing_status = meta["plan"], "active"
        org.stripe_customer_id, org.stripe_subscription_id = obj.get("customer") or "", obj.get("subscription") or ""
        org.licensed_endpoints = endpoints or None
        token = licensing.issue_license(org.name, meta["plan"], endpoints, 12 if annual else 1, org.stripe_subscription_id)
        if token:
            lic = licensing.verify_token(token)
            org.license_token, org.license_key = token, lic["license_key"]
            org.license_expires_at = dt.datetime.fromisoformat(lic["expires_at"]).replace(tzinfo=dt.timezone.utc)
        db.commit()
        emit(db, "plan.paid", {"plan": org.plan, "endpoints": endpoints, "annual": annual, "subscription": org.stripe_subscription_id,
             "license_key": org.license_key or None}, who, {"org_id": org.id}, {"reason": "payment completed"})
        return {"ok": True, "plan": org.plan}
    sub_id = obj.get("subscription") if kind.startswith("invoice.") else obj.get("id")
    org = db.query(Org).filter(Org.stripe_subscription_id == sub_id).first() if sub_id else None
    if org is None:
        return {"ignored": kind}
    if kind == "invoice.paid":
        org.billing_status = "active"
        period_end = ((obj.get("lines") or {}).get("data") or [{}])[0].get("period", {}).get("end")
        if period_end:
            org.license_expires_at = dt.datetime.fromtimestamp(int(period_end) + 7 * 86400, tz=dt.timezone.utc)  # a week's grace
    elif kind == "invoice.payment_failed":
        org.billing_status = "past_due"  # features stay on until the license expires; Stripe retries the card
        emit(db, "plan.payment_failed", {"subscription": sub_id, "plan": org.plan}, who, {"org_id": org.id}, {"reason": "card payment failed"})
    elif kind == "customer.subscription.deleted":
        before = org.plan
        org.plan, org.billing_status, org.licensed_endpoints = "community", "cancelled", None
        emit(db, "plan.cancelled", {"from": before, "subscription": sub_id}, who, {"org_id": org.id}, {"reason": "subscription ended"})
    else:
        return {"ignored": kind}
    db.commit()
    return {"ok": True, "billing_status": org.billing_status}
