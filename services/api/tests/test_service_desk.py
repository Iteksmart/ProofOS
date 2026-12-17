"""Ticket to payment: coverage, time approval, what was billed where, reconciliation and dispatch."""
import datetime as dt

from app.core.db import SessionLocal
from app.core.security import create_access_token
from app.models.models import Invoice, Ticket, TimeEntry, User


def _month():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")


def _client(c, org_id, **contract):
    cid = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    if contract:
        r = c.put(f"/v1/customers/{cid}/contract", json=contract)
        assert r.status_code in (200, 201), r.text
    t = c.post("/v1/tickets", json={"org_id": org_id, "title": "Printer offline", "customer_id": cid})
    assert t.status_code == 201, t.text
    return cid, t.json()["id"]


def _log(c, org_id, ticket_id, minutes=60):
    r = c.post("/v1/time", json={"org_id": org_id, "ticket_id": ticket_id, "minutes": minutes, "billable": True})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _trail(c, tid):
    r = c.get(f"/v1/service-desk/tickets/{tid}")
    assert r.status_code == 200, r.text
    return r.json()


def test_coverage_says_what_the_agreement_covers(auth_client):
    c, org_id, _ = auth_client
    _, tid = _client(c, org_id, kind="retainer", hourly_rate=120, monthly_fee=500, included_hours=2)
    assert "2.0 of 2 included hours left" in _trail(c, tid)["coverage"]["summary"]
    _log(c, org_id, tid, 180)
    cover = _trail(c, tid)["coverage"]
    assert cover["status"] == "billable" and "used all 2 included hours" in cover["summary"] and "$120.00" in cover["summary"]


def test_no_agreement_and_no_client_are_said_plainly(auth_client):
    c, org_id, _ = auth_client
    _, tid = _client(c, org_id)
    assert _trail(c, tid)["coverage"]["status"] == "no_agreement"
    loose = c.post("/v1/tickets", json={"org_id": org_id, "title": "Walk-in"}).json()["id"]
    assert _trail(c, loose)["coverage"]["status"] == "no_client"


def test_technicians_do_not_see_rates_or_approve(auth_client):
    c, org_id, _ = auth_client
    _, tid = _client(c, org_id, kind="hourly", hourly_rate=137)
    entry = _log(c, org_id, tid)
    with SessionLocal() as db:
        u = User(org_id=org_id, email="tech@e2e-test.dev", hashed_password="not-a-login", role="engineer")
        db.add(u)
        db.commit()
        token = create_access_token(str(u.id), {"email": u.email, "role": "engineer", "org_id": org_id})
    h = {"Authorization": f"Bearer {token}"}
    r = c.get(f"/v1/service-desk/tickets/{tid}", headers=h)
    assert r.status_code == 200 and "137" not in r.text
    assert c.post(f"/v1/service-desk/time/{entry}/decision", headers=h, json={"decision": "approved"}).status_code == 403
    assert c.get("/v1/service-desk/reconciliation", headers=h).status_code == 403
    assert c.put("/v1/service-desk/settings", headers=h, json={"require_time_approval": True}).status_code == 403


def test_without_the_setting_invoicing_is_unchanged(auth_client):
    c, org_id, _ = auth_client
    cid, tid = _client(c, org_id, kind="hourly", hourly_rate=100)
    entry = _log(c, org_id, tid, 90)
    inv = c.post("/v1/billing/invoices", json={"customer_id": cid, "period": _month()})
    assert inv.status_code == 201, inv.text
    assert inv.json()["total"] == 150
    row = _trail(c, tid)["entries"][0]
    assert row["id"] == entry and row["stage"] == "invoiced" and row["invoice_id"] == inv.json()["id"]


def test_only_approved_time_is_invoiced_when_required(auth_client):
    c, org_id, _ = auth_client
    cid, tid = _client(c, org_id, kind="hourly", hourly_rate=100)
    good, held, bad = _log(c, org_id, tid, 60), _log(c, org_id, tid, 120), _log(c, org_id, tid, 240)
    assert c.put("/v1/service-desk/settings", json={"require_time_approval": True}).status_code == 200
    assert {w["id"] for w in c.get("/v1/service-desk/reconciliation").json()["waiting"]} == {good, held, bad}
    assert c.post(f"/v1/service-desk/time/{good}/decision", json={"decision": "approved"}).status_code == 200
    assert c.post(f"/v1/service-desk/time/{bad}/decision", json={"decision": "rejected"}).status_code == 200
    inv = c.post("/v1/billing/invoices", json={"customer_id": cid, "period": _month()})
    assert inv.status_code == 201 and inv.json()["total"] == 100, inv.text
    stages = {e["id"]: e["stage"] for e in _trail(c, tid)["entries"]}
    assert stages == {good: "invoiced", held: "waiting", bad: "rejected"}
    assert c.post(f"/v1/service-desk/time/{good}/decision", json={"decision": "rejected"}).status_code == 409

    report = c.get("/v1/service-desk/reconciliation").json()
    assert [p["kind"] for p in report["problems"]] == ["missed"]
    assert report["totals"]["owed"] == 100
    assert c.post(f"/v1/billing/invoices/{inv.json()['id']}/paid", json={"paid": True}).status_code == 200
    assert {e["id"]: e["stage"] for e in _trail(c, tid)["entries"]}[good] == "paid"
    totals = c.get("/v1/service-desk/reconciliation").json()["totals"]
    assert totals["owed"] == 0 and totals["paid"] == 100


def test_reconciliation_finds_unbillable_paths_overdue_and_tampering(auth_client):
    c, org_id, _ = auth_client
    cid, tid = _client(c, org_id, kind="hourly", hourly_rate=100)
    _log(c, org_id, tid)
    iid = c.post("/v1/billing/invoices", json={"customer_id": cid, "period": _month()}).json()["id"]
    loose = c.post("/v1/tickets", json={"org_id": org_id, "title": "Walk-in"}).json()["id"]
    _log(c, org_id, loose, 30)
    assert c.post("/v1/time", json={"org_id": org_id, "minutes": 15, "billable": True}).status_code == 201
    with SessionLocal() as db:
        inv = db.get(Invoice, iid)
        inv.created_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=45)
        inv.total = 9999
        db.commit()
    report = c.get("/v1/service-desk/reconciliation").json()
    assert {p["kind"] for p in report["problems"]} == {"no_client", "no_ticket", "altered"}
    assert report["owed"][0]["overdue"] is True and report["owed"][0]["days"] == 45


def test_dispatch_puts_unassigned_first_and_overdue_on_top(auth_client):
    c, org_id, _ = auth_client
    _, tid = _client(c, org_id)
    late = c.post("/v1/tickets", json={"org_id": org_id, "title": "Server room hot", "priority": "low"}).json()["id"]
    with SessionLocal() as db:
        db.get(Ticket, late).due_at = dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)
        db.commit()
    d = c.get("/v1/service-desk/dispatch").json()
    lane = d["lanes"][0]
    assert lane["email"] == "" and lane["tickets"][0]["id"] == late and lane["tickets"][0]["overdue"]
    me = d["people"][0]
    assert c.patch(f"/v1/tickets/{tid}", json={"assignee": me}).status_code == 200
    mine = next(x for x in c.get("/v1/service-desk/dispatch").json()["lanes"] if x["email"] == me)
    assert [t["id"] for t in mine["tickets"]] == [tid]


def test_another_workspace_sees_and_changes_nothing(auth_client):
    c, org_id, _ = auth_client
    _, tid = _client(c, org_id, kind="hourly", hourly_rate=100)
    entry = _log(c, org_id, tid)
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    h = {"Authorization": f"Bearer {b['access_token']}"}
    assert c.get(f"/v1/service-desk/tickets/{tid}", headers=h).status_code == 404
    assert c.post(f"/v1/service-desk/time/{entry}/decision", headers=h, json={"decision": "rejected"}).status_code == 404
    r = c.get("/v1/service-desk/reconciliation", headers=h).json()
    assert r["problems"] == [] and r["owed"] == []
    assert all(not lane["tickets"] for lane in c.get("/v1/service-desk/dispatch", headers=h).json()["lanes"])
    with SessionLocal() as db:
        assert db.get(TimeEntry, entry).approval == "pending"
