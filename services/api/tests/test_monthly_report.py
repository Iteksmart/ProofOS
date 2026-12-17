"""Monthly client report: only that client, failures kept, frozen once issued, verifiable without an account."""
import base64
import datetime as dt
import hashlib
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.core.db import SessionLocal
from app.models.models import Patch


def _setup(c, org_id):
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    other = c.post("/v1/customers", json={"name": "Globex"}).json()["id"]
    mine = c.post("/v1/devices", json={"org_id": org_id, "hostname": "ACME-1", "os": "Windows 11", "customer_id": acme}).json()
    theirs = c.post("/v1/devices", json={"org_id": org_id, "hostname": "GLOBEX-1", "os": "Windows 11", "customer_id": other}).json()
    t = c.post("/v1/tickets", json={"org_id": org_id, "title": "Printer offline", "customer_id": acme}).json()
    assert c.post(f"/v1/tickets/{t['id']}/close").status_code == 200
    c.post("/v1/tickets", json={"org_id": org_id, "title": "Laptop fan is loud", "customer_id": acme})
    c.post("/v1/tickets", json={"org_id": org_id, "title": "Globex secret project", "customer_id": other})
    p = c.post("/v1/patches", json={"org_id": org_id, "device_id": mine["id"], "name": "KB5000009", "severity": "critical"}).json()
    assert c.patch(f"/v1/patches/{p['id']}/approve").status_code == 200
    from app.models.models import Device
    with SessionLocal() as db:
        db.get(Device, mine["id"]).agent_exec_enabled = True
        row = db.get(Patch, p["id"])
        row.available_version = "KB5000009"
        db.commit()
    run = c.post(f"/v1/patches/{p['id']}/deploy")
    assert run.status_code == 200, run.text
    done = c.post(f"/v1/scripts/runs/{run.json()['run_id']}/complete", headers={"X-Agent-Token": mine["device_secret"]},
                  json={"exit_code": 1, "output": "0x80070070"})
    assert done.status_code == 200, done.text
    return acme


def _month():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")


def test_issue_read_without_login_and_verify_offline(auth_client):
    c, org_id, _ = auth_client
    acme = _setup(c, org_id)
    made = c.post("/v1/client-reports", json={"customer_id": acme, "month": _month()})
    assert made.status_code == 201, made.text
    token = made.json()["path"].split("#", 1)[1]
    anonymous = {"Authorization": "", "X-Report-Token": token}

    seen = c.get("/v1/client-report-view", headers=anonymous)
    assert seen.status_code == 200, seen.text
    report = seen.json()["report"]
    sections = {s["title"]: s["lines"] for s in report["sections"]}
    ticket = sections["Support tickets"][0]
    assert "Printer offline" in ticket["text"] and ticket["outcome"] == "done" and ticket["receipts"]
    update = sections["Updates"][0]
    assert update["outcome"] == "failed" and update["detail"] == "The installer failed" and update["receipts"]
    assert any("Laptop fan is loud" in x["text"] for x in sections["Still needs attention"])
    assert "Globex" not in seen.text and "GLOBEX" not in seen.text and "0x80070070" not in seen.text
    for rid in ticket["receipts"] + update["receipts"]:
        assert c.get(f"/v1/proof/public/{rid}").json()["verified"] is True

    bundle = c.get("/v1/client-report-view/evidence", headers=anonymous).json()
    signed = base64.urlsafe_b64decode(bundle["receipt"]["canonical_bytes_base64url"])
    assert json.loads(signed)["payload"]["content_sha256"] == hashlib.sha256(bundle["report_content"].encode()).hexdigest()
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(bundle["public_key_hex"])).verify(
        base64.urlsafe_b64decode(bundle["receipt"]["signature_base64url"]), signed + bundle["receipt"]["previous_hash"].encode())


def test_issued_report_does_not_change_and_links_can_be_switched_off(auth_client):
    c, org_id, _ = auth_client
    acme = _setup(c, org_id)
    made = c.post("/v1/client-reports", json={"customer_id": acme, "month": _month()}).json()
    token = made["path"].split("#", 1)[1]
    before = c.get("/v1/client-report-view", headers={"X-Report-Token": token}).json()
    c.post("/v1/tickets", json={"org_id": org_id, "title": "Opened after the report", "customer_id": acme})
    assert c.get("/v1/client-report-view", headers={"X-Report-Token": token}).json() == before

    fresh = c.post(f"/v1/client-reports/{made['id']}/link").json()["path"].split("#", 1)[1]
    assert c.get("/v1/client-report-view", headers={"X-Report-Token": token}).status_code == 401
    assert c.get("/v1/client-report-view", headers={"X-Report-Token": fresh}).status_code == 200
    assert c.post(f"/v1/client-reports/{made['id']}/revoke").status_code == 200
    assert c.get("/v1/client-report-view", headers={"X-Report-Token": fresh}).status_code == 401
    assert c.get("/v1/client-report-view/evidence", headers={"X-Report-Token": fresh}).status_code == 401


def test_other_workspaces_and_bad_months_are_refused(auth_client):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    made = c.post("/v1/client-reports", json={"customer_id": acme, "month": _month()}).json()
    assert c.post("/v1/client-reports", json={"customer_id": acme, "month": "2099-01"}).status_code == 422
    assert c.post("/v1/client-reports", json={"customer_id": acme, "month": "2026-13"}).status_code == 422
    assert c.get("/v1/client-report-view").status_code == 401
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    h = {"Authorization": f"Bearer {b['access_token']}"}
    assert c.post("/v1/client-reports", headers=h, json={"customer_id": acme, "month": _month()}).status_code == 404
    assert c.get(f"/v1/client-reports?customer_id={acme}", headers=h).json() == []
    assert c.post(f"/v1/client-reports/{made['id']}/link", headers=h).status_code == 404
    assert c.post(f"/v1/client-reports/{made['id']}/revoke", headers=h).status_code == 404
