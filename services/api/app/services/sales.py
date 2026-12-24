"""Sales and onboarding email for iTechSmart's own business.

Rules this module enforces, whoever calls it (a person, n8n or Nemotron):
- Sales email goes only to a lead who asked to be contacted, never after they unsubscribe, reply, buy or
  are marked lost. The first email to each lead is sent only when the owner approves its exact text
  (approval is bound to a SHA-256 of subject and body). Follow-ups go out automatically only if the
  owner switched them on for that lead when approving the first one. At most 6 emails per lead.
- Every sales email carries the sender's postal address and a working unsubscribe link (CAN-SPAM).
  Without PROOFOS_POSTAL_ADDRESS no sales email is sent.
- Onboarding email uses fixed, reviewed templates (not AI text), goes only to the workspace's admin,
  each template at most once per workspace, with an opt-out link.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import secrets
from email.message import EmailMessage

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.proof import emit
from app.models.models import OnboardingEmail, Org, SalesEmail, SalesLead, User

PUBLIC = os.getenv("PROOFOS_PUBLIC_URL", "https://proofos.itechsmart.dev").rstrip("/")
STOPPED = {"unsubscribed", "replied", "customer", "lost", "demo"}
MAX_EMAILS = 6
# Workspaces made without an email get a generated admin-N@proofos.dev login; that domain is not ours, never email it.
PLACEHOLDER_DOMAINS = ("@proofos.dev", "@example.com", "@example.org", "@e2e-test.dev")
FOLLOWUP_GAP_DAYS = {1: 2, 2: 3, 3: 2, 4: 3, 5: 4}  # after email n, wait this many days before email n+1


class SalesError(Exception):
    pass


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def aware(v: dt.datetime | None) -> dt.datetime | None:
    return v if v is None or v.tzinfo else v.replace(tzinfo=dt.timezone.utc)


def digest(subject: str, body: str) -> str:
    return hashlib.sha256(f"{subject}\n\n{body}".encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def _send(to: str, subject: str, body: str, reply_to: str = "") -> None:
    from app.services.password_reset import deliver

    s = get_settings()
    if not s.smtp_host:
        raise SalesError("email is not configured")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, s.smtp_from, to
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    deliver(msg)


def owner_email() -> str:
    return (os.getenv("PROOFOS_OWNER_EMAIL") or os.getenv("PROOFOS_PLATFORM_ADMINS", "")).split(",")[0].strip()


# ------------------------------------------------------------------------------------------- sales
def sales_footer(lead: SalesLead) -> str:
    address = os.getenv("PROOFOS_POSTAL_ADDRESS", "").strip()
    if not address:
        raise SalesError("Add PROOFOS_POSTAL_ADDRESS (a street address or PO box) before sending sales email; US law requires it.")
    return (f"\n\n--\niTechSmart Inc. · {address}\nYou are receiving this because you asked ProofOS to contact you. "
            f"Unsubscribe: {PUBLIC}/v1/leads/unsubscribe/{lead.unsubscribe_token}")


def add_draft(db: Session, lead: SalesLead, subject: str, body: str, drafted_by: str, step: int | None = None) -> SalesEmail:
    if lead.status in STOPPED:
        raise SalesError(f"this lead is {lead.status}; no more sales email")
    if not lead.consent:
        raise SalesError("this lead has not asked to be contacted")
    pending = db.query(SalesEmail).filter(SalesEmail.lead_id == lead.id, SalesEmail.status.in_(["draft", "approved"])).first()
    if pending:
        raise SalesError("this lead already has an email waiting")
    step = step or lead.sequence_step + 1
    if step > MAX_EMAILS or step != lead.sequence_step + 1:
        raise SalesError(f"next email for this lead is #{lead.sequence_step + 1} (at most {MAX_EMAILS})")
    email = SalesEmail(lead_id=lead.id, step=step, subject=subject.strip()[:200], body=body.strip(),
                       body_sha256=digest(subject.strip()[:200], body.strip()), status="draft", drafted_by=drafted_by[:80])
    db.add(email)
    db.flush()
    emit(db, "sales.email.drafted", {"lead_id": lead.id, "email_id": email.id, "step": step, "body_sha256": email.body_sha256},
         {"actor_id": drafted_by, "actor_type": "automation" if drafted_by.startswith("n8n") else "user"}, {}, {"reason": "sales email drafted"})
    if step > 1 and lead.auto_followup:
        send(db, email, approved_by="sequence approved with the first email")
    db.commit()
    return email


def send(db: Session, email: SalesEmail, approved_by: str) -> SalesEmail:
    lead = db.get(SalesLead, email.lead_id)
    if lead.status in STOPPED:
        raise SalesError(f"this lead is {lead.status}; not sending")
    body = email.body + sales_footer(lead)
    email.status, email.approved_by, email.approved_at = "approved", approved_by[:255], now()
    try:
        _send(lead.email, email.subject, body, reply_to=owner_email())
    except Exception as exc:  # noqa: BLE001
        email.status, email.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
        db.commit()
        raise SalesError(f"sending failed: {type(exc).__name__}") from exc
    email.status, email.sent_at = "sent", now()
    lead.sequence_step, lead.last_contacted_at = email.step, email.sent_at
    if lead.status in ("new", "qualified"):
        lead.status = "contacted"
    emit(db, "sales.email.sent", {"lead_id": lead.id, "email_id": email.id, "step": email.step, "body_sha256": email.body_sha256,
         "approved_by": approved_by}, {"actor_id": approved_by, "actor_type": "user"}, {}, {"reason": "sales email sent"})
    db.commit()
    return email


def approve(db: Session, email: SalesEmail, body_sha256: str, owner: str, auto_followup: bool) -> SalesEmail:
    if email.status != "draft":
        raise SalesError(f"this email is already {email.status}")
    if not hmac.compare_digest(email.body_sha256, body_sha256 or ""):
        raise SalesError("the email changed since you reviewed it; review it again")
    lead = db.get(SalesLead, email.lead_id)
    sales_footer(lead)  # fail before approving if the postal address is missing
    if email.step == 1:
        lead.auto_followup = bool(auto_followup)
    return send(db, email, approved_by=owner)


def followups_due(db: Session) -> list[SalesLead]:
    out = []
    for lead in db.query(SalesLead).filter(SalesLead.auto_followup.is_(True), SalesLead.status == "contacted",
                                            SalesLead.sequence_step >= 1, SalesLead.sequence_step < MAX_EMAILS).all():
        gap = FOLLOWUP_GAP_DAYS.get(lead.sequence_step, 3)
        waiting = db.query(SalesEmail.id).filter(SalesEmail.lead_id == lead.id, SalesEmail.status.in_(["draft", "approved"])).first()
        if not waiting and lead.last_contacted_at and now() - aware(lead.last_contacted_at) >= dt.timedelta(days=gap):
            out.append(lead)
    return out


def link_signup(db: Session, org: Org, email: str) -> None:
    """A lead who signs up becomes a customer: their sequence stops."""
    lead = db.query(SalesLead).filter(SalesLead.email == email.lower().strip()).first()
    if lead and lead.status != "customer":
        lead.status, lead.org_id = "customer", org.id
        db.query(SalesEmail).filter(SalesEmail.lead_id == lead.id, SalesEmail.status == "draft").update({"status": "rejected"})
        emit(db, "sales.lead.converted", {"lead_id": lead.id}, {"actor_id": "proofos", "actor_type": "system"}, {"org_id": org.id},
             {"reason": "lead signed up"})
        db.commit()


# -------------------------------------------------------------------------------------- onboarding
def _opt_out_token(org_id: int) -> str:
    return hmac.new(get_settings().jwt_secret.encode(), f"onboarding-opt-out:{org_id}".encode(), hashlib.sha256).hexdigest()[:32]


def check_opt_out_token(org_id: int, token: str) -> bool:
    return hmac.compare_digest(_opt_out_token(org_id), token or "")


TEMPLATES = {
    "welcome": ("Welcome to ProofOS: your first ten minutes", """Hi,

Thanks for creating your ProofOS workspace "{workspace}". Here is the fastest way to see it working:

1. Sign in at {app} and choose Devices -> Register.
2. Copy the install command ProofOS shows and run it on that machine as administrator (Windows) or root (macOS, Linux). Python 3.10 or later is needed.
3. Within a minute the endpoint shows online, with its hardware, software and security posture.

Many machines? Agents -> Deploy to many endpoints gives you one key and ready commands for Group Policy, Intune, Jamf or any script.

The Deployment Guide walks through a full rollout: {guide}

Reply to this email if anything gets in the way; a person reads every reply.

The ProofOS team, iTechSmart Inc."""),
    "install_help": ("Need a hand installing your first ProofOS agent?", """Hi,

Your ProofOS workspace "{workspace}" is ready, but no endpoint has reported in yet. The usual snags:

- Python is not installed: on Windows run  winget install Python.Python.3.12  (or install it from python.org), then run the install command again.
- The command was run without administrator rights: open PowerShell as Administrator, or use sudo on macOS and Linux.
- A proxy or firewall blocks outbound HTTPS to proofos.itechsmart.dev on port 443. Nothing inbound is needed.

Open {app}, choose your endpoint and Get install command for a fresh one. Step-by-step help: {guide}

Reply to this email and we will help you get the first machine online.

The ProofOS team, iTechSmart Inc."""),
    "install_help_2": ("Still want to try ProofOS?", """Hi,

We noticed "{workspace}" still has no endpoints reporting. If you would like, reply with a time that suits you and we will get your first machines online together in about 15 minutes, on a screen share.

If ProofOS is not what you need right now, no action is needed; your free workspace stays available.

The ProofOS team, iTechSmart Inc."""),
    "next_steps": ("Your first endpoint is online. Three things to do next", """Hi,

"{workspace}" has its first endpoint reporting. Three things that make the biggest difference next:

1. Patches -> Policies: approve critical and security updates automatically, inside a maintenance window.
2. Integrations -> Connectors: send alerts to Slack, Teams or PagerDuty (Professional and above).
3. Admin -> People and roles: add a second admin, so approvals for remote access and privileged actions work.

Then deploy to the rest of your machines from Agents -> Deploy to many endpoints.

The ProofOS team, iTechSmart Inc."""),
}


def send_onboarding(db: Session, org_id: int, template: str) -> dict:
    if template not in TEMPLATES:
        raise SalesError("unknown template")
    org = db.get(Org, org_id)
    if org is None:
        raise SalesError("workspace not found")
    since = os.getenv("PROOFOS_ONBOARDING_EMAILS_SINCE", "")
    if since:
        try:
            cutoff = aware(dt.datetime.fromisoformat(since))
        except ValueError:
            cutoff = None
        if cutoff and org.created_at and aware(org.created_at) < cutoff:
            return {"sent": False, "reason": "workspace created before onboarding emails started"}
    if db.query(OnboardingEmail.id).filter(OnboardingEmail.org_id == org_id, OnboardingEmail.template == "opted_out").first():
        return {"sent": False, "reason": "opted out"}
    if db.query(OnboardingEmail.id).filter(OnboardingEmail.org_id == org_id, OnboardingEmail.template == template).first():
        return {"sent": False, "reason": "already sent"}
    admin = db.query(User).filter(User.org_id == org_id, User.disabled_at.is_(None), User.role == "admin").order_by(User.id).first()
    if admin is None or not admin.email or admin.email.lower().endswith(PLACEHOLDER_DOMAINS):
        return {"sent": False, "reason": "no real admin email"}
    subject, body = TEMPLATES[template]
    body = body.format(workspace=org.name, app=f"{PUBLIC}/app", guide=f"{PUBLIC}/deployment-guide.pdf")
    body += (f"\n\n--\nYou are receiving this because you created a ProofOS workspace. "
             f"Stop these setup emails: {PUBLIC}/v1/onboarding-emails/opt-out/{org_id}/{_opt_out_token(org_id)}")
    db.add(OnboardingEmail(org_id=org_id, template=template, to_email=admin.email, sent_at=now()))
    db.flush()  # claim it first: two concurrent runs cannot both send
    try:
        _send(admin.email, subject, body, reply_to=owner_email())
    except Exception:
        db.rollback()
        raise
    db.commit()
    emit(db, "onboarding.email.sent", {"template": template}, {"actor_id": "onboarding", "actor_type": "system"}, {"org_id": org_id},
         {"reason": "customer onboarding"})
    return {"sent": True, "template": template}
