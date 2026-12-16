"""Time to invoice to export to payment, quote receipts, the recurring dry run and canned replies."""
import csv
import datetime as dt
import io

from app.core.db import SessionLocal
from app.models.models import Invoice, ProofRecord, Quote, TimeEntry


def _rows(response):
    assert response.status_code == 200, response.text
    return list(csv.DictReader(io.StringIO(response.text.lstrip("﻿"))))


def _client_with_time(c, org_id, minutes=100, rate=120):
    cid = c.post("/v1/customers", json={"name": "Export Co"}).json()["id"]
    contract = c.put(f"/v1/customers/{cid}/contract", json={"kind": "hourly", "hourly_rate": rate})
    assert contract.status_code == 200, contract.text
    ticket = c.post("/v1/tickets", json={"org_id": org_id, "title": "Mail migration", "customer_id": cid}).json()
    entry = c.post("/v1/time", json={"org_id": org_id, "ticket_id": ticket["id"], "minutes": minutes})
    assert entry.status_code == 201, entry.text
    return cid, entry.json()["id"]


def test_part_hours_export_at_the_signed_amount_then_payment_exports(auth_client):
    c, org_id, _ = auth_client
    cid, _ = _client_with_time(c, org_id)
    period = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")
    issued = c.post("/v1/billing/invoices", json={"customer_id": cid, "period": period})
    assert issued.status_code == 201, issued.text
    invoice = issued.json()
    assert invoice["total"] == 200.0 and invoice["lines"][0]["quantity"] == 1.67

    xero = _rows(c.get(f"/v1/billing/export/accounting?format=xero&period={period}"))
    assert sum(float(r["Quantity"]) * float(r["UnitAmount"]) for r in xero) == 200.0
    qbo = _rows(c.get(f"/v1/billing/export/accounting?format=quickbooks&period={period}"))
    for r in qbo:
        assert round(float(r["ItemQuantity"]) * float(r["ItemRate"]), 2) == float(r["*ItemAmount"])
    assert sum(float(r["*ItemAmount"]) for r in qbo) == invoice["total"]

    assert _rows(c.get("/v1/billing/export/payments")) == []
    paid = c.post(f"/v1/billing/invoices/{invoice['id']}/paid", json={"paid": True, "note": "=Check 1042"})
    assert paid.status_code == 200
    payments = _rows(c.get(f"/v1/billing/export/payments?period={period}"))
    assert len(payments) == 1
    assert payments[0]["Amount"] == "200.00" and payments[0]["InvoiceNumber"] == f"PO-{invoice['id']}"
    assert payments[0]["Reference"] == "'=Check 1042"
    assert _rows(c.get("/v1/billing/export/payments?period=2001-01")) == []


def test_an_altered_invoice_is_not_exported(auth_client):
    c, org_id, _ = auth_client
    cid, _ = _client_with_time(c, org_id)
    period = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")
    iid = c.post("/v1/billing/invoices", json={"customer_id": cid, "period": period}).json()["id"]
    with SessionLocal() as db:
        db.get(Invoice, iid).total = 9999
        db.commit()
    refused = c.get("/v1/billing/export/accounting?format=xero")
    assert refused.status_code == 409 and f"#{iid}" in refused.json()["detail"]


def test_dry_run_shows_last_month_and_changes_nothing(auth_client):
    c, org_id, _ = auth_client
    cid, entry_id = _client_with_time(c, org_id, minutes=120, rate=90)
    last_month = dt.datetime.now(dt.timezone.utc).replace(day=1) - dt.timedelta(days=1)
    with SessionLocal() as db:
        db.get(TimeEntry, entry_id).created_at = last_month
        db.commit()
        before = (db.query(Invoice).count(), db.query(ProofRecord).count())
    run = c.get("/v1/billing/automation/dry-run")
    assert run.status_code == 200, run.text
    assert run.json()["period"] == last_month.strftime("%Y-%m")
    row = next(r for r in run.json()["customers"] if r["customer_id"] == cid)
    assert row["outcome"] == "would_issue" and row["total"] == 180.0
    with SessionLocal() as db:
        assert (db.query(Invoice).count(), db.query(ProofRecord).count()) == before
    assert c.post("/v1/billing/invoices", json={"customer_id": cid, "period": run.json()["period"]}).status_code == 201
    again = c.get("/v1/billing/automation/dry-run").json()
    assert next(r for r in again["customers"] if r["customer_id"] == cid)["outcome"] == "already_issued"


def _decide(c, accept):
    cid = c.post("/v1/customers", json={"name": f"Receipt Co {accept}"}).json()["id"]
    q = c.post("/v1/billing/quotes", json={"customer_id": cid, "title": "New switch", "lines": [{"description": "Switch", "quantity": 1, "unit_price": 300}]}).json()
    assert c.get(f"/v1/billing/quotes/{q['id']}/receipt").status_code == 409
    made = c.post("/v1/portal/links", json={"customer_id": cid, "contact_email": "buyer@e2e-test.dev"}).json()
    token = made.get("token") or made["url"].rsplit("=", 1)[-1]
    staff = dict(c.headers)
    c.headers.update({"Authorization": f"Bearer {token}", "X-Portal-Token": token})
    assert c.post(f"/v1/portal/quotes/{q['id']}/decision", json={"accept": accept}).status_code == 200
    c.headers.clear()
    c.headers.update(staff)
    return q["id"]


def test_accepted_and_declined_quotes_have_a_checked_receipt(auth_client):
    c, _, _ = auth_client
    for accept, word in ((True, "Accepted"), (False, "Declined")):
        qid = _decide(c, accept)
        receipt = c.get(f"/v1/billing/quotes/{qid}/receipt")
        assert receipt.status_code == 200, receipt.text
        assert f"{word} by buyer@e2e-test.dev" in receipt.text and "Total: 300.00" in receipt.text
    with SessionLocal() as db:
        db.get(Quote, qid).total = 3000
        db.commit()
    assert c.get(f"/v1/billing/quotes/{qid}/receipt").status_code == 409


def test_canned_replies(auth_client):
    c, _, _ = auth_client
    assert c.get("/v1/tickets/canned-replies").json() == []
    made = c.post("/v1/tickets/canned-replies", json={"title": "Looking into it", "body": "Thanks, we are on it."})
    assert made.status_code == 201, made.text
    assert [r["title"] for r in c.get("/v1/tickets/canned-replies").json()] == ["Looking into it"]
    assert c.post("/v1/tickets/canned-replies", json={"title": " ", "body": "x"}).status_code == 422
    assert c.delete(f"/v1/tickets/canned-replies/{made.json()['id']}").status_code == 200
    assert c.delete(f"/v1/tickets/canned-replies/{made.json()['id']}").status_code == 404
