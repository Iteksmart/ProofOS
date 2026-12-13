"""Items from the live test passes of 13 December."""
from __future__ import annotations


def test_search_reopen_and_cancel(auth_client):
    c, org_id, _ = auth_client
    c.post("/v1/customers", json={"name": "Findable Client"})
    assert any(r["kind"] == "customer" for r in c.get("/v1/search?q=Findable").json())

    from app.core.db import SessionLocal
    from app.models.models import Alert
    with SessionLocal() as db:
        alert = Alert(org_id=org_id, message="undo me", acked=True)
        db.add(alert)
        db.commit()
        aid = alert.id
    assert c.post(f"/v1/monitor/alerts/{aid}/unack").status_code == 200
    with SessionLocal() as db:
        assert db.get(Alert, aid).acked is False

    tid = c.post("/v1/tickets", json={"org_id": org_id, "title": "Raised by mistake"}).json()["id"]
    c.patch(f"/v1/tickets/{tid}", json={"status": "in_progress"})
    assert c.patch(f"/v1/tickets/{tid}", json={"status": "cancelled"}).json()["status"] == "cancelled"


def test_two_clients_can_each_import_a_server_of_the_same_name(auth_client):
    c, _, _ = auth_client
    text = "Device Name,Company\nSERVER-01,Import Client A\nSERVER-01,Import Client B\n"
    assert c.post("/v1/migrate/ninja/preview", json={"csv": text}).json()["devices_new"] == 2
    assert c.post("/v1/migrate/ninja/import", json={"csv": text}).json()["devices_added"] == 2
