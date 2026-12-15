"""Sales and onboarding: consent, owner approval bound to the exact text, CAN-SPAM footer, follow-ups,
unsubscribe, conversion on sign-up, and once-only onboarding emails with opt-out."""
from __future__ import annotations

import datetime as dt
import hashlib

import pytest

OWNER = "owner-sales@e2e-test.dev"


@pytest.fixture
def setup(client, monkeypatch):
    sent = []
    monkeypatch.setattr("app.services.password_reset.deliver", lambda msg: sent.append(msg))
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.example.com")
    monkeypatch.setenv("PROOFOS_PLATFORM_ADMINS", OWNER)
    tok = "s" * 40
    monkeypatch.setenv("PROOFOS_AUTOMATION_KEYS", f"sales|sales+onboarding_email|{hashlib.sha256(tok.encode()).hexdigest()}")
    owner = client.post("/v1/auth/bootstrap", json={"name": "Sales owner co", "email": OWNER, "password": "Owner-password-123"}).json()
    return client, sent, {"Authorization": f"Bearer {tok}"}, {"Authorization": f"Bearer {owner['access_token']}"}


def test_lead_to_approved_email_followups_and_unsubscribe(setup, monkeypatch):
    c, sent, auto, own = setup
    anon = {"Authorization": ""}
    assert c.post("/v1/leads", headers=anon, json={"name": "Dana Lee", "email": "dana@acme-msp.com"}).status_code == 422  # no consent
    assert c.post("/v1/leads", headers=anon, json={"name": "Bot", "email": "bot@x.com", "consent": True, "fax": "spam"}).json() == {"ok": True}
    r = c.post("/v1/leads", headers=anon, json={"name": "Dana Lee", "email": "Dana@Acme-MSP.com", "company": "Acme MSP", "company_type": "msp",
                                                "endpoints_estimate": 800, "message": "We manage 12 clients", "consent": True})
    assert r.status_code == 201 and "Thanks for your interest" in sent[-1]["Subject"] and "Unsubscribe:" in sent[-1].get_content()

    work = c.get("/v1/automation/leads", headers=auto).json()
    assert [x["company"] for x in work["new"]] == ["Acme MSP"]  # the bot was never stored
    lead_id = work["new"][0]["lead_id"]
    assert c.post(f"/v1/automation/leads/{lead_id}/qualification", headers=auto, json={"score": 85, "reasons": ["MSP (+30)", "800 endpoints (+25)"], "summary": "Strong fit"}).status_code == 200
    d = c.post(f"/v1/automation/leads/{lead_id}/drafts", headers=auto, json={"step": 1, "subject": "ProofOS for Acme MSP", "body": "Hi Dana, thanks for asking about ProofOS. Could we show you a 20-minute demo?"})
    assert d.status_code == 201 and d.json()["status"] == "draft"
    assert c.post(f"/v1/automation/leads/{lead_id}/drafts", headers=auto, json={"step": 1, "subject": "again", "body": "x" * 30}).status_code == 409  # one waiting at a time

    # Only the operator sees sales; approval is bound to the exact text; the postal address is required.
    other = c.post("/v1/auth/bootstrap", json={"name": "Not the owner co"}).json()
    assert c.get("/v1/sales/leads", headers={"Authorization": f"Bearer {other['access_token']}"}).status_code == 403
    lead = c.get("/v1/sales/leads", headers=own).json()["leads"][0]
    email = lead["emails"][0]
    monkeypatch.delenv("PROOFOS_POSTAL_ADDRESS", raising=False)
    nope = c.post(f"/v1/sales/emails/{email['id']}/approve", headers=own, json={"body_sha256": email["body_sha256"], "auto_followup": True})
    assert nope.status_code == 409 and "PROOFOS_POSTAL_ADDRESS" in nope.json()["detail"]
    monkeypatch.setenv("PROOFOS_POSTAL_ADDRESS", "PO Box 123, Augusta, GA 30901")
    c.put(f"/v1/sales/emails/{email['id']}", headers=own, json={"subject": "ProofOS for Acme MSP", "body": "Hi Dana, edited by the owner. A 20-minute demo?"})
    assert c.post(f"/v1/sales/emails/{email['id']}/approve", headers=own, json={"body_sha256": email["body_sha256"], "auto_followup": True}).status_code == 409  # text changed
    fresh = c.get("/v1/sales/leads", headers=own).json()["leads"][0]["emails"][0]
    ok = c.post(f"/v1/sales/emails/{email['id']}/approve", headers=own, json={"body_sha256": fresh["body_sha256"], "auto_followup": True})
    assert ok.status_code == 200 and ok.json()["status"] == "contacted" and ok.json()["auto_followup"] is True
    msg = sent[-1]
    assert msg["To"] == "dana@acme-msp.com" and msg["Reply-To"] == OWNER
    assert "PO Box 123, Augusta, GA 30901" in msg.get_content() and "/v1/leads/unsubscribe/" in msg.get_content()

    # A follow-up is due after the gap; with follow-ups switched on it is sent as soon as it is drafted.
    assert c.get("/v1/automation/leads", headers=auto).json()["followups_due"] == []
    from app.core.db import SessionLocal
    from app.models.models import SalesLead

    with SessionLocal() as db:
        x = db.get(SalesLead, lead_id)
        x.last_contacted_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3)
        token = x.unsubscribe_token
        db.commit()
    due = c.get("/v1/automation/leads", headers=auto).json()["followups_due"]
    assert [x["next_step"] for x in due] == [2] and due[0]["previous_emails"][0]["step"] == 1
    f = c.post(f"/v1/automation/leads/{lead_id}/drafts", headers=auto, json={"step": 2, "subject": "Following up", "body": "Hi Dana, did you get a chance to look at the deployment guide?"})
    assert f.json()["status"] == "sent" and sent[-1]["Subject"] == "Following up"

    # Unsubscribe stops everything.
    page = c.get(f"/v1/leads/unsubscribe/{token}")
    assert page.status_code == 200 and "unsubscribed" in page.text
    assert c.post(f"/v1/automation/leads/{lead_id}/drafts", headers=auto, json={"step": 3, "subject": "Again", "body": "x" * 30}).status_code == 409


def test_signup_converts_lead_and_onboarding_emails_once_with_opt_out(setup):
    c, sent, auto, own = setup
    anon = {"Authorization": ""}
    c.post("/v1/leads", headers=anon, json={"name": "Sam Ortiz", "email": "sam@clinic.example", "consent": True})
    signup = c.post("/v1/auth/bootstrap", json={"name": "Ortiz Clinic", "email": "sam@clinic.example", "password": "Clinic-password-123"}).json()
    org_id = signup["org"]["id"]
    lead = next(x for x in c.get("/v1/sales/leads", headers=own).json()["leads"] if x["email"] == "sam@clinic.example")
    assert lead["status"] == "customer" and lead["org_id"] == org_id

    r = c.post(f"/v1/automation/onboarding/{org_id}/send", headers=auto, json={"template": "welcome"}).json()
    assert r == {"sent": True, "template": "welcome"} and sent[-1]["To"] == "sam@clinic.example"
    body = sent[-1].get_content()
    assert "Ortiz Clinic" in body and "/deployment-guide.pdf" in body and "/v1/onboarding-emails/opt-out/" in body
    assert c.post(f"/v1/automation/onboarding/{org_id}/send", headers=auto, json={"template": "welcome"}).json()["reason"] == "already sent"
    assert c.post(f"/v1/automation/onboarding/{org_id}/send", headers=auto, json={"template": "free_text"}).status_code == 422
    link = body.split("/v1/onboarding-emails/opt-out/")[1].split()[0]
    assert "stopped" in c.get(f"/v1/onboarding-emails/opt-out/{link}").text
    assert c.post(f"/v1/automation/onboarding/{org_id}/send", headers=auto, json={"template": "install_help"}).json()["reason"] == "opted out"
    assert "not valid" in c.get(f"/v1/onboarding-emails/opt-out/{org_id}/forged").text


def test_placeholder_admin_addresses_are_never_emailed(setup):
    c, sent, auto, own = setup
    ws = c.post("/v1/auth/bootstrap", json={"name": "No email workspace"}).json()  # admin gets a generated placeholder login
    before = len(sent)
    r = c.post(f"/v1/automation/onboarding/{ws['org']['id']}/send", headers=auto, json={"template": "welcome"}).json()
    assert r == {"sent": False, "reason": "no real admin email"} and len(sent) == before


def test_workspaces_from_before_launch_are_skipped(setup, monkeypatch):
    c, sent, auto, own = setup
    old = c.post("/v1/auth/bootstrap", json={"name": "Old workspace co", "email": "old@clinic.example", "password": "Old-password-12345"}).json()
    monkeypatch.setenv("PROOFOS_ONBOARDING_EMAILS_SINCE", "2999-01-01T00:00:00+00:00")
    r = c.post(f"/v1/automation/onboarding/{old['org']['id']}/send", headers=auto, json={"template": "welcome"}).json()
    assert r["sent"] is False and "before onboarding emails started" in r["reason"]


def test_vybe_check_lead_is_stored_and_both_emails_go_out(auth_client, monkeypatch):
    from app.core.db import SessionLocal
    from app.models.models import SalesLead
    from app.services import sales as svc

    c, _, _ = auth_client
    sent = []
    monkeypatch.setattr(svc, "_send", lambda to, subject, body, reply_to="": sent.append((to, subject, body)))
    monkeypatch.setattr(svc, "owner_email", lambda: "owner@e2e-test.dev")
    body = {"name": "Pat Quiz", "email": "pat@quiz-visitor.com", "company": "Quiz Co", "message": "Overall: 42/100", "consent": True, "source": "vybe-check"}
    assert c.post("/v1/leads", json=body).status_code == 201
    with SessionLocal() as db:
        lead = db.query(SalesLead).filter(SalesLead.email == "pat@quiz-visitor.com").one()
        assert lead.source == "vybe-check" and "42/100" in lead.message
    assert [(to, s) for to, s, _ in sent] == [("pat@quiz-visitor.com", "We received your VYBE Check results"), ("owner@e2e-test.dev", "New VYBE Check lead")]
    assert "42/100" not in sent[0][2] and "42/100" in sent[1][2]
    assert c.post("/v1/leads", json={**body, "source": "anything-else"}).status_code == 422
