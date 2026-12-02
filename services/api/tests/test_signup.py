"""Self-serve sign-up: shared workspace names, unique emails, and Google sign-in for people without an account."""
from __future__ import annotations

import datetime as dt
from urllib.parse import parse_qs, urlparse

import jwt


def test_workspace_names_may_repeat_but_emails_may_not(client):
    a = client.post("/v1/auth/bootstrap", json={"name": "Acme IT", "email": "owner-a@e2e-test.dev", "password": "a-strong-password-1"})
    b = client.post("/v1/auth/bootstrap", json={"name": "acme it", "email": "owner-b@e2e-test.dev", "password": "a-strong-password-2"})
    assert a.status_code == 201 and b.status_code == 201, b.text
    assert a.json()["org"]["id"] != b.json()["org"]["id"]  # separate tenants, never each other's token
    dup = client.post("/v1/auth/bootstrap", json={"name": "Other", "email": "OWNER-A@e2e-test.dev", "password": "a-strong-password-3"})
    assert dup.status_code == 409 and "already has a ProofOS account" in dup.json()["detail"]


def _google(monkeypatch, email, verified=True):
    from app.api import sso
    from app.services import google_sso

    monkeypatch.setattr(google_sso, "configured", lambda: True)
    monkeypatch.setattr(google_sso, "exchange_code", lambda code: {"id_token": "x"})
    monkeypatch.setattr(google_sso, "verify_id_token", lambda t: {"email": email, "email_verified": verified, "sub": "g-1"})
    monkeypatch.setattr(sso.settings, "web_url", "https://proofos.example.test")
    monkeypatch.setattr(sso.settings, "allow_bootstrap", True)


def _callback(client):
    client.cookies.set("proofos_google_state", "s" * 32)
    return client.get(f"/v1/sso/google/callback?code=abc&state={'s' * 32}", follow_redirects=False)


def test_new_google_user_creates_a_workspace(client, monkeypatch):
    from app.api import sso

    monkeypatch.setattr(sso, "_GOOGLE_STATE_COOKIE", "proofos_google_state")
    _google(monkeypatch, "New.Person@e2e-test.dev")
    r = _callback(client)
    assert r.status_code in (302, 307), r.text
    frag = parse_qs(urlparse(r.headers["location"]).fragment)
    offer = frag["google_signup"][0]
    assert frag["email"][0] == "new.person@e2e-test.dev"
    # The offer is not a login.
    assert client.get("/v1/auth/me", headers={"Authorization": f"Bearer {offer}"}).status_code == 401
    made = client.post("/v1/sso/google/signup", json={"signup_token": offer, "workspace_name": "Person's Shop"})
    assert made.status_code == 201, made.text
    me = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {made.json()['access_token']}"}).json()
    assert me["email"] == "new.person@e2e-test.dev" and me["role"] == "admin"
    # Next time Google signs them straight in.
    r2 = _callback(client)
    assert "#sso_token=" in r2.headers["location"]
    # The offer cannot create a second workspace for the same email.
    assert client.post("/v1/sso/google/signup", json={"signup_token": offer, "workspace_name": "Again"}).status_code == 409


def test_google_signup_rejects_bad_or_expired_offers(client, monkeypatch):
    from app.core.config import get_settings

    s = get_settings()
    expired = jwt.encode({"sub": "google-signup:x@e2e-test.dev", "email": "x@e2e-test.dev", "purpose": "google_signup",
                          "exp": dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)}, s.jwt_secret, algorithm=s.jwt_algo)
    r = client.post("/v1/sso/google/signup", json={"signup_token": expired, "workspace_name": "Nope"})
    assert r.status_code == 401 and "expired" in r.json()["detail"]
    login_like = jwt.encode({"sub": "1", "email": "x@e2e-test.dev", "exp": dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)},
                            s.jwt_secret, algorithm=s.jwt_algo)
    assert client.post("/v1/sso/google/signup", json={"signup_token": login_like, "workspace_name": "Nope"}).status_code == 401


def test_unverified_google_email_and_signup_disabled(client, monkeypatch):
    from app.api import sso

    monkeypatch.setattr(sso, "_GOOGLE_STATE_COOKIE", "proofos_google_state")
    _google(monkeypatch, "someone@e2e-test.dev", verified=False)
    assert _callback(client).status_code == 401
    _google(monkeypatch, "someone@e2e-test.dev")
    monkeypatch.setattr(sso.settings, "allow_bootstrap", False)
    r = _callback(client)
    assert "#sso_error=" in r.headers["location"] and "google_signup" not in r.headers["location"]
