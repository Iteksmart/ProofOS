"""MFA on websockets and in the roster, recording retention, signed grant expiry, Active Directory findings to tickets."""
import datetime as dt
import json

import pytest
from starlette.websockets import WebSocketDisconnect

from app.core.db import SessionLocal
from app.core.security import create_access_token, create_password_reset_token
from app.models.models import AccessGrant, Org, ProofRecord, RemoteSession, User


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _me(c):
    return c.get("/v1/auth/me").json()


def _user_id(c):
    with SessionLocal() as db:
        return db.query(User.id).filter(User.email == _me(c)["email"]).scalar()


def _console(c, org_id):
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "ws-host", "os": "Ubuntu 24.04"}).json()
    r = c.post(f"/v1/remote/devices/{dev['id']}/remote-session", json={"kind": "console"})
    assert r.status_code == 201, r.text
    return dev["id"], r.json()["token"]


def _refused(c, url):
    with pytest.raises(WebSocketDisconnect) as refused:
        with c.websocket_connect(url) as ws:
            ws.receive_text()
    assert refused.value.code == 1008


def test_terminal_refuses_a_password_reset_token(auth_client):
    c, org_id, _ = auth_client
    device_id, session = _console(c, org_id)
    with SessionLocal() as db:
        reset = create_password_reset_token(db.get(User, _user_id(c)))
    _refused(c, f"/v1/ws/terminal/{device_id}?session={session}&token={reset}")


def test_websockets_honour_the_workspace_mfa_requirement(auth_client):
    c, org_id, _ = auth_client
    device_id, session = _console(c, org_id)
    token = create_access_token(str(_user_id(c)), {"org_id": org_id})
    url = f"/v1/ws/terminal/{device_id}?session={session}&token={token}"
    with c.websocket_connect(url) as ws:  # allowed while MFA is optional; there is just no agent
        assert "not connected" in json.loads(ws.receive_text())["reason"]
    with SessionLocal() as db:
        db.get(Org, org_id).require_mfa = True
        db.commit()
    _refused(c, url)
    _refused(c, f"/v1/ws/events?token={token}")


def test_roster_shows_who_has_mfa(auth_client):
    c, org_id, _ = auth_client
    r = c.get("/v1/auth/mfa/coverage")
    assert r.status_code == 200, r.text
    assert r.json() == [{"email": _me(c)["email"], "enabled": False}]


def _recording(org_id, device_id, ended):
    with SessionLocal() as db:
        s = RemoteSession(org_id=org_id, device_id=device_id, token=f"t{ended.timestamp()}", status="ended", ended_at=ended,
                          transcript='{"d": "in", "data": "whoami"}\n', transcript_sha256="a" * 64, bytes_in=6)
        db.add(s)
        db.commit()
        return s.id


def test_recordings_are_kept_until_a_retention_period_is_chosen(auth_client):
    from app.services.retention import sweep

    c, org_id, _ = auth_client
    device_id, _ = _console(c, org_id)
    old, fresh = _recording(org_id, device_id, _now() - dt.timedelta(days=100)), _recording(org_id, device_id, _now() - dt.timedelta(days=5))
    with SessionLocal() as db:
        sweep(db)
        assert db.get(RemoteSession, old).transcript
    assert c.put("/v1/remote-recordings/retention", json={"days": 3}).status_code == 422
    assert c.put("/v1/remote-recordings/retention", json={"days": 90}).json() == {"days": 90}
    with SessionLocal() as db:
        sweep(db)
        assert db.get(RemoteSession, old).transcript == "" and db.get(RemoteSession, old).transcript_sha256 == "a" * 64
        assert db.get(RemoteSession, fresh).transcript
    shown = c.get(f"/v1/remote/{old}/recording").json()
    assert shown["deleted"] is True and shown["events"] == []
    assert "remote.recording.deleted" in [p["what"] for p in c.get("/v1/proof?limit=50").json()]


def test_an_expired_grant_gets_one_signed_record(auth_client):
    from app.services.retention import sweep

    c, org_id, _ = auth_client
    uid = _user_id(c)
    with SessionLocal() as db:
        over = AccessGrant(org_id=org_id, requester_id=uid, capability="terminal", target_id=1, reason="disk alert", status="approved", expires_at=_now() - dt.timedelta(minutes=1))
        live = AccessGrant(org_id=org_id, requester_id=uid, capability="terminal", target_id=1, reason="disk alert", status="approved", expires_at=_now() + dt.timedelta(minutes=10))
        db.add_all([over, live])
        db.commit()
        over_id, live_id = over.id, live.id
        sweep(db)
        sweep(db)
        assert db.get(AccessGrant, over_id).status == "expired" and db.get(AccessGrant, live_id).status == "approved"
    records = [p for p in c.get("/v1/proof?limit=50").json() if p["what"] == "privileged.grant.expired"]
    assert len(records) == 1


def test_an_ad_finding_becomes_one_ticket(auth_client, monkeypatch):
    from app.services import security_ai

    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "DC01", "os": "Windows Server 2022"}).json()
    made = c.post("/v1/connectors", json={"kind": "active_directory", "name": "HQ", "settings": {"dc_device_id": dev["id"]}})
    assert made.status_code == 201, made.text
    cid = made.json()["id"]
    snap = {"policy": {"min_length": 6, "complexity": False, "lockout": 0}}
    monkeypatch.setattr(security_ai, "latest_ad_snapshot", lambda db, conn: snap)
    path = f"/v1/connectors/{cid}/active-directory/ticket"
    first = c.post(path, json={"title": "Domain password policy is weak"})
    assert first.status_code == 200, first.text
    assert first.json()["created"] is True
    again = c.post(path, json={"title": "Domain password policy is weak"}).json()
    assert again == {"ticket_id": first.json()["ticket_id"], "created": False}
    ticket = c.get(f"/v1/tickets/{first.json()['ticket_id']}").json()
    assert ticket["title"] == "Active Directory: Domain password policy is weak" and ticket["device_id"] == dev["id"]
    assert c.post(path, json={"title": "Something made up"}).status_code == 404
