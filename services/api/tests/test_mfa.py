"""Authenticator-app sign-in: standard codes, no reuse, recovery codes, turning it off, and an admin reset."""
from __future__ import annotations

import base64
import time

from app.services import totp

PW = "Long-enough-pass-1"


def test_codes_match_the_rfc_6238_vectors():
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert totp.code_at(secret, 59 // 30) == "287082" and totp.code_at(secret, 1111111109 // 30) == "081804"
    assert totp.match(secret, "287082", 0, now=59) == 1 and totp.match(secret, "287082", 1, now=59) is None


def _user(c, org_id, email="pat@e2e-test.dev", role="engineer"):
    uid = c.post("/v1/auth/users", json={"org_id": org_id, "email": email, "password": PW, "role": role}).json()["id"]
    token = c.post("/v1/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return uid, {"Authorization": f"Bearer {token}"}


def test_turning_it_on_then_signing_in(auth_client):
    c, org_id, _ = auth_client
    _, h = _user(c, org_id, role="viewer")  # read-only accounts must be able to protect themselves too
    s = c.post("/v1/auth/mfa/setup", headers=h).json()
    assert s["uri"].startswith("otpauth://totp/ProofOS:") and s["secret"] in s["uri"]
    now = int(time.time() // 30)
    assert c.post("/v1/auth/mfa/enable", headers=h, json={"password": "wrong-password-1", "code": totp.code_at(s["secret"], now)}).status_code == 400
    on = c.post("/v1/auth/mfa/enable", headers=h, json={"password": PW, "code": totp.code_at(s["secret"], now)}).json()
    assert on["enabled"] and len(on["recovery_codes"]) == 8

    login = lambda **x: c.post("/v1/auth/login", json={"email": "pat@e2e-test.dev", "password": PW, **x})  # noqa: E731
    assert login().json()["detail"] == "mfa_required"
    assert login(code="000000").json()["detail"] == "mfa_invalid"
    assert login(code=totp.code_at(s["secret"], now)).status_code == 401  # already used to turn it on
    assert login(code=totp.code_at(s["secret"], now + 1)).status_code == 200
    assert c.post("/v1/auth/login", json={"email": "pat@e2e-test.dev", "password": "nope-nope-nope"}).json()["detail"] == "bad credentials"
    rec = on["recovery_codes"][0]
    assert login(code=rec).status_code == 200 and login(code=rec).status_code == 401  # once only

    off = c.post("/v1/auth/mfa/disable", headers=h, json={"password": PW, "code": on["recovery_codes"][1]})
    assert off.status_code == 200 and login().status_code == 200


def test_only_an_admin_of_the_same_workspace_can_reset(auth_client):
    c, org_id, _ = auth_client
    uid, h = _user(c, org_id)
    s = c.post("/v1/auth/mfa/setup", headers=h).json()
    c.post("/v1/auth/mfa/enable", headers=h, json={"password": PW, "code": totp.code_at(s["secret"], int(time.time() // 30))})
    _, other = _user(c, org_id, "sam@e2e-test.dev")
    assert c.post(f"/v1/auth/users/{uid}/mfa-reset", headers=other).status_code == 403
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    assert c.post(f"/v1/auth/users/{uid}/mfa-reset", headers={"Authorization": f"Bearer {b['access_token']}"}).status_code == 404
    assert c.post(f"/v1/auth/users/{uid}/mfa-reset").status_code == 200
    assert c.post("/v1/auth/login", json={"email": "pat@e2e-test.dev", "password": PW}).status_code == 200


def test_guessing_codes_is_limited(auth_client):
    c, org_id, _ = auth_client
    _, h = _user(c, org_id)
    s = c.post("/v1/auth/mfa/setup", headers=h).json()
    c.post("/v1/auth/mfa/enable", headers=h, json={"password": PW, "code": totp.code_at(s["secret"], int(time.time() // 30))})
    from app.core import security

    codes = []
    for _ in range(10):
        security.login_limiter._hits.clear()  # as if each guess came from a new address
        codes.append(c.post("/v1/auth/login", json={"email": "pat@e2e-test.dev", "password": PW, "code": "000000"}).status_code)
    assert codes[-1] == 429


def _enrol(c, h):
    s = c.post("/v1/auth/mfa/setup", headers=h).json()
    return c.post("/v1/auth/mfa/enable", headers=h, json={"password": PW, "code": totp.code_at(s["secret"], int(time.time() // 30))})


def test_a_workspace_can_require_it(auth_client):
    c, org_id, _ = auth_client
    _, boss = _user(c, org_id, "boss@e2e-test.dev", "admin")
    _, worker = _user(c, org_id)
    assert c.post("/v1/auth/mfa/require", headers=boss, json={"required": True}).status_code == 409  # not before their own
    assert _enrol(c, boss).status_code == 200
    assert c.post("/v1/auth/mfa/require", headers=worker, json={"required": True}).status_code == 403
    assert c.post("/v1/auth/mfa/require", headers=boss, json={"required": True}).status_code == 200

    r = c.get("/v1/tickets", params={"org_id": org_id}, headers=worker)  # an open session is stopped too
    assert r.status_code == 403 and "multi-factor" in r.json()["detail"]
    assert c.get("/v1/auth/mfa", headers=worker).json()["must_enrol"] is True
    assert _enrol(c, worker).status_code == 200
    assert c.get("/v1/tickets", params={"org_id": org_id}, headers=worker).status_code == 200
    assert c.post("/v1/auth/mfa/disable", headers=worker, json={"password": PW, "code": "000000"}).status_code == 409
    # another workspace is not affected
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    assert c.get("/v1/auth/mfa", headers={"Authorization": f"Bearer {b['access_token']}"}).json()["required"] is False
