"""Change workflow (separation of duties, windows, conflicts, ticket notes) and knowledge suggestions."""
from __future__ import annotations

import datetime as dt


def _user(c, org_id, email, role):
    c.post("/v1/auth/users", json={"org_id": org_id, "email": email, "password": "a-long-test-password", "role": role})
    token = c.post("/v1/auth/login", json={"email": email, "password": "a-long-test-password"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_change_workflow_end_to_end(auth_client):
    c, org_id, _ = auth_client
    manager = _user(c, org_id, "cab-manager@proofos.dev", "manager")
    tech = _user(c, org_id, "change-tech@proofos.dev", "engineer")
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "core-sw-01"}).json()
    ticket = c.post("/v1/tickets", json={"org_id": org_id, "title": "Switch firmware vulnerable"}).json()
    now = dt.datetime.now(dt.timezone.utc)
    window = {"window_start": (now - dt.timedelta(minutes=5)).isoformat(), "window_end": (now + dt.timedelta(hours=2)).isoformat()}

    change = c.post("/v1/changes", headers=tech, json={"org_id": org_id, "title": "Upgrade core switch firmware", "risk": "high",
                    "rollback_plan": "Reflash 17.3.4", "ticket_id": ticket["id"], "device_ids": [dev["id"]], **window}).json()
    assert change["device_ids"] == [dev["id"]] and change["allowed_transitions"] == ["submitted"]
    cid = change["id"]
    assert c.patch(f"/v1/changes/{cid}", headers=tech, json={"status": "submitted"}).json()["status"] == "submitted"
    assert c.patch(f"/v1/changes/{cid}", headers=tech, json={"title": "edited"}).status_code == 409  # locked once submitted

    # A second change on the same switch in an overlapping window is reported as a conflict.
    other = c.post("/v1/changes", json={"org_id": org_id, "title": "Replace PSU", "device_ids": [dev["id"]], **window}).json()
    c.patch(f"/v1/changes/{other['id']}", json={"status": "submitted"})
    listed = {x["id"]: x for x in c.get(f"/v1/changes?org_id={org_id}").json()}
    assert listed[cid]["conflicts"][0]["change_id"] == other["id"]

    assert c.patch(f"/v1/changes/{cid}", headers=tech, json={"status": "approved"}).status_code == 403  # not a manager
    approved = c.patch(f"/v1/changes/{cid}", headers=manager, json={"status": "approved"}).json()
    assert approved["status"] == "approved" and approved["approver_id"] is not None and approved["approved_at"]
    done = c.patch(f"/v1/changes/{cid}", headers=tech, json={"status": "implemented", "outcome_notes": "Upgraded to 17.6.1; ports up"}).json()
    assert done["status"] == "implemented" and done["implemented_at"]
    assert c.patch(f"/v1/changes/{cid}", headers=tech, json={"status": "rolled_back"}).status_code == 409

    notes = [n["body"] for n in c.get(f"/v1/tickets/{ticket['id']}/comments").json()]
    assert any("approved" in n for n in notes) and any("implemented" in n and "17.6.1" in n for n in notes)
    assert "change.status" in [p["what"] for p in c.get("/v1/proof?limit=40").json()]

    # Outside its window a change cannot be implemented.
    later = {"window_start": (now + dt.timedelta(days=1)).isoformat(), "window_end": (now + dt.timedelta(days=1, hours=1)).isoformat()}
    future = c.post("/v1/changes", headers=tech, json={"org_id": org_id, "title": "Weekend reboot", **later}).json()
    c.patch(f"/v1/changes/{future['id']}", headers=tech, json={"status": "submitted"})
    c.patch(f"/v1/changes/{future['id']}", headers=manager, json={"status": "approved"})
    assert c.patch(f"/v1/changes/{future['id']}", headers=tech, json={"status": "implemented"}).status_code == 409
    assert c.post("/v1/changes", json={"org_id": org_id, "title": "bad window", "window_start": later["window_end"],
                                       "window_end": later["window_start"]}).status_code == 422


def test_knowledge_suggestions_and_links(auth_client):
    c, org_id, _ = auth_client
    vpn = c.post("/v1/knowledge", json={"org_id": org_id, "title": "Fix VPN certificate expired", "body": "Renew the client certificate in the VPN profile", "tags": "vpn,certificate"}).json()
    c.post("/v1/knowledge", json={"org_id": org_id, "title": "Printer offline", "body": "Restart the spooler"})
    t = c.post("/v1/tickets", json={"org_id": org_id, "title": "VPN fails: certificate expired", "body": "cannot connect from home"}).json()
    s = c.get(f"/v1/knowledge/suggest?ticket_id={t['id']}").json()
    assert s[0]["id"] == vpn["id"] and "certificate" in s[0]["matched"] and all(x["title"] != "Printer offline" for x in s)
    assert c.post(f"/v1/knowledge/tickets/{t['id']}/links/{vpn['id']}").status_code == 201
    assert c.get(f"/v1/knowledge/tickets/{t['id']}/links").json()[0]["id"] == vpn["id"]
    assert c.get(f"/v1/knowledge/suggest?ticket_id={t['id']}").json()[0]["linked"] is True
    assert c.delete(f"/v1/knowledge/tickets/{t['id']}/links/{vpn['id']}").status_code == 204
    assert c.get(f"/v1/knowledge/tickets/{t['id']}/links").json() == []
    other = c.post("/v1/auth/bootstrap", json={"name": "Other kb tenant"}).json()
    assert c.get(f"/v1/knowledge/suggest?ticket_id={t['id']}", headers={"Authorization": f"Bearer {other['access_token']}"}).status_code == 404
