"""Problems found by clicking through every page."""
from __future__ import annotations


def test_ordinary_users_can_ask_about_sales_without_a_refusal(auth_client):
    c, _, _ = auth_client
    r = c.get("/v1/sales/access")
    assert r.status_code == 200 and r.json() == {"operator": False}
    assert c.get("/v1/sales/leads").status_code == 403


def test_workspace_policy_can_be_created_the_way_the_page_sends_it(auth_client):
    c, org_id, _ = auth_client
    body = {"name": "Locked down", "allowed_apps": "[]", "blocked_apps": "[]", "network_allowlist": "[]", "dlp_rules": "{}",
            "clipboard_enabled": False, "watermark_enabled": True, "ai_governed": True}
    assert c.post(f"/v1/enclaves/policies?org_id={org_id}", json=body).status_code in (201, 402)


def test_findings_from_the_code_review(auth_client):
    c, org_id, _ = auth_client
    from app.core.db import SessionLocal
    from app.models.models import PortalLink
    from app.services import secdetect

    customer = c.post("/v1/customers", json={"name": "Gone Soon"}).json()["id"]
    c.post("/v1/portal/links", json={"customer_id": customer, "contact_email": "who@e2e-test.dev"})
    assert c.delete(f"/v1/customers/{customer}").status_code == 200
    with SessionLocal() as db:
        assert db.query(PortalLink).filter(PortalLink.customer_id == customer).count() == 0

    tid = c.post("/v1/tickets", json={"org_id": org_id, "title": "Review fixes"}).json()["id"]
    assert c.post(f"/v1/tickets/{tid}/comments", json={"body": "hi", "author": "boss@e2e-test.dev"}).json()["author"] != "boss@e2e-test.dev"
    assert c.patch(f"/v1/tickets/{tid}", json={"assignee": "stranger@e2e-test.dev"}).status_code == 422
    assert c.patch(f"/v1/tickets/{tid}", json={"status": "cancelled"}).status_code == 200
    assert c.post(f"/v1/tickets/{tid}/close").status_code == 400

    assert isinstance(secdetect.judge({"kind": "process_start", "data": {"name": 123, "parent": 4}}), list)
    assert isinstance(secdetect.judge({"kind": "failed_logins", "data": {"count": "abc"}}), list)
