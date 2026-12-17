"""Client documentation: verification, staleness, no passwords, shown on the right ticket, closed to other workspaces."""
import datetime as dt

import pytest

from app.core.db import SessionLocal
from app.core.security import create_access_token
from app.models.models import ClientDoc, User


def _client(c, name="Acme"):
    return c.post("/v1/customers", json={"name": name}).json()["id"]


def _doc(c, cid, body="Provider: Comcast. Router is in the back office cupboard."):
    r = c.post(f"/v1/client-docs/clients/{cid}", json={"title": "Internet and network", "body": body})
    assert r.status_code == 201, r.text
    return r.json()


def test_checked_then_stale_then_cleared_by_an_edit(auth_client):
    c, _, _ = auth_client
    cid = _client(c)
    d = _doc(c, cid)
    assert d["status"] == "unchecked"
    checked = c.post(f"/v1/client-docs/{d['id']}/verify", json={"version": 1}).json()
    assert checked["status"] == "current" and checked["verified_by"]
    with SessionLocal() as db:
        db.get(ClientDoc, d["id"]).verified_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=200)
        db.commit()
    assert c.get(f"/v1/client-docs/clients/{cid}").json()["docs"][0]["status"] == "stale"
    c.post(f"/v1/client-docs/{d['id']}/verify", json={"version": 1})
    edited = c.put(f"/v1/client-docs/{d['id']}", json={"title": "Internet and network", "body": "New provider: AT&T.", "version": 1}).json()
    assert edited["status"] == "unchecked" and edited["version"] == 2


def test_changing_only_the_review_period_keeps_the_check(auth_client):
    c, _, _ = auth_client
    d = _doc(c, _client(c))
    c.post(f"/v1/client-docs/{d['id']}/verify", json={"version": 1})
    r = c.put(f"/v1/client-docs/{d['id']}", json={"title": d["title"], "body": d["body"], "review_every_days": 30, "version": 1})
    assert r.json()["status"] == "current" and r.json()["version"] == 1


def test_cannot_check_or_overwrite_a_version_you_have_not_seen(auth_client):
    c, _, _ = auth_client
    d = _doc(c, _client(c))
    assert c.put(f"/v1/client-docs/{d['id']}", json={"title": d["title"], "body": "second", "version": 1}).status_code == 200
    assert c.put(f"/v1/client-docs/{d['id']}", json={"title": d["title"], "body": "stale tab", "version": 1}).status_code == 409
    assert c.post(f"/v1/client-docs/{d['id']}/verify", json={"version": 1}).status_code == 409


def test_an_empty_template_cannot_be_marked_checked(auth_client):
    c, _, _ = auth_client
    cid = _client(c)
    template = c.get(f"/v1/client-docs/clients/{cid}").json()["templates"][0]
    d = _doc(c, cid, body=template["body"])
    assert c.post(f"/v1/client-docs/{d['id']}/verify", json={"version": 1}).status_code == 422


@pytest.mark.parametrize("body", ["Admin password: Hunter2!", "wifi pwd = sunshine99", "Alarm PIN: 4821", "The password is Winter2026", "api key: sk_abc123"])
def test_passwords_are_refused(auth_client, body):
    c, _, _ = auth_client
    r = c.post(f"/v1/client-docs/clients/{_client(c)}", json={"title": "Router", "body": body})
    assert r.status_code == 422 and "Vault" in r.json()["detail"]


@pytest.mark.parametrize("body", ["Password: in the Vault under Acme router", "Vault entry that holds the Wi-Fi password:", "Shared passwords to change when someone leaves.", "Password: see Vault"])
def test_saying_where_a_password_is_kept_is_fine(auth_client, body):
    c, _, _ = auth_client
    _doc(c, _client(c), body=body)


def test_every_template_can_be_saved(auth_client):
    c, _, _ = auth_client
    cid = _client(c)
    for t in c.get(f"/v1/client-docs/clients/{cid}").json()["templates"]:
        assert c.post(f"/v1/client-docs/clients/{cid}", json=t).status_code == 201, t["title"]


def test_shows_on_the_ticket_through_its_client_or_its_computer(auth_client):
    c, org_id, _ = auth_client
    acme, globex = _client(c), _client(c, "Globex")
    _doc(c, acme)
    _doc(c, globex, body="Globex only")
    by_client = c.post("/v1/tickets", json={"org_id": org_id, "title": "No internet", "customer_id": acme}).json()["id"]
    pc = c.post("/v1/devices", json={"org_id": org_id, "hostname": "ACME-1", "os": "Windows 11", "customer_id": acme}).json()["id"]
    by_pc = c.post("/v1/tickets", json={"org_id": org_id, "title": "Slow", "device_id": pc}).json()["id"]
    for tid in (by_client, by_pc):
        r = c.get(f"/v1/client-docs/tickets/{tid}")
        assert r.json()["client"]["name"] == "Acme" and "Globex only" not in r.text
    loose = c.post("/v1/tickets", json={"org_id": org_id, "title": "Walk-in"}).json()["id"]
    assert c.get(f"/v1/client-docs/tickets/{loose}").json() == {"client": None, "docs": []}


def test_auditors_read_only_and_owner_must_be_staff_here(auth_client):
    c, org_id, _ = auth_client
    cid = _client(c)
    d = _doc(c, cid)
    with SessionLocal() as db:
        u = User(org_id=org_id, email="auditor@e2e-test.dev", hashed_password="not-a-login", role="auditor")
        db.add(u)
        db.commit()
        uid = u.id
    assert c.put(f"/v1/client-docs/{d['id']}", json={"title": d["title"], "body": d["body"], "owner_id": uid, "version": 1}).status_code == 422
    h = {"Authorization": f"Bearer {create_access_token(str(uid), {'email': 'auditor@e2e-test.dev', 'role': 'auditor', 'org_id': org_id})}"}
    assert c.get(f"/v1/client-docs/clients/{cid}", headers=h).status_code == 200
    assert c.post(f"/v1/client-docs/{d['id']}/verify", headers=h, json={"version": 1}).status_code == 403
    assert c.delete(f"/v1/client-docs/{d['id']}", headers=h).status_code == 403


def test_another_workspace_is_refused(auth_client):
    c, org_id, _ = auth_client
    cid = _client(c)
    d = _doc(c, cid)
    tid = c.post("/v1/tickets", json={"org_id": org_id, "title": "Phones are down", "customer_id": cid}).json()["id"]
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    h = {"Authorization": f"Bearer {b['access_token']}"}
    body = {"title": "Mine now", "body": "x"}
    assert c.get(f"/v1/client-docs/clients/{cid}", headers=h).status_code == 404
    assert c.get(f"/v1/client-docs/tickets/{tid}", headers=h).status_code == 404
    assert c.post(f"/v1/client-docs/clients/{cid}", headers=h, json=body).status_code == 404
    assert c.put(f"/v1/client-docs/{d['id']}", headers=h, json={**body, "version": 1}).status_code == 404
    assert c.post(f"/v1/client-docs/{d['id']}/verify", headers=h, json={"version": 1}).status_code == 404
    assert c.delete(f"/v1/client-docs/{d['id']}", headers=h).status_code == 404


def test_delete(auth_client):
    c, _, _ = auth_client
    cid = _client(c)
    d = _doc(c, cid)
    assert c.delete(f"/v1/client-docs/{d['id']}").status_code == 204
    assert c.get(f"/v1/client-docs/clients/{cid}").json()["docs"] == []
