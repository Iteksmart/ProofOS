"""On-call schedules, quotes and payment records."""
from __future__ import annotations

import datetime as dt


def test_on_call_person_is_emailed_on_escalation(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    me = c.get("/v1/monitor/oncall").json()["people"][0]
    now = dt.datetime.now(dt.timezone.utc)
    shift = {"user_ids": [me["id"]], "starts_at": (now - dt.timedelta(hours=1)).isoformat(), "ends_at": (now + dt.timedelta(hours=8)).isoformat(), "weeks": 3}
    assert c.post("/v1/monitor/oncall", json=shift).status_code == 201
    shifts = c.get("/v1/monitor/oncall").json()["shifts"]
    assert len(shifts) == 3 and shifts[0]["active"] and not shifts[1]["active"]
    assert c.post("/v1/monitor/oncall", json={**shift, "ends_at": shift["starts_at"]}).status_code == 422
    assert c.post("/v1/monitor/oncall", json={**shift, "user_ids": [999999]}).status_code == 422
    assert c.delete(f"/v1/monitor/oncall/{shifts[2]['id']}").status_code == 200

    from app.core.db import SessionLocal
    from app.models.models import Alert
    from app.services import escalation

    sent = []
    monkeypatch.setattr(escalation, "_email", lambda to, subject, body: sent.append(to))
    assert c.put("/v1/monitor/escalation", json={"after_minutes": 5, "email": me["email"]}).status_code == 200
    with SessionLocal() as db:
        db.add(Alert(org_id=org_id, kind="test", severity="critical", message="down", created_at=now + dt.timedelta(minutes=1)))
        db.commit()
        assert escalation.sweep(db, now + dt.timedelta(minutes=20)) == 1
    assert sent == [me["email"].lower()]  # named and on call, emailed once


def test_quote_accept_and_payment_record(auth_client):
    c, _, _ = auth_client
    cid = c.post("/v1/customers", json={"name": "Quote Client"}).json()["id"]
    q = c.post("/v1/billing/quotes", json={"customer_id": cid, "title": "New firewall", "lines": [{"description": "Firewall", "quantity": 2, "unit_price": 450.5}]})
    assert q.status_code == 201 and q.json()["total"] == 901.0 and q.json()["status"] == "sent"
    assert c.put("/v1/billing/payment-settings", json={"link": "http://pay.test"}).status_code == 422
    assert c.put("/v1/billing/payment-settings", json={"link": "https://bank@pay.test/x"}).status_code == 422
    assert c.put("/v1/billing/payment-settings", json={"link": "https://pay.test/msp", "instructions": "Net 15"}).status_code == 200

    made = c.post("/v1/portal/links", json={"customer_id": cid, "contact_email": "buyer@e2e-test.dev"})
    assert made.status_code == 201, made.text
    url = made.json()
    token = url.get("token") or url["url"].rsplit("=", 1)[-1]
    staff = dict(c.headers)
    c.headers.update({"Authorization": f"Bearer {token}", "X-Portal-Token": token})
    me = c.get("/v1/portal/me").json()
    assert me["payment"]["link"] == "https://pay.test/msp" and me["quotes"][0]["total"] == 901.0
    decision = f"/v1/portal/quotes/{q.json()['id']}/decision"
    assert c.post(decision, json={"accept": True}).json()["status"] == "accepted"
    assert c.post(decision, json={"accept": False}).status_code == 409
    c.headers.clear()
    c.headers.update(staff)
    assert c.get("/v1/billing/quotes").json()[0]["decided_by"] == "buyer@e2e-test.dev"
    assert c.post(f"/v1/billing/quotes/{q.json()['id']}/withdraw").status_code == 409

    from app.core.db import SessionLocal
    from app.models.models import Customer, Invoice

    with SessionLocal() as db:
        inv = Invoice(org_id=db.get(Customer, cid).org_id, customer_id=cid, period="2026-01", total=10)
        db.add(inv)
        db.commit()
        iid = inv.id
    paid = c.post(f"/v1/billing/invoices/{iid}/paid", json={"paid": True, "note": "Check 1042"})
    assert paid.status_code == 200 and paid.json()["paid_at"] and paid.json()["paid_note"] == "Check 1042"
    assert c.post(f"/v1/billing/invoices/{iid}/paid", json={"paid": False}).json()["paid_at"] is None


def test_evidence_pdf_success_rates_and_duplicates(auth_client):
    c, org_id, _ = auth_client
    device = {"org_id": org_id, "hostname": "Dup-PC", "os": "Windows", "ip": "10.0.0.5"}
    assert c.post("/v1/devices", json=device).status_code == 201
    assert c.post("/v1/devices", json={**device, "hostname": "dup-pc"}).status_code == 409
    pdf = c.get("/v1/proof/evidence")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert c.get("/v1/patching/success").status_code == 200


def test_trial_is_once_only_and_ends(auth_client):
    c, org_id, _ = auth_client
    from app.core.db import SessionLocal
    from app.models.models import Org

    with SessionLocal() as db:
        db.get(Org, org_id).plan = "community"
        db.commit()
    assert c.get("/v1/billing/quotes").status_code == 402
    started = c.post("/v1/plans/trial")
    assert started.status_code == 200 and started.json()["plan"] == "professional"
    assert c.get("/v1/billing/quotes").status_code == 200
    assert c.post("/v1/plans/trial").status_code == 409
    with SessionLocal() as db:
        db.get(Org, org_id).trial_ends_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
        db.commit()
    assert c.get("/v1/billing/quotes").status_code == 402
    assert c.post("/v1/plans/trial").status_code == 409


def test_proration_auto_invoice_and_reminders(auth_client):
    c, org_id, _ = auth_client
    from app.core.db import SessionLocal
    from app.models.models import Contact, Contract, Customer, Device, Invoice, Org
    from app.services import recurring

    utc = dt.timezone.utc
    assert recurring.prorate(dt.datetime(2026, 1, 16, tzinfo=utc), dt.datetime(2026, 1, 1, tzinfo=utc), dt.datetime(2026, 1, 31, tzinfo=utc)) == 0.5
    cid = c.post("/v1/customers", json={"name": "Monthly Client"}).json()["id"]
    assert c.put("/v1/billing/automation", json={"auto_invoice": True, "reminder_after_days": 7, "prorate_devices": True}).status_code == 200
    now = dt.datetime(2026, 3, 2, tzinfo=utc)
    with SessionLocal() as db:
        db.add(Contract(org_id=org_id, customer_id=cid, kind="fixed", monthly_fee=100, per_device_fee=28))
        db.add(Contact(org_id=org_id, customer_id=cid, name="Pay Er", email="payer@e2e-test.dev"))
        db.add(Device(org_id=org_id, customer_id=cid, hostname="half", created_at=dt.datetime(2026, 2, 15, tzinfo=utc)))
        db.commit()
        from app.api.billing import issue

        def make(d, o, customer, period):
            return issue(d, o, customer, period, {"actor_id": "billing", "actor_type": "system"})

        assert recurring.issue_due(db, now, make) >= 1
        assert recurring.issue_due(db, now, make) == 0  # never twice
        invoice = db.query(Invoice).filter(Invoice.customer_id == cid).one()
        assert invoice.period == "2026-02" and invoice.total == 114.0  # 100 + half of 28
        sent = []
        later = dt.datetime.now(utc) + dt.timedelta(days=10)
        assert recurring.sweep(db, lambda to, s, b: sent.append(to), later) == 1 and sent == ["payer@e2e-test.dev"]
        assert recurring.sweep(db, lambda to, s, b: sent.append(to), later) == 0


def test_simulated_attacks_are_detected_and_explained():
    from app.services import secdetect

    attacks = [
        ("process_start", {"name": "powershell.exe", "parent": "winword.exe"}, "office_spawned_shell"),
        ("new_destination", {"risky_location": True}, "risky_program_new_internet_connection"),
        ("admin_added", {}, "new_local_admin"),
        ("failed_logins", {"count": 50, "sources": {"a": 50}}, "brute_force_logins"),
        ("agent_files_changed", {}, "agent_tampered"),
    ]
    for kind, data, rule in attacks:
        found = [r for r, _, _ in secdetect.judge({"kind": kind, "data": data})]
        assert rule in found, kind
        assert secdetect.plain(",".join(found))
    assert secdetect.judge({"kind": "process_start", "data": {"name": "notepad.exe", "parent": "explorer.exe"}}) == []
