"""ConnectWise Manage and Autotask: tickets pushed, notes and closing, inbound read-back (services simulated)."""
from __future__ import annotations

import json

import httpx
import pytest

from app.api import connectors as connectors_api
from app.services import outbound


def _create(c, kind, settings):
    r = c.post("/v1/connectors", json={"kind": kind, "name": f"{kind} test", "settings": settings})
    assert r.status_code == 201, r.text
    return r.json()


CW = {"site_url": "https://api-na.myconnectwise.net", "company_id": "acme", "client_id": "11111111-2222-3333-4444-555555555555", "board": "Service Desk",
      "company_identifier": "AcmeDental", "public_key": "pub", "private_key": "priv-secret", "status_closed": "Closed"}
AT = {"site_url": "https://webservices5.autotask.net", "integration_code": "CODE123", "username": "api@acme.com", "company_id": "29682104", "secret": "at-secret"}


@pytest.fixture
def sim(monkeypatch):
    calls, state = [], {"cw_status": "In Progress", "at_status": 1}

    def handler(request: httpx.Request):
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body, dict(request.headers)))
        host, path = request.url.host, request.url.path
        if "myconnectwise" in host:
            if path.endswith("/system/info"):
                return httpx.Response(200, json={"version": "v2026.1"})
            if path.endswith("/service/boards"):
                return httpx.Response(200, json=[{"id": 1, "name": "Service Desk"}])
            if request.method == "POST" and path.endswith("/service/tickets"):
                return httpx.Response(201, json={"id": 4242})
            if request.method == "GET" and path.endswith("/service/tickets/4242"):
                return httpx.Response(200, json={"id": 4242, "status": {"name": state["cw_status"]}, "owner": {"name": "Sam Ortiz"}})
            return httpx.Response(200, json={})
        if "autotask" in host:
            if request.method == "GET" and path.endswith("/Companies/29682104"):
                return httpx.Response(200, json={"item": {"id": 29682104, "companyName": "Acme Dental"}})
            if request.method == "POST" and path.endswith("/V1.0/Tickets"):
                return httpx.Response(200, json={"itemId": 777})
            if request.method == "GET" and path.endswith("/Tickets/777"):
                return httpx.Response(200, json={"item": {"id": 777, "status": state["at_status"]}})
            return httpx.Response(200, json={"itemId": 1})
        return httpx.Response(200, json={})

    t = httpx.MockTransport(handler)
    monkeypatch.setattr(outbound, "SYNC_ENABLED", True)
    monkeypatch.setattr(outbound, "TRANSPORT", t)
    monkeypatch.setattr(connectors_api, "TRANSPORT", t)
    monkeypatch.setattr(outbound.threading, "Thread", lambda target, args, daemon, name: type("T", (), {"start": lambda self: target(*args)})())
    return calls, state


def test_connectwise_push_notes_close_and_inbound(auth_client, sim):
    c, org_id, _ = auth_client
    calls, state = sim
    assert c.post("/v1/connectors", json={"kind": "connectwise", "name": "x", "settings": {**CW, "site_url": "https://evil.example.com"}}).status_code == 422
    conn = _create(c, "connectwise", CW)
    assert "priv-secret" not in json.dumps(conn)
    assert "board Service Desk found" in c.post(f"/v1/connectors/{conn['id']}/test").json()["last_message"]

    ticket = c.post("/v1/tickets", json={"org_id": org_id, "title": "Printer queue stuck", "priority": "high"}).json()
    create = next(x for x in calls if x[0] == "POST" and x[1].endswith("/service/tickets"))
    assert create[2]["board"] == {"name": "Service Desk"} and create[2]["company"] == {"identifier": "AcmeDental"}
    assert create[2]["priority"] == {"name": "Priority 2 - High"} and create[3]["clientid"] == CW["client_id"]
    assert create[3]["authorization"].startswith("Basic ")  # company+publicKey : privateKey

    c.post(f"/v1/tickets/{ticket['id']}/comments", json={"body": "Cleared the spooler", "public": False})
    note = next(x for x in calls if x[1].endswith("/service/tickets/4242/notes"))
    assert note[2]["internalAnalysisFlag"] is True and "Cleared the spooler" in note[2]["text"]

    assert c.patch(f"/v1/tickets/{ticket['id']}", json={"status": "in_progress"}).status_code == 200
    assert c.patch(f"/v1/tickets/{ticket['id']}", json={"status": "resolved"}).status_code == 200
    patch = [x for x in calls if x[0] == "PATCH" and x[1].endswith("/service/tickets/4242")][-1]
    assert {"op": "replace", "path": "/status", "value": {"name": "Closed"}} in patch[2]

    hook = f"/v1/connectors/{conn['id']}/connectwise/webhook"
    assert c.post(f"{hook}?token=nope", json={"ID": 4242}, headers={"Authorization": ""}).status_code == 401
    state["cw_status"] = "Scheduled"
    sent = len(calls)
    r = c.post(f"{hook}?token={conn['inbound_token']}", json={"Action": "updated", "ID": 4242, "Type": "ticket", "Entity": "{\"status\": {\"name\": \"Closed\"}}"},
               headers={"Authorization": ""})
    assert r.status_code == 200 and "status" in r.json()["changed"]
    t = c.get(f"/v1/tickets/{ticket['id']}").json()
    assert t["status"] == "in_progress" and t["assignee"] == "Sam Ortiz"  # read from ConnectWise itself, not the callback body
    assert not any(x[0] in {"POST", "PATCH"} for x in calls[sent:])  # inbound changes are not sent back
    assert c.post(f"{hook}?token={conn['inbound_token']}", json={"ID": 999}, headers={"Authorization": ""}).json().get("ignored")


def test_autotask_push_notes_close_and_status_read_back(auth_client, sim):
    c, org_id, _ = auth_client
    calls, state = sim
    assert c.post("/v1/connectors", json={"kind": "autotask", "name": "x", "settings": {**AT, "site_url": "https://evil.example.com"}}).status_code == 422
    assert c.post("/v1/connectors", json={"kind": "autotask", "name": "x", "settings": {**AT, "company_id": "abc"}}).status_code == 422
    conn = _create(c, "autotask", AT)
    assert "at-secret" not in json.dumps(conn)
    assert "Acme Dental" in c.post(f"/v1/connectors/{conn['id']}/test").json()["last_message"]

    ticket = c.post("/v1/tickets", json={"org_id": org_id, "title": "VPN down", "priority": "urgent"}).json()
    create = next(x for x in calls if x[0] == "POST" and x[1].endswith("/V1.0/Tickets"))
    assert create[2]["companyID"] == 29682104 and create[2]["priority"] == 4 and create[2]["status"] == 1
    assert create[3]["apiintegrationcode"] == "CODE123" and create[3]["secret"] == "at-secret"

    c.post(f"/v1/tickets/{ticket['id']}/comments", json={"body": "Rebooted the firewall", "public": True})
    note = next(x for x in calls if x[1].endswith("/Tickets/777/Notes"))
    assert note[2]["publish"] == 1 and "Rebooted the firewall" in note[2]["description"]

    c.patch(f"/v1/tickets/{ticket['id']}", json={"status": "in_progress"})
    c.patch(f"/v1/tickets/{ticket['id']}", json={"status": "resolved"})
    assert any(x[0] == "PATCH" and x[2] == {"id": 777, "title": "VPN down", "status": 5} for x in calls)

    other = c.post("/v1/tickets", json={"org_id": org_id, "title": "Slow wifi", "priority": "normal"}).json()
    state["at_status"] = 9  # someone works it in Autotask
    r = c.post(f"/v1/connectors/{conn['id']}/sync")
    assert r.status_code == 200 and r.json()["result"]["changed"] == 1
    assert c.get(f"/v1/tickets/{other['id']}").json()["status"] == "in_progress"
