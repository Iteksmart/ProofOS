"""Sites under customers, and alerts that nobody acknowledges."""
from __future__ import annotations

import datetime as dt


def test_sites_belong_to_one_customer(auth_client):
    c, org_id, _ = auth_client
    one = c.post("/v1/customers", json={"name": "Two Offices"}).json()["id"]
    two = c.post("/v1/customers", json={"name": "Other Client"}).json()["id"]
    device = c.post("/v1/devices", json={"org_id": org_id, "hostname": "SITE-PC"}).json()["id"]
    c.post(f"/v1/customers/{one}/devices", json={"device_ids": [device]})
    site = c.post(f"/v1/customers/{one}/sites", json={"name": "Head office"}).json()["id"]
    assert c.post(f"/v1/customers/{one}/sites", json={"name": "head office"}).status_code == 409
    foreign = c.post(f"/v1/customers/{two}/sites", json={"name": "Branch"}).json()["id"]
    assert c.put(f"/v1/customers/{one}/devices/{device}/site", json={"site_id": foreign}).status_code == 404
    assert c.put(f"/v1/customers/{one}/devices/{device}/site", json={"site_id": site}).json()["site_id"] == site
    c.post(f"/v1/customers/{two}/devices", json={"device_ids": [device]})  # moved to another client
    assert c.get(f"/v1/customers/{two}").json()["devices"][0]["site_id"] is None
    assert c.put(f"/v1/customers/{two}/devices/{device}/site", json={"site_id": foreign}).status_code == 200
    assert c.delete(f"/v1/customers/{two}/sites/{foreign}").status_code == 200
    assert c.get(f"/v1/customers/{two}").json()["devices"][0]["site_id"] is None
    assert c.delete(f"/v1/customers/{one}").status_code == 200


def test_unacknowledged_alerts_escalate_once(auth_client):
    c, org_id, _ = auth_client
    from app.core.db import SessionLocal
    from app.models.models import Alert
    from app.services import escalation

    assert c.put("/v1/monitor/escalation", json={"after_minutes": 10, "email": "stranger@e2e-test.dev"}).status_code == 422
    with SessionLocal() as db:
        old = Alert(org_id=org_id, message="before it was switched on", created_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1))
        db.add(old)
        db.commit()
        old_id = old.id
    assert c.put("/v1/monitor/escalation", json={"after_minutes": 10}).status_code == 200
    with SessionLocal() as db:
        fresh = Alert(org_id=org_id, message="server down", severity="critical")
        acked = Alert(org_id=org_id, message="seen already", acked=True)
        db.add_all([fresh, acked])
        db.commit()
        fresh_id = fresh.id
        later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=11)
        assert escalation.sweep(db) == 0
        assert escalation.sweep(db, later) == 1
        assert escalation.sweep(db, later) == 0
        assert db.get(Alert, fresh_id).escalated_at is not None and db.get(Alert, old_id).escalated_at is None
    assert c.put("/v1/monitor/escalation", json={"after_minutes": 0}).json()["after_minutes"] == 0
