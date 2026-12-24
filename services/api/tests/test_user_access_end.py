"""Removing people, changing roles and ending sessions: every way in closes at once, and the history stays."""
from __future__ import annotations

import datetime as dt
import time

import pytest
from starlette.websockets import WebSocketDisconnect

from app.core.db import SessionLocal
from app.models.models import AccessGrant, OnCallShift, Org, RemoteSession, Ticket, User, WebPushSubscription

PW = "Long-enough-pass-1"
NOW = lambda: dt.datetime.now(dt.timezone.utc)  # noqa: E731


def _login(c, email, pw=PW):
    return c.post("/v1/auth/login", json={"email": email, "password": pw})


def _person(c, org_id, email, role="engineer"):
    uid = c.post("/v1/auth/users", json={"org_id": org_id, "email": email, "password": PW, "role": role}).json()["id"]
    return uid, {"Authorization": f"Bearer {_login(c, email).json()['access_token']}"}


def test_turning_a_person_off_and_on(auth_client):
    c, org_id, _ = auth_client
    uid, h = _person(c, org_id, "off@e2e-test.dev")
    assert c.get("/v1/auth/me", headers=h).status_code == 200
    r = c.post(f"/v1/auth/users/{uid}/deactivate")
    assert r.status_code == 200 and r.json()["disabled_at"]
    assert c.get("/v1/auth/me", headers=h).status_code == 401  # the token they already hold stops working
    assert _login(c, "off@e2e-test.dev").status_code == 403
    assert _login(c, "off@e2e-test.dev", "wrong-password-9").status_code == 401  # no hint without the right password
    assert "off@e2e-test.dev" not in c.get("/v1/tickets/form-options").text

    assert c.post(f"/v1/auth/users/{uid}/activate").json()["disabled_at"] is None
    assert c.get("/v1/auth/me", headers=h).status_code == 401  # the old token stays dead
    assert _login(c, "off@e2e-test.dev").status_code == 200


def test_removing_a_person_closes_everything_and_keeps_history(auth_client):
    c, org_id, _ = auth_client
    uid, h = _person(c, org_id, "gone@e2e-test.dev")
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "SRV-9", "os": "Windows"}).json()["id"]
    with SessionLocal() as db:
        db.add_all([
            AccessGrant(org_id=org_id, requester_id=uid, capability="terminal", target_id=dev, reason="r", status="approved", expires_at=NOW() + dt.timedelta(hours=1)),
            AccessGrant(org_id=org_id, requester_id=uid, capability="files", target_id=dev, reason="r", status="pending"),
            RemoteSession(org_id=org_id, device_id=dev, token="console-token", status="active", opened_by="gone@e2e-test.dev"),
            OnCallShift(org_id=org_id, user_id=uid, starts_at=NOW() - dt.timedelta(hours=1), ends_at=NOW() + dt.timedelta(hours=5)),
            OnCallShift(org_id=org_id, user_id=uid, starts_at=NOW() + dt.timedelta(days=7), ends_at=NOW() + dt.timedelta(days=8)),
            WebPushSubscription(org_id=org_id, user_id=uid, endpoint="https://push.e2e-test.dev/x", p256dh="k", auth="a"),
            Ticket(org_id=org_id, title="open one", assignee="gone@e2e-test.dev", status="open"),
            Ticket(org_id=org_id, title="done one", assignee="gone@e2e-test.dev", status="closed"),
        ])
        db.get(Org, org_id).escalate_email = "gone@e2e-test.dev"
        db.commit()
    r = c.delete(f"/v1/auth/users/{uid}")
    assert r.status_code == 200, r.text
    notes = " ".join(r.json()["notes"])
    assert "2 temporary access" in notes and "2 on-call" in notes and "escalation email" in notes and "1 open ticket" in notes and "1 open remote" in notes
    assert c.get("/v1/auth/me", headers=h).status_code == 401 and _login(c, "gone@e2e-test.dev").status_code == 401
    assert uid not in [u["id"] for u in c.get(f"/v1/auth/users?org_id={org_id}").json()]
    with SessionLocal() as db:
        assert {g.status for g in db.query(AccessGrant).filter_by(requester_id=uid)} == {"revoked"}
        assert db.query(RemoteSession).filter_by(opened_by="gone@e2e-test.dev", status="active").count() == 0
        ends = [s.ends_at.replace(tzinfo=dt.timezone.utc) for s in db.query(OnCallShift).filter_by(user_id=uid)]
        assert len(ends) == 1 and ends[0] <= NOW()  # the shift already worked stays on record
        assert db.query(WebPushSubscription).filter_by(user_id=uid).count() == 0
        assert {t.title: t.assignee for t in db.query(Ticket).filter_by(org_id=org_id)} == {"open one": "", "done one": "gone@e2e-test.dev"}
        assert db.get(Org, org_id).escalate_email == ""
        assert db.get(User, uid).email == f"removed-{uid}@removed.invalid"
    for path in ("activate", "deactivate", "end-sessions", "mfa-reset"):
        assert c.post(f"/v1/auth/users/{uid}/{path}").status_code == 404
    # The address can be used again, as a different person.
    again, _ = _person(c, org_id, "gone@e2e-test.dev", "viewer")
    assert again != uid


def test_role_change_applies_at_once_and_signs_out(auth_client):
    c, org_id, _ = auth_client
    uid, h = _person(c, org_id, "role@e2e-test.dev", "manager")
    assert c.patch(f"/v1/auth/users/{uid}/role", json={"role": "viewer"}).json()["role"] == "viewer"
    assert c.get("/v1/auth/me", headers=h).status_code == 401
    h2 = {"Authorization": f"Bearer {_login(c, 'role@e2e-test.dev').json()['access_token']}"}
    assert c.post("/v1/devices", headers=h2, json={"org_id": org_id, "hostname": "X", "os": "Linux"}).status_code == 403
    assert c.patch(f"/v1/auth/users/{uid}/role", json={"role": "owner"}).status_code == 422


def test_only_an_admin_of_the_same_workspace_may_do_it(auth_client):
    c, org_id, _ = auth_client
    me = c.get("/v1/auth/me").json()["id"]
    uid, _ = _person(c, org_id, "target@e2e-test.dev")
    _, boss = _person(c, org_id, "mgr@e2e-test.dev", "manager")
    other = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    stranger = {"Authorization": f"Bearer {other['access_token']}"}
    calls = [("PATCH", "/role", {"role": "admin"}), ("POST", "/deactivate", {}), ("POST", "/activate", {}), ("POST", "/end-sessions", {}), ("DELETE", "", None)]
    for method, path, body in calls:
        url = f"/v1/auth/users/{uid}{path}"
        assert c.request(method, url, headers=boss, json=body).status_code == 403, path
        assert c.request(method, url, headers=stranger, json=body).status_code == 404, path
        assert c.request(method, f"/v1/auth/users/{me}{path}", json=body).status_code == 400, path  # never on yourself
    # A manager cannot make themselves an accomplice with more power than they have.
    r = c.post("/v1/auth/users", headers=boss, json={"org_id": org_id, "email": "sneaky@e2e-test.dev", "password": PW, "role": "admin"})
    assert r.status_code == 403


def test_password_change_signs_out_other_devices_only(auth_client):
    c, org_id, _ = auth_client
    _, laptop = _person(c, org_id, "pw@e2e-test.dev")
    phone = {"Authorization": f"Bearer {_login(c, 'pw@e2e-test.dev').json()['access_token']}"}
    r = c.post("/v1/auth/password", headers=laptop, json={"current_password": PW, "new_password": "Another-long-pass-2"})
    assert r.status_code == 200
    assert c.get("/v1/auth/me", headers=phone).status_code == 401 and c.get("/v1/auth/me", headers=laptop).status_code == 401
    assert c.get("/v1/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).status_code == 200


def test_password_reset_ends_sessions_and_never_revives_a_turned_off_account(auth_client):
    from app.core.security import create_password_reset_token

    c, org_id, _ = auth_client
    uid, h = _person(c, org_id, "reset@e2e-test.dev")
    with SessionLocal() as db:
        link = create_password_reset_token(db.get(User, uid))
    assert c.post("/v1/auth/password/reset", json={"token": link, "new_password": "Another-long-pass-2"}).status_code == 200
    assert c.get("/v1/auth/me", headers=h).status_code == 401
    with SessionLocal() as db:
        link = create_password_reset_token(db.get(User, uid))
    c.post(f"/v1/auth/users/{uid}/deactivate")
    assert c.post("/v1/auth/password/reset", json={"token": link, "new_password": "Third-long-password-3"}).status_code == 400


def test_tokens_from_before_this_change_still_work(auth_client):
    from app.core.security import create_access_token

    c, org_id, _ = auth_client
    uid, _ = _person(c, org_id, "old@e2e-test.dev")
    old = {"Authorization": "Bearer " + create_access_token(str(uid), {"org_id": org_id, "role": "engineer", "auth_method": "password"})}
    assert c.get("/v1/auth/me", headers=old).status_code == 200
    c.post(f"/v1/auth/users/{uid}/end-sessions")
    assert c.get("/v1/auth/me", headers=old).status_code == 401


def test_live_event_stream_closes_when_access_ends(auth_client, monkeypatch):
    import app.main as main

    monkeypatch.setattr(main, "WS_RECHECK_SECONDS", 0.1)
    c, org_id, _ = auth_client
    uid, h = _person(c, org_id, "live@e2e-test.dev")
    token = h["Authorization"].split()[1]
    with c.websocket_connect(f"/v1/ws/events?token={token}") as ws:
        c.post(f"/v1/auth/users/{uid}/deactivate")
        with pytest.raises(WebSocketDisconnect):
            for _ in range(50):
                ws.receive_text()
                time.sleep(0.05)
    with pytest.raises(WebSocketDisconnect), c.websocket_connect(f"/v1/ws/events?token={token}") as ws:
        ws.receive_text()


def test_a_turned_off_admin_does_not_count_as_a_second_approver(auth_client):
    from app.services.privileged import session_approval

    c, org_id, _ = auth_client
    me = c.get("/v1/auth/me").json()["id"]
    uid, _ = _person(c, org_id, "second@e2e-test.dev", "admin")
    c.post(f"/v1/auth/users/{uid}/deactivate")
    with SessionLocal() as db:
        assert session_approval(db, org_id, me, 1, "terminal")[0] == "single_operator"
