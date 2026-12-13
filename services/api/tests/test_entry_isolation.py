"""Agents, portal links and webhooks: a credential for one device or customer opens nothing that belongs to another."""
from __future__ import annotations

import re

from app.core import security
from app.main import app
from tests.test_read_only_roles import _calls, _routes


def _device(c, org_id, name, **h):
    d = c.post("/v1/devices", json={"org_id": org_id, "hostname": name}, **h).json()
    return d["id"], {"X-Agent-Token": d["device_secret"], "Authorization": ""}


def _two_workspaces(c, org_a):
    a_id, _ = _device(c, org_a, "a-host")
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    b_id, b_agent = _device(c, b["org"]["id"], "b-host", headers={"Authorization": f"Bearer {b['access_token']}"})
    return a_id, b_id, b_agent, b


def _agent_routes():
    """Every endpoint about one device that is not signed in by a person."""
    for path, route in _routes(app.routes):
        if any(x is security.get_current_user for x in _calls(route.dependant)):
            continue
        if path.startswith("/v1/agent/") or "{device_id}" in path:
            for method in route.methods - {"HEAD", "OPTIONS"}:
                if not path.endswith("/enroll"):
                    yield method, path


def test_one_devices_secret_cannot_act_as_another_device(auth_client):
    c, org_a, _ = auth_client
    a_id, _, b_agent, _ = _two_workspaces(c, org_a)
    tried, let_through = 0, []
    for method, path in sorted(set(_agent_routes())):
        url = re.sub(r"\{device_id\}", str(a_id), path)
        url = re.sub(r"\{[^}]+\}", "1", url)
        r = c.request(method, f"{url}?device_id={a_id}", headers=b_agent, json={})
        tried += 1
        if r.status_code not in {401, 403, 404, 422}:
            let_through.append((method, url, r.status_code))
    public = {"/v1/agent/download", "/v1/agent/server-key", "/v1/agent/release"}  # installer, version and public key
    assert tried >= 10 and [x for x in let_through if x[1] not in public] == [], let_through


def test_a_device_cannot_report_on_another_devices_work(auth_client):
    c, org_a, token_a = auth_client
    a_id, b_id, b_agent, _ = _two_workspaces(c, org_a)
    a = c.post(f"/v1/devices/{a_id}/rotate-secret").json()
    assert c.post(f"/v1/devices/{a_id}/heartbeat", headers={"X-Agent-Token": a["device_secret"]}, json={"status": "online", "agent_version": "2.11.0"}).status_code == 200
    run = c.post(f"/v1/devices/{a_id}/command", json={"body": "whoami"}).json()
    nd = c.post("/v1/network-devices", json={"collector_id": a_id, "devices": [{"host": "192.0.2.9"}], "snmp": {"version": "none"}}).json()
    listed = c.get("/v1/network-devices").json()
    assert listed["devices"], (nd, listed)
    nd_id = listed["devices"][0]["id"]
    # B signs in as itself but names A's things
    r = c.post(f"/v1/agent/network-flows?device_id={b_id}", headers=b_agent, json={"summaries": [{"nd_id": nd_id, "bytes": 5, "flows": 1}]})
    assert r.json() == {"accepted": 0}, (nd, r.text)
    r = c.post(f"/v1/agent/network-traps?device_id={b_id}", headers=b_agent, json={"events": [{"nd_id": nd_id, "trap_oid": "1.3.6.1.6.3.1.1.5.3"}]})
    assert r.json()["accepted"] == 0
    for url in (f"/v1/agent/script-runs/{run['run_id']}/result?device_id={b_id}", f"/v1/agent/jobs/{run['run_id']}/result?device_id={b_id}",
                f"/v1/devices/{b_id}/script-runs/{run['run_id']}/result"):
        r = c.post(url, headers=b_agent, json={"status": "success", "exit_code": 0, "output": "forged"})
        assert r.status_code >= 400, (url, r.status_code)
    assert "forged" not in c.get(f"/v1/devices/{a_id}/script-runs").text


def test_a_portal_link_opens_only_its_own_customer(auth_client):
    c, org_a, _ = auth_client
    one = c.post("/v1/customers", json={"org_id": org_a, "name": "One"}).json()
    two = c.post("/v1/customers", json={"org_id": org_a, "name": "Two"}).json()
    other = c.post("/v1/tickets", json={"org_id": org_a, "customer_id": two["id"], "title": "ZZOTHER secret"}).json()
    token = c.post("/v1/portal/links", json={"customer_id": one["id"], "contact_email": "pat@e2e-test.dev"}).json()["token"]
    h = {"X-Portal-Token": token, "Authorization": ""}
    assert "ZZOTHER" not in c.get("/v1/portal/me", headers=h).text
    assert c.get(f"/v1/portal/tickets/{other['id']}", headers=h).status_code == 404
    assert c.post(f"/v1/portal/tickets/{other['id']}/comments", headers=h, json={"body": "hi"}).status_code == 404
    assert c.get("/v1/tickets", headers=h).status_code == 401
