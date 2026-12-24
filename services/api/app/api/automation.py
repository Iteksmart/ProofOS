"""Business automation API for the owner's n8n (and any other orchestrator).

Scoped keys (PROOFOS_AUTOMATION_KEYS: one per workflow, each limited to the scopes it needs; only
hashes are stored), separate from every user's sign-in. Together they can read
business metrics, the onboarding funnel, platform health and an event feed, send email to the owner
only, and log what each automation did. It cannot change customers, endpoints, plans or billing:
anything that changes production stays in ProofOS behind its own approvals.

Event feed: n8n pulls new events with a cursor instead of ProofOS pushing to it, so nothing is lost
while n8n is down and every event is handled once (the event id is the signed proof record's id).
"""
from __future__ import annotations

import base64
import hashlib
import datetime as dt
import hmac
import json
import os
import shutil
from email.message import EmailMessage

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import SlidingWindowLimiter
from app.models.models import Alert, Device, DeviceInventory, Org, Patch, ProofRecord, SecurityReview, Ticket, User
from app.services import plans

router = APIRouter()
notify_limiter = SlidingWindowLimiter(max_calls=60, window_seconds=3600.0)

EVENT_TYPES = ("org.created", "device.enrolled", "device.created", "plan.paid", "plan.cancelled", "plan.payment_failed",
               "plan.endpoints_added", "plan.checkout.started", "sales.lead.created", "sales.lead.converted", "sales.lead.unsubscribed", "security.monitor.reviewed", "rollout.paused",
               "rollout.rollback.started", "rollout.completed", "audit.run", "report.generated", "kill_switch.engaged")
TEST_EMAIL_DOMAINS = ("e2e-test.dev", "example.com", "example.org", "@proofos.dev")  # proofos.dev: placeholder admins of workspaces made without an email


SCOPES = ("events", "metrics", "onboarding", "health", "notify", "runs", "sales", "onboarding_email")


def _keys() -> list[tuple[str, set[str], str]]:
    """Scoped keys from PROOFOS_AUTOMATION_KEYS: comma-separated name|scope+scope|sha256-of-token.
    Only hashes are stored, so the server's settings never hold a usable token."""
    out = []
    for entry in os.getenv("PROOFOS_AUTOMATION_KEYS", "").split(","):
        parts = entry.strip().split("|")
        if len(parts) == 3 and len(parts[2]) == 64:
            out.append((parts[0], {s for s in parts[1].split("+") if s in SCOPES}, parts[2].lower()))
    return out


def require_scope(scope: str):
    """Dependency: the bearer token must be a scoped key that includes `scope` (or the legacy owner token)."""
    def check(authorization: str = Header(default="")) -> str:
        keys, owner = _keys(), os.getenv("PROOFOS_AUTOMATION_TOKEN", "")
        if not keys and len(owner) < 32:
            raise HTTPException(status_code=503, detail="automation API is not configured")
        presented = authorization[7:] if authorization.lower().startswith("bearer ") else ""
        digest = hashlib.sha256(presented.encode()).hexdigest()
        for name, scopes, expected in keys:
            if hmac.compare_digest(digest, expected):
                if scope not in scopes:
                    raise HTTPException(status_code=403, detail=f"this key ({name}) does not have the '{scope}' scope")
                return name
        if len(owner) >= 32 and hmac.compare_digest(presented.encode(), owner.encode()):
            return "owner"
        raise HTTPException(status_code=401, detail="invalid automation token")
    return check


def _aware(value: dt.datetime | None) -> dt.datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def _admin_email(db: Session, org_id: int) -> str:
    u = db.query(User).filter(User.org_id == org_id, User.disabled_at.is_(None), User.role == "admin").order_by(User.id).first()
    return u.email if u else ""


def _is_test(name: str, email: str) -> bool:
    return email.endswith(TEST_EMAIL_DOMAINS) or name.lower().startswith(("launch check", "bulk deploy check"))


@router.get("/events", dependencies=[Depends(require_scope("events"))])
def events(after: str = Query("", max_length=80, pattern=r"^(\d{1,20}-[0-9a-f]{0,64})?$"), limit: int = Query(100, ge=1, le=500), include_test: bool = False,
           db: Session = Depends(get_db)):
    """Events after the cursor, oldest first. Pass back next_cursor to continue. First call: the last 24 hours.
    Automated test workspaces are skipped unless include_test is set (the cursor still moves past them)."""
    test_orgs = set() if include_test else {o.id for o in db.query(Org).all() if _is_test(o.name, _admin_email(db, o.id))}
    if after:
        try:
            micros, _, last_id = after.partition("-")
            since = dt.datetime.fromtimestamp(int(micros) / 1_000_000, tz=dt.timezone.utc)
        except (ValueError, OverflowError, OSError) as exc:
            raise HTTPException(status_code=422, detail="bad cursor") from exc
    else:
        since, last_id = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24), ""
    rows = db.query(ProofRecord).filter(ProofRecord.what.in_(EVENT_TYPES), ProofRecord.created_at >= since).order_by(
        ProofRecord.created_at.asc(), ProofRecord.id.asc()).limit(limit + 50).all()
    out, cursor = [], after
    for r in rows:
        created = _aware(r.created_at)
        stamp = created.isoformat()
        here = f"{int(created.timestamp() * 1_000_000)}-{r.id}"
        if after and int(created.timestamp() * 1_000_000) == int(micros) and r.id <= last_id:
            continue  # already delivered: same timestamp, not after the last id
        body = json.loads(base64.urlsafe_b64decode(r.canonical_bytes))
        data = body.get("payload") or {}
        if r.org_id in test_orgs or (r.what == "security.monitor.reviewed" and not data.get("new_signals")):
            cursor = here
            continue  # only reviews that found something new are events
        out.append({"event_id": r.id, "source": "proofos", "event_type": r.what, "tenant_id": r.org_id, "timestamp": stamp,
                    "data": data, "reason": (body.get("why") or {}).get("reason", "")})
        cursor = here
        if len(out) >= limit:
            break
    return {"events": out, "next_cursor": cursor or f"{int(since.timestamp() * 1_000_000)}-"}


@router.get("/metrics", dependencies=[Depends(require_scope("metrics"))])
def metrics(include_test: bool = False, db: Session = Depends(get_db)):
    """Actual business numbers. Test workspaces (automated checks) are left out unless asked for."""
    now = dt.datetime.now(dt.timezone.utc)
    orgs = []
    for o in db.query(Org).all():
        email = _admin_email(db, o.id)
        if not include_test and _is_test(o.name, email):
            continue
        orgs.append((o, email))
    ids = [o.id for o, _ in orgs]
    endpoints = dict(db.query(Device.org_id, func.count(Device.id)).filter(Device.org_id.in_(ids)).group_by(Device.org_id).all()) if ids else {}
    agents = dict(db.query(Device.org_id, func.count(Device.id)).filter(Device.org_id.in_(ids), Device.agent_version.isnot(None)).group_by(Device.org_id).all()) if ids else {}
    online = db.query(func.count(Device.id)).filter(Device.org_id.in_(ids), Device.status == "online").scalar() if ids else 0
    paying = [(o, e) for o, e in orgs if o.plan != "community" and o.billing_status in ("active", "past_due") and o.stripe_subscription_id]
    mrr = 0.0
    for o, _ in paying:
        q = plans.quote(o.plan, o.licensed_endpoints or endpoints.get(o.id, 0))
        mrr += q["monthly"]
    created = [_aware(o.created_at) for o, _ in orgs if o.created_at]
    open_alerts = db.query(func.count(Alert.id)).filter(Alert.org_id.in_(ids), Alert.acked.is_(False)).scalar() if ids else 0
    security_alerts = db.query(func.count(Alert.id)).filter(Alert.org_id.in_(ids), Alert.acked.is_(False), Alert.kind == "security").scalar() if ids else 0
    tickets = db.query(func.count(Ticket.id)).filter(Ticket.org_id.in_(ids), Ticket.status.in_(["open", "in_progress"])).scalar() if ids else 0
    with_agents = sum(1 for o, _ in orgs if agents.get(o.id))
    return {"as_of": now.isoformat(), "currency": "USD", "workspaces": len(orgs),
            "new_workspaces_24h": sum(1 for c in created if now - c < dt.timedelta(days=1)),
            "new_workspaces_7d": sum(1 for c in created if now - c < dt.timedelta(days=7)),
            "paying_customers": len(paying), "past_due": sum(1 for o, _ in paying if o.billing_status == "past_due"),
            "mrr": round(mrr, 2), "arr": round(mrr * 12, 2),
            "endpoints_total": sum(endpoints.values()), "endpoints_paid": sum(endpoints.get(o.id, 0) for o, _ in paying),
            "agents_installed": sum(agents.values()), "endpoints_online": online,
            "agent_install_rate": round(with_agents / len(orgs), 3) if orgs else None,
            "free_to_paid_rate": round(len(paying) / len(orgs), 3) if orgs else None,
            "plans": {p: sum(1 for o, _ in orgs if o.plan == p) for p in plans.ORDER},
            "open_alerts": open_alerts, "open_security_alerts": security_alerts, "open_tickets": tickets,
            "sales": _sales_pipeline(db),
            "note": "Real figures from the ProofOS database. MRR is the list price from each paying workspace's plan and endpoints."}


def _sales_pipeline(db: Session) -> dict:
    from app.models.models import SalesEmail, SalesLead

    counts = dict(db.query(SalesLead.status, func.count(SalesLead.id)).group_by(SalesLead.status).all())
    week = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)
    return {"by_status": counts, "new_leads_7d": db.query(func.count(SalesLead.id)).filter(SalesLead.created_at >= week).scalar(),
            "drafts_waiting": db.query(func.count(SalesEmail.id)).filter(SalesEmail.status == "draft").scalar(),
            "emails_sent_7d": db.query(func.count(SalesEmail.id)).filter(SalesEmail.status == "sent", SalesEmail.sent_at >= week).scalar()}


@router.get("/onboarding", dependencies=[Depends(require_scope("onboarding"))])
def onboarding(include_test: bool = False, db: Session = Depends(get_db)):
    """Each workspace's onboarding milestones, and whether it has stalled."""
    now = dt.datetime.now(dt.timezone.utc)
    out = []
    for o in db.query(Org).order_by(Org.id.desc()).limit(500).all():
        email = _admin_email(db, o.id)
        if not include_test and _is_test(o.name, email):
            continue
        devs = db.query(Device).filter(Device.org_id == o.id).all()
        with_agent = [d for d in devs if d.agent_version]
        milestones = {
            "workspace_created": True,
            "subscription_active": o.billing_status == "active" and bool(o.stripe_subscription_id),
            "first_agent_installed": bool(with_agent),
            "five_endpoints_online": sum(1 for d in devs if d.status == "online") >= 5,
            "first_inventory": db.query(DeviceInventory.id).filter(DeviceInventory.org_id == o.id).first() is not None,
            "first_patch_assessment": db.query(Patch.id).filter(Patch.org_id == o.id).first() is not None,
            "first_security_review": db.query(SecurityReview.id).filter(SecurityReview.org_id == o.id).first() is not None,
        }
        age_h = (now - _aware(o.created_at)).total_seconds() / 3600 if o.created_at else 0
        done = sum(milestones.values())
        out.append({"tenant_id": o.id, "workspace": o.name, "admin_email": email, "plan": o.plan, "created_at": _aware(o.created_at),
                    "age_hours": round(age_h, 1), "milestones": milestones, "completed": done, "of": len(milestones),
                    "stalled": age_h >= 24 and not milestones["first_agent_installed"],
                    "next_step": next((k for k, v in milestones.items() if not v and k != "subscription_active"), None)})
    return {"workspaces": out, "stalled": sum(1 for w in out if w["stalled"])}


@router.get("/health", dependencies=[Depends(require_scope("health"))])
def health(db: Session = Depends(get_db)):
    """Internal health as ProofOS sees it. Pair with an external uptime check: this cannot report its own outage."""
    import httpx

    checks = {}
    from sqlalchemy import text

    try:
        db.execute(text("select 1"))
        checks["database"] = {"ok": True}
    except Exception as exc:  # noqa: BLE001
        checks["database"] = {"ok": False, "detail": type(exc).__name__}
    from app.services import push_bridge

    if push_bridge.enabled():
        try:
            checks["redis"] = {"ok": bool(push_bridge.client().ping())}
        except Exception as exc:  # noqa: BLE001
            checks["redis"] = {"ok": False, "detail": type(exc).__name__}
    try:
        r = httpx.get(os.getenv("AI_BRIDGE_URL", "http://host.docker.internal:8089").rstrip("/") + "/v1/models", timeout=5)
        checks["ai_bridge"] = {"ok": r.status_code == 200}
    except Exception as exc:  # noqa: BLE001
        checks["ai_bridge"] = {"ok": False, "detail": type(exc).__name__}
    checks["email_configured"] = {"ok": bool(os.getenv("SMTP_HOST") and os.getenv("SMTP_PASSWORD"))}
    checks["stripe_configured"] = {"ok": bool(os.getenv("STRIPE_SECRET_KEY") and os.getenv("STRIPE_WEBHOOK_SECRET"))}
    last = db.query(SecurityReview).order_by(SecurityReview.id.desc()).first()
    age = (dt.datetime.now(dt.timezone.utc) - _aware(last.created_at)).total_seconds() / 3600 if last else None
    checks["security_monitor"] = {"ok": age is not None and age < 26, "last_review_hours_ago": round(age, 1) if age is not None else None}
    usage = shutil.disk_usage("/")
    checks["disk"] = {"ok": usage.free / usage.total > 0.10, "free_percent": round(usage.free / usage.total * 100, 1)}
    return {"ok": all(c["ok"] for c in checks.values()), "checks": checks, "as_of": dt.datetime.now(dt.timezone.utc).isoformat()}


class NotifyIn(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=1, max_length=50000)
    workflow: str = Field(default="", max_length=120)


@router.post("/notify", dependencies=[Depends(require_scope("notify"))])
def notify_owner(payload: NotifyIn, db: Session = Depends(get_db)):
    """Email the owner (PROOFOS_OWNER_EMAIL, else the platform admins). Never anyone else: no spam relay."""
    from app.core.config import get_settings
    from app.services.password_reset import deliver

    to = [e.strip() for e in (os.getenv("PROOFOS_OWNER_EMAIL") or os.getenv("PROOFOS_PLATFORM_ADMINS", "")).split(",") if e.strip()]
    if not to or not get_settings().smtp_host:
        raise HTTPException(status_code=503, detail="no owner email or SMTP configured")
    if not notify_limiter.allow("owner"):
        raise HTTPException(status_code=429, detail="notification limit reached (60 an hour)")
    msg = EmailMessage()
    msg["Subject"] = f"[ProofOS] {payload.subject}"
    msg["From"] = get_settings().smtp_from
    msg["To"] = ", ".join(to)
    msg.set_content(payload.body + ("\n\n-- \nSent by the ProofOS automation " + payload.workflow if payload.workflow else ""))
    try:
        deliver(msg)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"email failed: {type(exc).__name__}") from exc
    return {"sent": True, "to": len(to)}


class RunLogIn(BaseModel):
    workflow: str = Field(min_length=2, max_length=120)
    execution_id: str = Field(default="", max_length=80)
    event_id: str = Field(default="", max_length=80)
    tenant_id: int | None = None
    status: str = Field(pattern="^(success|failed|skipped|awaiting_approval)$")  # how the workflow run ended
    # What the run produced. Automations may only analyse and recommend. "approved", "executed" and "verified"
    # are never self-reported: they exist only as ProofOS's own approval, job and result records.
    stage: str = Field(default="analysis_completed", pattern="^(analysis_completed|recommended|notified)$")
    action_id: str = Field(default="", max_length=80)  # ties analysis, recommendation and the later ProofOS approval together
    summary: str = Field(default="", max_length=2000)
    ai_recommendation: str = Field(default="", max_length=4000)
    action_taken: str = Field(default="", max_length=1000)


@router.post("/runs", status_code=201)
def log_run(payload: RunLogIn, db: Session = Depends(get_db), key: str = Depends(require_scope("runs"))):
    """Record what an automation did, as a signed proof record, so you can prove it later."""
    rec = emit(db, "automation.run", {**payload.model_dump(), "key": key}, {"actor_id": f"n8n:{payload.workflow}", "actor_type": "automation"},
               {"org_id": payload.tenant_id} if payload.tenant_id else {}, {"reason": payload.summary[:200] or payload.workflow})
    return {"proof_id": rec.id}


# ------------------------------------------------------------------------------ sales and onboarding
class QualificationIn(BaseModel):
    score: int = Field(ge=0, le=100)
    reasons: list[str] = Field(default_factory=list, max_length=12)
    summary: str = Field(default="", max_length=2000)


class DraftIn(BaseModel):
    step: int = Field(ge=1, le=6)
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=20, max_length=8000)


def _lead_context(db: Session, lead) -> dict:
    from app.models.models import SalesEmail

    sent = db.query(SalesEmail).filter(SalesEmail.lead_id == lead.id, SalesEmail.status == "sent").order_by(SalesEmail.step).all()
    return {"lead_id": lead.id, "name": lead.name, "company": lead.company, "website": lead.website, "role": lead.role,
            "company_type": lead.company_type, "endpoints_estimate": lead.endpoints_estimate, "message": lead.message[:2000],
            "status": lead.status, "score": lead.score, "next_step": lead.sequence_step + 1,
            "previous_emails": [{"step": e.step, "subject": e.subject, "body": e.body[:3000]} for e in sent]}


@router.get("/leads", dependencies=[Depends(require_scope("sales"))])
def leads_to_work(db: Session = Depends(get_db)):
    """New leads to qualify (and draft a first email for), and contacted leads whose next follow-up is due."""
    from app.models.models import SalesEmail, SalesLead
    from app.services import sales

    new = [x for x in db.query(SalesLead).filter(SalesLead.status == "new", SalesLead.consent.is_(True)).order_by(SalesLead.id).limit(20).all()
           if not db.query(SalesEmail.id).filter(SalesEmail.lead_id == x.id, SalesEmail.status.in_(["draft", "approved"])).first()]
    return {"new": [_lead_context(db, x) for x in new], "followups_due": [_lead_context(db, x) for x in sales.followups_due(db)[:20]]}


@router.post("/leads/{lead_id}/qualification", dependencies=[Depends(require_scope("sales"))])
def qualify_lead(lead_id: int, payload: QualificationIn, db: Session = Depends(get_db)):
    from app.models.models import SalesLead

    lead = db.get(SalesLead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="lead not found")
    lead.score, lead.score_reasons, lead.ai_summary = payload.score, json.dumps([r[:300] for r in payload.reasons]), payload.summary
    if lead.status == "new":
        lead.status = "qualified"
    db.commit()
    return {"lead_id": lead.id, "status": lead.status, "score": lead.score}


@router.post("/leads/{lead_id}/drafts", status_code=201)
def draft_email(lead_id: int, payload: DraftIn, db: Session = Depends(get_db), key: str = Depends(require_scope("sales"))):
    """Store a drafted email. The first email waits for the owner's approval; a follow-up is sent at once only if the
    owner switched on follow-ups for this lead when approving the first. ProofOS decides, not the caller."""
    from app.models.models import SalesLead
    from app.services import sales

    lead = db.get(SalesLead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="lead not found")
    try:
        email = sales.add_draft(db, lead, payload.subject, payload.body, drafted_by=f"n8n:{key}", step=payload.step)
    except sales.SalesError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"email_id": email.id, "status": email.status, "step": email.step}


class OnboardingSendIn(BaseModel):
    template: str = Field(pattern="^(welcome|install_help|install_help_2|next_steps)$")


@router.post("/onboarding/{tenant_id}/send", dependencies=[Depends(require_scope("onboarding_email"))])
def onboarding_send(tenant_id: int, payload: OnboardingSendIn, db: Session = Depends(get_db)):
    """Send one fixed onboarding email to the workspace's admin. Each template at most once; opt-outs respected."""
    from app.services import sales

    try:
        return sales.send_onboarding(db, tenant_id, payload.template)
    except sales.SalesError as exc:
        raise HTTPException(status_code=404 if "not found" in str(exc) else 422, detail=str(exc)) from exc
