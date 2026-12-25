"""ProofOS plans: prices, endpoint limits and which features each plan includes.

Pricing (per managed endpoint per month, USD):
  Community     free, self-hosted, up to 25 endpoints, Essentials features
  Essentials    $3.00   agent, monitoring, patching, scripts, app catalogue, tickets
  Professional  $5.00   + PSA (customers, billing, portal, changes, time), staged rollouts,
                          remote terminal and desktop, posture and privileged access,
                          single sign-on (SAML), basic compliance audits and reports
  Assured       $7.50   + logs/metrics/traces and dashboards, independent timestamps (RFC 3161),
                          priority support
Single sign-on is set up per workspace (services/saml.py).
Changed 15 Dec 2026: single sign-on and basic compliance reports moved from Assured to Professional.
Nobody loses a feature: workspaces keep what they had, and Assured keeps timestamps and telemetry.
Paid plans have a $99 monthly minimum. Volume discounts: 10% from 500 endpoints, 20% from
2,000, 30% from 10,000. Annual billing is ten months' price for twelve. Renewal increases are
capped at 5% a year.
"""
from __future__ import annotations

import os

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

ORDER = ["community", "essentials", "professional", "assured"]
PLANS = {
    "community": {"name": "Community", "price": 0.0, "endpoint_limit": 25, "hosting": "Cloud or self-hosted",
                  "summary": "Free for small teams and evaluation. On our cloud or your own servers."},
    "essentials": {"name": "Essentials", "price": 3.0, "endpoint_limit": None, "hosting": "Cloud or self-hosted",
                   "summary": "Keep every endpoint monitored, patched and up to date."},
    "professional": {"name": "Professional", "price": 5.0, "endpoint_limit": None, "hosting": "Cloud or self-hosted",
                     "summary": "Run the whole service: PSA, staged rollouts, remote access and security."},
    "assured": {"name": "Assured", "price": 7.5, "endpoint_limit": None, "hosting": "Cloud or self-hosted",
                "summary": "Prove everything: telemetry, independent timestamps and priority support."},
}
# feature -> the lowest plan that includes it
FEATURES = {
    "rmm": ("essentials", "Agent, inventory, remote commands and scripts"),
    "monitoring": ("essentials", "Monitors, alerts and maintenance windows"),
    "patching": ("essentials", "Patching for Windows, macOS and Linux"),
    "apps": ("essentials", "Third-party app catalogue"),
    "tickets": ("essentials", "Tickets and knowledge base"),
    "proof": ("essentials", "Signed, tamper-evident record of every action"),
    "psa": ("professional", "Customers, contracts, billing, time, customer portal and change management"),
    "rollouts": ("professional", "Staged rollouts with rings and automatic pause"),
    "remote": ("professional", "Recorded remote terminal and desktop"),
    "integrations": ("professional", "ServiceNow, Jira, Slack, Teams, PagerDuty, Terraform, Ansible, AWS, Azure and Google Cloud connectors"),
    "security": ("professional", "Device posture, secure workspaces and just-in-time access"),
    "telemetry": ("assured", "Logs, metrics, traces and custom dashboards"),
    "compliance": ("professional", "Compliance audits and reports"),
    "sso": ("professional", "Single sign-on (SAML) and user provisioning (SCIM)"),
    "timestamps": ("assured", "Independent RFC 3161 timestamps of the proof chain"),
}
MONTHLY_MINIMUM = 99.0
RENEWAL_CAP_PERCENT = 5
DISCOUNTS = [(10000, 0.30), (2000, 0.20), (500, 0.10)]


def default_plan() -> str:
    """New workspaces start here. Self-hosted installs default to the full product; a hosted service sets community."""
    plan = os.getenv("PROOFOS_DEFAULT_PLAN", "assured").lower()
    return plan if plan in PLANS else "assured"


def includes(plan: str, feature: str) -> bool:
    need = FEATURES[feature][0]
    plan = plan if plan in PLANS else "community"
    level = ORDER.index("essentials") if plan == "community" else ORDER.index(plan)  # Community = Essentials features, 25 endpoints
    return level >= ORDER.index(need)


def quote(plan: str, endpoints: int, annual: bool = False) -> dict:
    p = PLANS[plan]
    endpoints = max(0, int(endpoints))
    discount = next((d for n, d in DISCOUNTS if endpoints >= n), 0.0)
    list_price = endpoints * p["price"]
    monthly = list_price * (1 - discount)
    minimum_applied = p["price"] > 0 and monthly < MONTHLY_MINIMUM
    if minimum_applied:
        monthly = MONTHLY_MINIMUM
    yearly = monthly * (10 if annual else 12)
    return {"plan": plan, "endpoints": endpoints, "per_endpoint": p["price"], "volume_discount_percent": int(discount * 100),
            "monthly": round(monthly, 2), "yearly": round(yearly, 2), "annual_billing": annual,
            "minimum_applied": minimum_applied, "effective_per_endpoint": round(monthly / endpoints, 2) if endpoints else None}


def catalogue() -> dict:
    return {"currency": "USD", "unit": "per managed endpoint per month", "monthly_minimum": MONTHLY_MINIMUM,
            "renewal_cap_percent": RENEWAL_CAP_PERCENT,
            "volume_discounts": [{"from_endpoints": n, "percent": int(d * 100)} for n, d in sorted(DISCOUNTS)],
            "annual_billing": "Ten months' price for twelve",
            "plans": [{"key": k, **PLANS[k], "features": [{"key": f, "label": label} for f, (need, label) in FEATURES.items() if includes(k, f)]}
                      for k in ORDER]}


def org_plan(db, org_id: int) -> str:
    import datetime as dt

    from app.models.models import Org

    org = db.get(Org, org_id)
    if org is None:
        return default_plan()
    if org.license_expires_at is not None:
        expires = org.license_expires_at if org.license_expires_at.tzinfo else org.license_expires_at.replace(tzinfo=dt.timezone.utc)
        if expires < dt.datetime.now(dt.timezone.utc):
            return _with_trial(org, "community")  # an expired license keeps the free tier, not the paid one
    return _with_trial(org, org.plan if org.plan in PLANS else default_plan())


TRIAL_DAYS = 14
TRIAL_PLAN = "professional"


def trial_active(org) -> bool:
    import datetime as dt

    ends = org.trial_ends_at
    if ends is None:
        return False
    return (ends if ends.tzinfo else ends.replace(tzinfo=dt.timezone.utc)) > dt.datetime.now(dt.timezone.utc)


def _with_trial(org, plan: str) -> str:
    return TRIAL_PLAN if trial_active(org) and ORDER.index(plan) < ORDER.index(TRIAL_PLAN) else plan


HOME_FREE_DEVICES = 25


def endpoint_limit(db, org_id: int) -> int | None:
    from app.models.models import Org

    org = db.get(Org, org_id)
    plan = org_plan(db, org_id)
    if org and org.kind == "home" and plan == "community":
        return HOME_FREE_DEVICES
    if PLANS[plan]["endpoint_limit"] is not None:
        return PLANS[plan]["endpoint_limit"]
    return org.licensed_endpoints if org and org.licensed_endpoints else None


def require(db, org_id: int, feature: str) -> None:
    plan = org_plan(db, org_id)
    if not includes(plan, feature):
        need = PLANS[FEATURES[feature][0]]["name"]
        raise HTTPException(status_code=402, detail=f"{FEATURES[feature][1]} needs the {need} plan. "
                                                   f"This workspace is on {PLANS[plan]['name']}; an admin can request an upgrade under Admin → Plan.")


def require_endpoint_capacity(db, org_id: int, adding: int = 1) -> None:
    from app.models.models import Device

    plan = org_plan(db, org_id)
    limit = endpoint_limit(db, org_id)
    in_use = db.query(Device).filter(Device.org_id == org_id).count()
    if limit is not None and in_use + adding > limit:
        from app.models.models import Org

        org = db.get(Org, org_id)
        if org and org.kind == "home":
            raise HTTPException(status_code=402, detail=f"ProofOS Home is free for up to {limit} devices. For more, use a business workspace.")
        if PLANS[plan]["endpoint_limit"] is None and _grow_paid_subscription(db, org_id, plan, in_use + adding, limit):
            return
        if PLANS[plan]["endpoint_limit"] is not None:
            msg = f"The {PLANS[plan]['name']} plan covers up to {limit} endpoints. Upgrade to Essentials or above to add more."
        else:
            msg = f"Your {PLANS[plan]['name']} subscription covers {limit} endpoints. Add endpoints to your subscription to register more."
        raise HTTPException(status_code=402, detail=msg)


def _grow_paid_subscription(db, org_id: int, plan: str, endpoints: int, previous: int) -> bool:
    """A paying workspace that adds endpoints is billed for them instead of being blocked.

    Stripe raises the subscription (prorated for the rest of the period); only then does the
    workspace's endpoint allowance move. Any failure keeps the old behaviour: the upgrade prompt."""
    import logging

    from app.core.proof import emit
    from app.models.models import Org
    from app.services import licensing

    org = db.get(Org, org_id)
    if org is None or not org.stripe_subscription_id or org.billing_status != "active" or not licensing.stripe_configured():
        return False
    try:
        change = licensing.grow_subscription(org.stripe_subscription_id, plan, endpoints)
    except Exception as exc:  # noqa: BLE001 - fall back to asking the customer
        logging.getLogger("proofos.billing").warning("could not grow subscription for org %s: %s", org_id, exc)
        return False
    org.licensed_endpoints = endpoints
    db.commit()
    emit(db, "plan.endpoints_added", {"plan": plan, "from": previous, "to": endpoints, **change, "subscription": org.stripe_subscription_id},
         {"actor_id": "billing", "actor_type": "system"}, {"org_id": org_id}, {"reason": "endpoints registered beyond the subscription"})
    return True


def gate(feature: str):
    """Router dependency: checks the signed-in user's workspace plan. Requests without a user token
    (agent, portal, webhook and OTLP routes) carry their own authentication and are not gated here."""
    from app.core.db import get_db

    def check(request: Request, db: Session = Depends(get_db)) -> None:
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            return
        from app.core.security import decode_token
        from app.models.models import User

        try:
            sub = str(decode_token(auth[7:]).get("sub", ""))
        except Exception:  # noqa: BLE001 - the route's own auth reports bad tokens
            return
        user = db.query(User).filter(User.id == int(sub)).first() if sub.isdigit() else db.query(User).filter(User.email == sub).first()
        if user is not None:
            require(db, user.org_id, feature)

    return check
