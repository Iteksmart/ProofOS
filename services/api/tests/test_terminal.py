"""Interactive terminal: signed open request, two-way relay, recording and receipts, refusals."""
from __future__ import annotations

import base64
import json
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from starlette.websockets import WebSocketDisconnect

from app.core.proof import canonical


def _device(c, org_id, name):
    d = c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": "Ubuntu 24.04"}).json()
    return d, {"X-Agent-Token": d["device_secret"]}


def _console(c, device_id):
    r = c.post(f"/v1/remote/devices/{device_id}/remote-session", json={"kind": "console"})
    assert r.status_code == 201, r.text
    return r.json()


def test_terminal_relay_records_and_receipts(auth_client):
    c, org_id, token = auth_client
    dev, agent = _device(c, org_id, "term-host")
    session = _console(c, dev["id"])
    assert session["ws_url"].startswith(f"/v1/ws/terminal/{dev['id']}")
    key = c.get("/v1/agent/server-key").json()["public_key"]

    with c.websocket_connect(f"/v1/agent/ws?device_id={dev['id']}", headers=agent) as agent_ws:
        assert json.loads(agent_ws.receive_text()) == {"type": "jobs"}
        url = f"/v1/ws/terminal/{dev['id']}?session={session['token']}&token={token}&cols=100&rows=30"
        with c.websocket_connect(url) as browser:
            opened = json.loads(agent_ws.receive_text())
            assert opened["type"] == "term.open"
            env = opened["envelope"]
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(base64.b64decode(opened["signature"]), canonical(env))
            assert env["purpose"] == "proofos.agent.terminal.v1" and env["device_id"] == dev["id"]
            assert env["session_id"] == session["session_id"] and env["cols"] == 100 and env["rows"] == 30

            browser.send_text(json.dumps({"type": "input", "data": "uptime\r"}))
            assert json.loads(agent_ws.receive_text()) == {"type": "term.input", "session": session["session_id"], "data": "uptime\r"}
            agent_ws.send_text(json.dumps({"type": "term.output", "session": session["session_id"], "data": "up 3 days\r\n"}))
            assert json.loads(browser.receive_text()) == {"type": "output", "data": "up 3 days\r\n"}
            browser.send_text(json.dumps({"type": "resize", "cols": 140, "rows": 40}))
            assert json.loads(agent_ws.receive_text())["type"] == "term.resize"
            agent_ws.send_text(json.dumps({"type": "term.exit", "session": session["session_id"], "code": 0, "reason": "shell exited"}))
            assert json.loads(browser.receive_text()) == {"type": "exit", "reason": "shell exited"}
        assert json.loads(agent_ws.receive_text()) == {"type": "term.close", "session": session["session_id"]}

    for _ in range(50):  # the recording is saved just after the socket closes
        rec = c.get(f"/v1/remote/{session['session_id']}/recording").json()
        if rec.get("status") == "ended":
            break
        time.sleep(0.1)
    assert rec["status"] == "ended" and rec["recording_complete"] is True and len(rec["transcript_sha256"]) == 64
    assert [(e["d"], e["data"]) for e in rec["events"]] == [("in", "uptime\r"), ("out", "up 3 days\r\n")]
    assert rec["bytes_in"] == 7 and rec["bytes_out"] == 11
    for _ in range(50):  # and the receipt is signed just after the recording is saved
        whats = [p["what"] for p in c.get("/v1/proof?limit=50").json()]
        if "remote.terminal.closed" in whats:
            break
        time.sleep(0.1)
    assert whats.count("remote.terminal.opened") == 1 and whats.count("remote.terminal.closed") == 1


def test_terminal_refusals(auth_client):
    c, org_id, token = auth_client
    dev, agent = _device(c, org_id, "term-refuse")
    session = _console(c, dev["id"])
    for url in (f"/v1/ws/terminal/{dev['id']}?session=wrong&token={token}",
                f"/v1/ws/terminal/{dev['id']}?session={session['token']}&token=not-a-jwt",
                f"/v1/ws/terminal/{dev['id'] + 999}?session={session['token']}&token={token}"):
        with pytest.raises(WebSocketDisconnect) as refused:
            with c.websocket_connect(url) as ws:
                ws.receive_text()
        assert refused.value.code == 1008

    c.post("/v1/auth/users", json={"org_id": org_id, "email": "viewer-term@proofos.dev", "password": "a-long-test-password", "role": "viewer"})
    viewer = c.post("/v1/auth/login", json={"email": "viewer-term@proofos.dev", "password": "a-long-test-password"}).json()["access_token"]
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect(f"/v1/ws/terminal/{dev['id']}?session={session['token']}&token={viewer}") as ws:
            ws.receive_text()

    # No connected agent: the browser is told why, and nothing is opened.
    with c.websocket_connect(f"/v1/ws/terminal/{dev['id']}?session={session['token']}&token={token}") as ws:
        assert "not connected" in json.loads(ws.receive_text())["reason"]
    assert c.get(f"/v1/remote/{session['session_id']}/recording").status_code == 409


def test_terminal_needs_a_second_person_and_revoke_ends_it(auth_client, monkeypatch):
    from app.api import terminal

    monkeypatch.setattr(terminal, "GRANT_RECHECK_SECONDS", 0.1)
    c, org_id, token = auth_client
    dev, agent = _device(c, org_id, "term-dual")
    c.post("/v1/auth/users", json={"org_id": org_id, "email": "second-term@proofos.dev", "password": "a-long-test-password", "role": "manager"})
    other = c.post("/v1/auth/login", json={"email": "second-term@proofos.dev", "password": "a-long-test-password"}).json()["access_token"]
    second = {"Authorization": f"Bearer {other}"}
    url = f"/v1/remote/devices/{dev['id']}/remote-session"

    refused = c.post(url, json={"kind": "console"})
    assert refused.status_code == 403 and "second" in refused.json()["detail"]
    grant = c.post("/v1/access", json={"capability": "terminal", "target_id": dev["id"], "reason": "investigate disk alert"}).json()
    assert c.post(f"/v1/access/{grant['id']}/approve").status_code == 403  # not your own
    assert c.post(f"/v1/access/{grant['id']}/approve", headers=second).status_code == 200
    session = _console(c, dev["id"])

    with c.websocket_connect(f"/v1/agent/ws?device_id={dev['id']}", headers=agent) as agent_ws:
        agent_ws.receive_text()
        with c.websocket_connect(f"/v1/ws/terminal/{dev['id']}?session={session['token']}&token={token}") as browser:
            assert json.loads(agent_ws.receive_text())["type"] == "term.open"
            assert c.post(f"/v1/access/{grant['id']}/revoke", headers=second).status_code == 200
            assert "revoked" in json.loads(browser.receive_text())["reason"]
        assert json.loads(agent_ws.receive_text())["type"] == "term.close"
    assert c.post(url, json={"kind": "console"}).status_code == 403
