"""Passkeys, with an authenticator that signs for real, and attempts to get in with a wrong, copied or borrowed one."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import struct

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

from app.api import passkeys as api
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models.models import Org, Passkey, PasskeyChallenge, SsoConfig, User
from app.services import passkeys
from app.services.passkeys import b64, unb64

PW = "Long-enough-pass-1"
HOST, ORIGIN = "localhost", "http://localhost:5173"
P = "/v1/auth/passkeys"


class Device:
    """A phone or security key holding one passkey."""

    def __init__(self, kind="es256"):
        self.key = {"es256": lambda: ec.generate_private_key(ec.SECP256R1()), "p384": lambda: ec.generate_private_key(ec.SECP384R1()), "eddsa": ed25519.Ed25519PrivateKey.generate,
                    "rs256": lambda: rsa.generate_private_key(65537, 2048), "rsa1024": lambda: rsa.generate_private_key(65537, 1024)}[kind]()
        self.alg = {"es256": -7, "p384": -7, "eddsa": -8}.get(kind, -257)
        self.id, self.count, self.handle = passkeys.secrets.token_bytes(32), 0, ""

    def _data(self, host, flags):
        return hashlib.sha256(host.encode()).digest() + struct.pack(">BI", flags, self.count)

    def create(self, options, *, origin=ORIGIN, host=HOST, flags=0x45, kind="webauthn.create", **client):
        self.handle = options["user"]["id"]
        der = self.key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        return {"id": b64(self.id), "user_handle": self.handle, "client_data": b64(json.dumps({"type": kind, "challenge": options["challenge"], "origin": origin, **client}).encode()),
                "authenticator_data": b64(self._data(host, flags) + bytes(16) + struct.pack(">H", len(self.id)) + self.id + b"\xa0"),
                "public_key": b64(der), "algorithm": self.alg, "name": "Phone"}

    def get(self, options, *, origin=ORIGIN, host=HOST, flags=0x05, kind="webauthn.get", **client):
        data = self._data(host, flags)
        client = json.dumps({"type": kind, "challenge": options["challenge"], "origin": origin, **client}).encode()
        signed = data + hashlib.sha256(client).digest()
        how = {-7: (ec.ECDSA(hashes.SHA256()),), -8: (), -257: (padding.PKCS1v15(), hashes.SHA256())}[self.alg]
        return {"id": b64(self.id), "client_data": b64(client), "authenticator_data": b64(data), "signature": b64(self.key.sign(signed, *how)), "user_handle": self.handle}


@pytest.fixture(autouse=True)
def _roomy_limits(monkeypatch):
    for limiter in (api._sign_in_limiter, api._password_limiter):
        monkeypatch.setattr(limiter, "_hits", type(limiter._hits)(limiter._hits.default_factory))


@pytest.fixture
def pat(auth_client):
    """An engineer with a password session."""
    c, org_id, _ = auth_client
    return _person(c, org_id)


def _person(c, org_id, role="engineer"):
    email = f"pk-{passkeys.secrets.token_hex(5)}@e2e-test.dev"
    with SessionLocal() as db:
        db.add(User(org_id=org_id, email=email, hashed_password=hash_password(PW), role=role))
        db.commit()
    return c, email, _password(c, email)


def _password(c, email):
    return {"Authorization": f"Bearer {c.post('/v1/auth/login', json={'email': email, 'password': PW}).json()['access_token']}"}


def _new(c, h, password=PW):
    return c.post(f"{P}/new", headers=h, json={"password": password})


def _add(c, h, device=None, **how):
    device = device or Device()
    r = c.post(P, headers=h, json=device.create(_new(c, h).json(), **how))
    return device, r


def _start(c):
    return c.post(f"{P}/sign-in/start").json()


def _come_in(c, device, options=None, **how):
    return c.post(f"{P}/sign-in", json=device.get(options or _start(c), **how))


@pytest.mark.parametrize("kind", ["es256", "eddsa", "rs256"])
def test_add_sign_in_and_remove(pat, kind):
    c, email, h = pat
    assert c.get(P, headers=h).json() == {"available": True, "needs_password": True, "passkeys": []}
    assert _new(c, h, "wrong").status_code == 400  # someone at an unlocked computer
    device, r = _add(c, h, Device(kind))
    assert r.status_code == 201, r.text
    options = _start(c)
    assert options["allowCredentials"] == [] and options["userVerification"] == "required" and options["rpId"] == HOST
    r = _come_in(c, device, options)
    assert r.status_code == 200, r.text
    mine = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert c.get("/v1/auth/me", headers=mine).json()["email"] == email
    listed = c.get(P, headers=mine).json()
    assert not listed["needs_password"] and listed["passkeys"][0]["last_used_at"]
    assert c.delete(f"{P}/{listed['passkeys'][0]['id']}", headers=mine).status_code == 200
    assert _come_in(c, device).status_code == 401


def test_it_is_a_second_factor(pat):
    c, _, h = pat
    device, _ = _add(c, h)
    with SessionLocal() as db:
        db.get(Org, c.get("/v1/auth/me", headers=h).json()["org_id"]).require_mfa = True
        db.commit()
    assert c.get("/v1/devices?org_id=1", headers=h).status_code == 403  # the password alone is not enough here
    assert _new(c, h).status_code == 403  # nor may it add a passkey to get around that
    r = _come_in(c, device).json()
    assert c.get("/v1/auth/me", headers={"Authorization": f"Bearer {r['access_token']}"}).status_code == 200


@pytest.mark.parametrize("wrong", [
    {"origin": "https://proofos-login.example"}, {"origin": "http://localhost:5173.evil.example"}, {"host": "evil.example"}, {"crossOrigin": True},
    {"flags": 0x01}, {"flags": 0x04}, {"kind": "webauthn.create"}])
def test_wrong_place_or_nobody_checked(pat, wrong):
    c, _, h = pat
    device, _ = _add(c, h)
    r = _come_in(c, device, **wrong)
    assert r.status_code == 401, r.text
    assert _come_in(c, device).status_code == 200
    adding = dict(wrong)
    if "flags" in adding:
        adding["flags"] |= 0x40
    if "kind" in adding:
        adding["kind"] = "webauthn.get"
    assert _add(c, h, **adding)[1].status_code == 400


def test_changed_replayed_or_borrowed_answers(pat):
    c, email, h = pat
    device, _ = _add(c, h)
    answer = device.get(_start(c))
    assert c.post(f"{P}/sign-in", json=answer).status_code == 200
    assert c.post(f"{P}/sign-in", json=answer).status_code == 401  # replayed
    # A signature by another key, for this passkey's ID.
    thief = Device()
    thief.id, thief.handle = device.id, device.handle
    assert _come_in(c, thief).status_code == 401
    # Anything changed after signing.
    for field in ("authenticator_data", "signature", "user_handle"):
        answer = device.get(_start(c))
        raw = bytearray(unb64(answer[field]))
        raw[-1] ^= 1
        assert c.post(f"{P}/sign-in", json={**answer, field: b64(bytes(raw))}).status_code == 401
    # A challenge this server never made, one that is too old, and one meant for adding a passkey.
    assert _come_in(c, device, {"challenge": b64(b"x" * 32)}).status_code == 401
    old = _start(c)
    with SessionLocal() as db:
        db.query(PasskeyChallenge).update({"created_at": passkeys.now() - dt.timedelta(minutes=passkeys.CHALLENGE_MINUTES + 1)})
        db.commit()
    assert _come_in(c, device, old).status_code == 401
    assert _come_in(c, device, {"challenge": _new(c, h).json()["challenge"]}).status_code == 401
    # An unknown passkey and a bad signature get the same answer.
    assert _come_in(c, Device()).status_code in (401, 422)
    stranger = Device()
    stranger.handle = device.handle
    assert _come_in(c, stranger).json() == _come_in(c, thief).json()
    for field in ("client_data", "authenticator_data", "signature", "id"):
        assert c.post(f"{P}/sign-in", json={**device.get(_start(c)), field: "!" * 40}).status_code == 401


def test_a_copied_key_is_refused(pat):
    c, _, h = pat
    device = Device()
    device.count = 5
    _add(c, h, device)
    device.count = 6
    assert _come_in(c, device).status_code == 200
    for behind in (6, 3, 0):
        device.count = behind
        r = _come_in(c, device)
        assert r.status_code == 401 and "copied" in r.json()["detail"]


def test_adding_is_strict(pat):
    c, email, h = pat
    device, r = _add(c, h)
    assert r.status_code == 201
    options = _new(c, h).json()
    assert [x["id"] for x in options["excludeCredentials"]] == [b64(device.id)] and options["user"]["id"] == device.handle
    assert email not in str(unb64(options["user"]["id"]))
    assert _add(c, h, device)[1].status_code == 400  # already added
    for kind in ("p384", "rsa1024"):
        assert _add(c, h, Device(kind))[1].status_code == 400
    mixed = Device("rs256")
    mixed.alg = -7
    assert _add(c, h, mixed)[1].status_code == 400
    other = Device()
    body = other.create(_new(c, h).json())
    assert c.post(P, headers=h, json={**body, "id": b64(b"y" * 32)}).status_code == 400  # not the ID the device made
    # Someone else's challenge.
    _, _, h2 = _person(c, c.get("/v1/auth/me", headers=h).json()["org_id"])
    assert c.post(P, headers=h2, json=Device().create(_new(c, h).json())).status_code == 400
    # Another person's passkey cannot be claimed or removed.
    assert _add(c, h2, device)[1].status_code == 400
    assert c.delete(f"{P}/{c.get(P, headers=h).json()['passkeys'][0]['id']}", headers=h2).status_code == 404
    for _ in range(passkeys.MAX_PER_PERSON - 1):
        api._password_limiter._hits.clear()
        assert _add(c, h)[1].status_code == 201
    api._password_limiter._hits.clear()
    assert _new(c, h).status_code == 409


def test_wrong_passwords_are_limited(pat):
    c, _, h = pat
    assert [_new(c, h, "guess").status_code for _ in range(9)][-1] == 429


def test_turned_off_removed_and_reset(auth_client):
    c, org_id, _ = auth_client
    _, email, h = _person(c, org_id)
    device, _ = _add(c, h)
    uid = c.get("/v1/auth/me", headers=h).json()["id"]
    assert c.post(f"/v1/auth/users/{uid}/deactivate", json={}).status_code == 200
    assert _come_in(c, device).status_code == 403
    assert c.post(f"/v1/auth/users/{uid}/activate", json={}).status_code == 200
    assert _come_in(c, device).status_code == 200
    r = c.post(f"/v1/auth/users/{uid}/mfa-reset")  # a lost phone
    assert r.json()["notes"] == ["1 passkey(s) removed."] and _come_in(c, device).status_code == 401
    device, r = _add(c, _password(c, email))
    assert r.status_code == 201
    assert c.request("DELETE", f"/v1/auth/users/{uid}", json={}).status_code == 200
    with SessionLocal() as db:
        assert db.query(Passkey).filter(Passkey.user_id == uid).count() == 0


def test_required_single_sign_on_wins_and_viewers_may_have_one(auth_client):
    c, org_id, _ = auth_client
    _, _, h = _person(c, org_id, "viewer")
    device, r = _add(c, h)
    assert r.status_code == 201
    with SessionLocal() as db:
        db.add(SsoConfig(org_id=org_id, key=passkeys.secrets.token_hex(16), enabled=True, required=True))
        db.commit()
    r = _come_in(c, device)
    assert r.status_code == 403 and "single sign-on" in r.json()["detail"]
    assert _new(c, h).status_code == 403 and not c.get(P, headers=h).json()["available"]


def test_not_offered_on_an_address_browsers_refuse(pat, monkeypatch):
    c, _, h = pat
    for url, ok in (("https://proofos.example.test", True), ("http://proofos.example.test", False), ("https://10.0.0.5", False), ("http://127.0.0.1:5173", False), ("", False)):
        monkeypatch.setattr(passkeys.get_settings(), "web_url", url)
        assert c.get(P, headers=h).json()["available"] is ok, url
        assert c.post(f"{P}/sign-in/start").status_code == (200 if ok else 400)
