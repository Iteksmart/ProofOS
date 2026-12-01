"""Access map: people -> access paths -> resources, tenant-scoped, sensitive."""
from __future__ import annotations


def test_access_map_shows_roles_grants_and_actions(auth_client):
    c, org_id, _ = auth_client
    srv = c.post("/v1/devices", json={"org_id": org_id, "hostname": "map-srv-01", "os": "Ubuntu 24.04", "device_type": "server"}).json()
    c.post("/v1/devices", json={"org_id": org_id, "hostname": "map-ws-01", "os": "Windows 11", "device_type": "workstation"})
    assert c.post("/v1/auth/users", json={"org_id": org_id, "email": "eng-map@e2e-test.dev", "password": "Engineer-pass-1234", "role": "engineer"}).status_code == 201
    from app.core.db import SessionLocal
    from app.core.proof import emit
    from app.models.models import AccessGrant, User

    with SessionLocal() as db:
        admin = db.query(User).filter(User.org_id == org_id, User.role == "admin").first()
        eng = db.query(User).filter(User.email == "eng-map@e2e-test.dev").first()
        db.add(AccessGrant(org_id=org_id, requester_id=eng.id, approver_id=admin.id, capability="terminal", target_id=srv["id"],
                           reason="disk full on the file server", minutes=30, status="approved"))
        db.commit()
        emit(db, "command.queued", {"device_id": srv["id"]}, {"actor_id": admin.id, "actor_type": "user"}, {"org_id": org_id, "device_id": srv["id"]}, {"reason": "check"})
        eng_id, admin_id = eng.id, admin.id

    m = c.get("/v1/access-map").json()
    labels = {r["id"]: r["count"] for r in m["resources"]}
    assert labels["res:server"] == 1 and labels["res:workstation"] == 1
    edges = {(e["from"], e["to"]): e for e in m["edges"]}
    assert edges[(f"person:{eng_id}", "path:role_operate")]["kind"] == "scope"
    assert edges[(f"person:{eng_id}", "path:grants")]["kind"] == "recorded"     # an approved grant
    assert edges[("path:grants", "res:server")]["kind"] == "recorded"
    assert edges[(f"person:{admin_id}", "path:role_full")]["kind"] == "recorded"  # a signed action on the server
    assert ("path:role_operate", "res:secrets") not in edges                     # engineers do not reach the vault by role
    eng_node = next(p for p in m["people"] if p["id"] == f"person:{eng_id}")
    assert any("terminal on map-srv-01" in r["title"] for r in eng_node["records"])

    other = c.post("/v1/auth/bootstrap", json={"name": "Map other tenant"}).json()
    om = c.get("/v1/access-map", headers={"Authorization": f"Bearer {other['access_token']}"}).json()
    assert all(r["count"] == 0 for r in om["resources"])  # nothing from the first tenant
