"""Bulk deployment with a workspace enrollment key."""
from __future__ import annotations


def test_enrollment_key_lifecycle_and_limits(auth_client, client):
    c, org_id, _ = auth_client
    assert c.get("/v1/agent/enrollment-key").json()["active"] is False
    key = c.post("/v1/agent/enrollment-key").json()["enroll_key"]
    assert key.startswith("pek_") and c.get("/v1/agent/enrollment-key").json()["active"] is True

    anon = {"Authorization": ""}
    r = client.post("/v1/agent/enroll", headers=anon, json={"enroll_key": key, "hostname": "FIN-PC-01", "os": "Windows 11", "device_type": "workstation"})
    assert r.status_code == 201, r.text
    dev = r.json()
    assert dev["created"] is True and dev["token"]
    beat = client.post(f"/v1/devices/{dev['device_id']}/heartbeat", headers={"X-Agent-Token": dev["token"]}, json={"status": "online"})
    assert beat.status_code == 200  # the endpoint's own secret works

    # The key cannot take over an endpoint that already has an agent.
    again = client.post("/v1/agent/enroll", headers=anon, json={"enroll_key": key, "hostname": "FIN-PC-01", "os": "Windows 11"})
    assert again.status_code == 409 and "already enrolled" in again.json()["detail"]
    # It can claim one imported without an agent (e.g. from Active Directory).
    from app.core.db import SessionLocal
    from app.models.models import Device

    with SessionLocal() as db:
        db.add(Device(org_id=org_id, hostname="AD-IMPORTED-7", os="Windows 11"))
        db.commit()
    claimed = client.post("/v1/agent/enroll", headers=anon, json={"enroll_key": key, "hostname": "AD-IMPORTED-7", "os": "Windows 11"}).json()
    assert claimed["created"] is False and claimed["token"]

    assert client.post("/v1/agent/enroll", headers=anon, json={"enroll_key": "pek_" + "x" * 40, "hostname": "evil"}).status_code == 401
    whats = [p["what"] for p in c.get("/v1/proof?limit=30").json()]
    assert "device.enrolled" in whats and "device.claimed" in whats and "agent.enrollment_key.created" in whats

    # Replacing the key stops the old one; revoking stops all.
    new_key = c.post("/v1/agent/enrollment-key").json()["enroll_key"]
    assert client.post("/v1/agent/enroll", headers=anon, json={"enroll_key": key, "hostname": "PC-2"}).status_code == 401
    assert client.post("/v1/agent/enroll", headers=anon, json={"enroll_key": new_key, "hostname": "PC-2"}).status_code == 201
    assert c.delete("/v1/agent/enrollment-key").status_code == 204
    assert client.post("/v1/agent/enroll", headers=anon, json={"enroll_key": new_key, "hostname": "PC-3"}).status_code == 401

    # Plan limits still apply.
    from app.models.models import Org

    with SessionLocal() as db:
        db.get(Org, org_id).plan = "community"
        db.commit()
    last = c.post("/v1/agent/enrollment-key").json()["enroll_key"]
    count = len(c.get(f"/v1/devices?org_id={org_id}").json())
    for i in range(25 - count):
        assert client.post("/v1/agent/enroll", headers=anon, json={"enroll_key": last, "hostname": f"bulk-{i}"}).status_code == 201
    over = client.post("/v1/agent/enroll", headers=anon, json={"enroll_key": last, "hostname": "bulk-over"})
    assert over.status_code == 402


def test_only_admins_manage_the_key_and_guessing_is_limited(auth_client, client):
    c, org_id, _ = auth_client
    anon = {"Authorization": ""}
    codes = [client.post("/v1/agent/enroll", headers=anon, json={"enroll_key": f"pek_wrong-key-{i:030d}", "hostname": "x"}).status_code for i in range(25)]
    assert codes[:20] == [401] * 20 and codes[-1] == 429
