"""Sales for iTechSmart's own business: the public demo form, unsubscribe and opt-out links, and the
owner's lead and approval screens. Owner screens are for the operators in PROOFOS_PLATFORM_ADMINS only."""
from __future__ import annotations

import json
import os
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import SlidingWindowLimiter, _login_rate_limit_key, get_current_user
from app.core.workspace import unbind
from app.models.models import OnboardingEmail, SalesEmail, SalesLead
from app.services import sales

router = APIRouter()
lead_limiter = SlidingWindowLimiter(max_calls=10, window_seconds=3600.0)


def _page(title: str, text: str) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · ProofOS</title><link rel="stylesheet" href="/site.css"><style>body{{background:var(--bg);color:var(--ink);font:16px/1.6 var(--body);margin:0}}
main{{max-width:560px;margin:80px auto;padding:0 16px}}h1{{font:600 30px/1.2 var(--display)}}a{{color:var(--accent)}}</style></head>
<body><main><h1>{title}</h1><p>{text}</p><p><a href="/">ProofOS home</a></p></main></body></html>""")


class LeadIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    company: str = Field(default="", max_length=200)
    website: str = Field(default="", max_length=255)
    role: str = Field(default="", max_length=120)
    company_type: str = Field(default="", pattern="^(|msp|internal_it|other)$")
    endpoints_estimate: int | None = Field(default=None, ge=0, le=1_000_000)
    message: str = Field(default="", max_length=4000)
    consent: bool = False
    source: str = Field(default="website", pattern="^(website|vybe-check)$")
    fax: str = Field(default="", max_length=200)  # honeypot: people never see this field


@router.post("/leads", status_code=201)
def create_lead(payload: LeadIn, request: Request, db: Session = Depends(get_db)):
    """Public "Book a demo" form. The person asks to be contacted; nothing else is collected."""
    if not lead_limiter.allow(_login_rate_limit_key(request)):
        raise HTTPException(status_code=429, detail="too many requests, try again later")
    if payload.fax:
        return {"ok": True}  # bot: pretend success, store nothing
    if not payload.consent:
        raise HTTPException(status_code=422, detail="please tick the box so we may contact you")
    email = str(payload.email).lower().strip()
    lead = db.query(SalesLead).filter(SalesLead.email == email).first()
    if lead is None:
        lead = SalesLead(email=email, unsubscribe_token=sales.new_token(), status="new")
        db.add(lead)
    elif lead.status == "unsubscribed":
        lead.status = "new"  # they came back and asked again
    for field in ("name", "company", "website", "role", "company_type", "endpoints_estimate", "message"):
        value = getattr(payload, field)
        if value not in ("", None):
            setattr(lead, field, value.strip() if isinstance(value, str) else value)
    lead.consent, lead.source = True, payload.source
    db.commit()
    emit(db, "sales.lead.created", {"lead_id": lead.id, "company_type": lead.company_type, "endpoints_estimate": lead.endpoints_estimate},
         {"actor_id": "website", "actor_type": "visitor"}, {}, {"reason": "VYBE Check follow-up request" if payload.source == "vybe-check" else "demo request"})
    if payload.source == "vybe-check":
        unsub = f"{sales.PUBLIC}/v1/leads/unsubscribe/{lead.unsubscribe_token}"
        for to, subject, body, reply_to in (
            (email, "We received your VYBE Check results", "Thanks for taking the iTechSmart VYBE Check. A person from iTechSmart will reply within "
             f"one business day.\n\niTechSmart Inc.\n\n--\nUnsubscribe: {unsub}", sales.owner_email()),
            (sales.owner_email(), "New VYBE Check lead", f"{payload.name}\n{email}\n{payload.company}\n\n{payload.message}", email),
        ):
            try:
                if to:
                    sales._send(to, subject, body, reply_to=reply_to)
            except Exception:  # noqa: BLE001 - the lead is saved either way
                pass
        return {"ok": True}
    try:
        sales._send(email, "Thanks for your interest in ProofOS", f"Hi {lead.name.split()[0]},\n\nThanks for asking about ProofOS. "
                    "A person from iTechSmart will reply within one business day. Meanwhile you can start free (up to 25 endpoints) at "
                    f"{sales.PUBLIC}/app\n\nThe ProofOS team, iTechSmart Inc.\n\n--\nUnsubscribe: {sales.PUBLIC}/v1/leads/unsubscribe/{lead.unsubscribe_token}",
                    reply_to=sales.owner_email())
    except Exception:  # noqa: BLE001 - the lead is saved; the acknowledgement is a courtesy
        pass
    return {"ok": True}


@router.get("/leads/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe(token: str, db: Session = Depends(get_db)):
    lead = db.query(SalesLead).filter(SalesLead.unsubscribe_token == token).first() if re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token) else None
    if lead is None:
        return _page("Link not recognised", "This unsubscribe link is not valid. Email iteksmart@gmail.com and we will remove you by hand.")
    if lead.status != "unsubscribed":
        lead.status, lead.auto_followup = "unsubscribed", False
        db.query(SalesEmail).filter(SalesEmail.lead_id == lead.id, SalesEmail.status.in_(["draft", "approved"])).update({"status": "rejected"})
        db.commit()
        emit(db, "sales.lead.unsubscribed", {"lead_id": lead.id}, {"actor_id": "lead", "actor_type": "visitor"}, {}, {"reason": "unsubscribe link"})
    return _page("You are unsubscribed", "You will not receive any more sales email from ProofOS.")


@router.get("/onboarding-emails/opt-out/{org_id}/{token}", response_class=HTMLResponse)
def onboarding_opt_out(org_id: int, token: str, db: Session = Depends(get_db)):
    if not sales.check_opt_out_token(org_id, token):
        return _page("Link not recognised", "This link is not valid.")
    if not db.query(OnboardingEmail.id).filter(OnboardingEmail.org_id == org_id, OnboardingEmail.template == "opted_out").first():
        db.add(OnboardingEmail(org_id=org_id, template="opted_out", to_email="", sent_at=sales.now()))
        db.commit()
    return _page("Setup emails stopped", "You will not receive more ProofOS setup emails. Billing and security notices still arrive.")


# ------------------------------------------------------------------------------------- owner only
def _is_owner(user) -> bool:
    allowed = {e.strip().lower() for e in os.getenv("PROOFOS_PLATFORM_ADMINS", "").split(",") if e.strip()}
    return user.email.lower() in allowed


def require_owner(user=Depends(get_current_user), db: Session = Depends(get_db)):
    if not _is_owner(user):
        raise HTTPException(status_code=403, detail="only the ProofOS operator can see sales")
    unbind(db)  # leads belong to ProofOS, not to a workspace
    return user


def _lead_out(db: Session, lead: SalesLead) -> dict:
    emails = db.query(SalesEmail).filter(SalesEmail.lead_id == lead.id).order_by(SalesEmail.id).all()
    return {"id": lead.id, "name": lead.name, "email": lead.email, "company": lead.company, "website": lead.website, "role": lead.role,
            "company_type": lead.company_type, "endpoints_estimate": lead.endpoints_estimate, "message": lead.message, "source": lead.source,
            "consent": lead.consent, "status": lead.status, "score": lead.score, "score_reasons": json.loads(lead.score_reasons or "[]"),
            "ai_summary": lead.ai_summary, "auto_followup": lead.auto_followup, "sequence_step": lead.sequence_step,
            "last_contacted_at": sales.aware(lead.last_contacted_at), "org_id": lead.org_id, "notes": lead.notes,
            "created_at": sales.aware(lead.created_at),
            "emails": [{"id": e.id, "step": e.step, "subject": e.subject, "body": e.body, "body_sha256": e.body_sha256, "status": e.status,
                        "drafted_by": e.drafted_by, "approved_by": e.approved_by, "sent_at": sales.aware(e.sent_at), "error": e.error} for e in emails]}


@router.get("/sales/access")
def sales_access(user=Depends(get_current_user)):
    return {"operator": _is_owner(user)}


@router.get("/sales/leads")
def list_leads(db: Session = Depends(get_db), owner=Depends(require_owner)):
    leads = db.query(SalesLead).order_by(SalesLead.id.desc()).limit(500).all()
    return {"postal_address_set": bool(os.getenv("PROOFOS_POSTAL_ADDRESS", "").strip()), "leads": [_lead_out(db, x) for x in leads]}


class LeadUpdate(BaseModel):
    status: str | None = Field(default=None, pattern="^(new|qualified|contacted|replied|demo|customer|lost|unsubscribed)$")
    notes: str | None = Field(default=None, max_length=4000)
    auto_followup: bool | None = None


@router.patch("/sales/leads/{lead_id}")
def update_lead(lead_id: int, payload: LeadUpdate, db: Session = Depends(get_db), owner=Depends(require_owner)):
    lead = db.get(SalesLead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="lead not found")
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(lead, field, value)
    if lead.status in sales.STOPPED:
        lead.auto_followup = False
        db.query(SalesEmail).filter(SalesEmail.lead_id == lead.id, SalesEmail.status == "draft").update({"status": "rejected"})
    db.commit()
    return _lead_out(db, lead)


class DraftEdit(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=10, max_length=20000)


@router.put("/sales/emails/{email_id}")
def edit_draft(email_id: int, payload: DraftEdit, db: Session = Depends(get_db), owner=Depends(require_owner)):
    e = db.get(SalesEmail, email_id)
    if e is None or e.status != "draft":
        raise HTTPException(status_code=409, detail="only a draft can be edited")
    e.subject, e.body = payload.subject.strip(), payload.body.strip()
    e.body_sha256 = sales.digest(e.subject, e.body)
    db.commit()
    return _lead_out(db, db.get(SalesLead, e.lead_id))


class ApproveIn(BaseModel):
    body_sha256: str = Field(min_length=64, max_length=64)
    auto_followup: bool = False


@router.post("/sales/emails/{email_id}/approve")
def approve_email(email_id: int, payload: ApproveIn, db: Session = Depends(get_db), owner=Depends(require_owner)):
    e = db.get(SalesEmail, email_id)
    if e is None:
        raise HTTPException(status_code=404, detail="email not found")
    try:
        sales.approve(db, e, payload.body_sha256, owner.email, payload.auto_followup)
    except sales.SalesError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _lead_out(db, db.get(SalesLead, e.lead_id))


@router.post("/sales/emails/{email_id}/reject")
def reject_email(email_id: int, db: Session = Depends(get_db), owner=Depends(require_owner)):
    e = db.get(SalesEmail, email_id)
    if e is None or e.status != "draft":
        raise HTTPException(status_code=409, detail="only a draft can be rejected")
    e.status = "rejected"
    db.commit()
    return _lead_out(db, db.get(SalesLead, e.lead_id))
