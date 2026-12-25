"""SAML sign-in per workspace, against a provider that really signs its replies, and attempts to get in without one."""
from __future__ import annotations

import base64
import datetime as dt
import zlib
from urllib.parse import parse_qs, urlsplit

import pytest
from lxml import etree
from onelogin.saml2.constants import OneLogin_Saml2_Constants as C

from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models.models import Org, SsoConfig, SsoLogin, User
from app.services import saml
from tests.saml_idp import Idp

PW = "Long-enough-pass-1"
WEB = "http://localhost:5173"


@pytest.fixture(autouse=True)
def _roomy_limits(monkeypatch):
    from app.api import sso

    for limiter in (sso._start_limiter, sso._find_limiter, sso._reply_limiter):
        monkeypatch.setattr(limiter, "_hits", type(limiter._hits)(limiter._hits.default_factory))


def _person(org_id, email, role="engineer", **more):
    with SessionLocal() as db:
        db.add(User(org_id=org_id, email=email, hashed_password=hash_password(PW), role=role, **more))
        db.commit()


def _set_up(c, idp, headers=None, xml=None):
    c.post("/v1/sso/connection", headers=headers)
    r = c.put("/v1/sso/connection/provider", headers=headers, json={"metadata_xml": xml or idp.metadata()})
    assert r.status_code == 200, r.text
    return r.json()


def _begin(c, here, query=""):
    """Start a sign-in like a browser would, and return the request ID that reaches the provider."""
    r = c.get(urlsplit(here["login_url"]).path + query, follow_redirects=False)
    assert r.status_code == 303, r.text
    if not r.headers["location"].startswith("https://idp.example.test/sso?"):
        return None
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["RelayState"] == [saml.RELAY]
    request = etree.fromstring(zlib.decompress(base64.b64decode(q["SAMLRequest"][0]), -15))
    assert request.get("AssertionConsumerServiceURL") == here["acs_url"]
    return request.get("ID")


def _reply(c, here, encoded, relay=saml.RELAY):
    """Deliver a reply without cookies, as a page on the provider's site does."""
    kept = list(c.cookies.jar)
    c.cookies.clear()
    r = c.post(urlsplit(here["acs_url"]).path, data={"SAMLResponse": encoded, "RelayState": relay}, follow_redirects=False)
    for cookie in kept:
        c.cookies.jar.set_cookie(cookie)
    assert r.status_code == 303, r.text
    return r.headers["location"]


def _finish(c, location):
    assert location.startswith(f"{WEB}/v1/sso/saml/finish?id="), location
    return c.get(location.removeprefix(WEB), follow_redirects=False).headers["location"]


def _session(c, location):
    assert "#sso_token=" in location, location
    r = c.get("/v1/auth/me", headers={"Authorization": f"Bearer {location.split('#sso_token=')[1]}"})
    assert r.status_code == 200, r.text
    return r.json()


def _turn_on(c, idp, here, email, required=False):
    test = c.post("/v1/sso/connection/test").json()["url"]
    done = _finish(c, _reply(c, here, idp.reply(here, _begin(c, here, "?" + test.split("?")[1]), email)))
    assert "#sso_test=" in done, done
    r = c.patch("/v1/sso/connection", json={"enabled": True, "required": required})
    assert r.status_code == 200, r.text


@pytest.fixture
def ready(auth_client):
    """A workspace with single sign-on on and one engineer in it."""
    c, org_id, _ = auth_client
    idp, admin = Idp(), c.get("/v1/auth/me").json()["email"]
    tag = saml.uuid.uuid4().hex[:8]
    person = f"pat-{tag}@e2e-test.dev"
    _person(org_id, person)
    here = _set_up(c, idp)
    _turn_on(c, idp, here, admin)
    return c, org_id, idp, here, person, admin


def test_setup_test_turn_on_and_sign_in(auth_client):
    c, org_id, _ = auth_client
    assert c.get("/v1/sso/connection").json() == {"connected": False, "available": True}
    admin, idp = c.get("/v1/auth/me").json()["email"], Idp()
    here = c.post("/v1/sso/connection").json()
    assert c.post("/v1/sso/connection").json()["acs_url"] == here["acs_url"]  # a second click changes nothing
    assert c.post("/v1/sso/connection/test").status_code == 409
    here = _set_up(c, idp)
    assert here["provider"] == idp.entity_id and here["certificate_expires_at"] and not here["enabled"]
    assert c.patch("/v1/sso/connection", json={"enabled": True}).status_code == 409  # not tested
    assert _begin(c, here) is None  # not on yet: nobody is sent to the provider
    assert c.post("/v1/sso/saml/find", json={"email": admin}).status_code == 404

    test = "?" + c.post("/v1/sso/connection/test").json()["url"].split("?")[1]
    done = _finish(c, _reply(c, here, idp.reply(here, _begin(c, here, test), admin)))
    assert "#sso_test=" in done and "sso_token" not in done  # a test signs nobody in
    assert _begin(c, here, test) is None  # a test link works once
    state = c.get("/v1/sso/connection").json()
    assert state["tested_by"] == admin and not state["enabled"]
    assert c.patch("/v1/sso/connection", json={"required": True}).status_code == 409
    assert c.patch("/v1/sso/connection", json={"enabled": True}).json()["enabled"]

    assert c.post("/v1/sso/saml/find", json={"email": admin.upper()}).json()["url"] == urlsplit(here["login_url"]).path
    for how in ("assertion", "response"):  # Entra ID signs the assertion, others sign the whole reply
        me = _session(c, _finish(c, _reply(c, here, idp.reply(here, _begin(c, here), admin.upper(), signed=how))))
        assert me["email"] == admin
    assert c.get("/v1/sso/connection").json()["last_used_at"]
    meta = c.get(urlsplit(here["entity_id"]).path)
    assert etree.fromstring(meta.content).get("entityID") == here["entity_id"] and here["acs_url"] in meta.text


def test_email_can_come_as_an_attribute_but_name_id_wins(ready):
    c, _, idp, here, person, admin = ready
    assert _session(c, _finish(c, _reply(c, here, idp.reply(here, _begin(c, here), "00u1abc", attribute=person))))["email"] == person
    # People can often edit their own email attribute. It must never outrank who the provider says they are.
    assert _session(c, _finish(c, _reply(c, here, idp.reply(here, _begin(c, here), person, attribute=admin))))["email"] == person


def test_a_provider_only_reaches_its_own_workspace(ready):
    c, _, idp, here, person, admin = ready
    other = Idp("https://idp.example.test/other")
    tag = saml.uuid.uuid4().hex[:8]
    boss = f"boss-{tag}@e2e-test.dev"
    made = c.post("/v1/auth/bootstrap", json={"name": f"Other {tag}", "email": boss, "password": PW})
    assert made.status_code in (200, 201), made.text
    with SessionLocal() as db:
        db.get(Org, db.query(User).filter(User.email == boss).one().org_id).plan = "professional"
        db.commit()
    h = {"Authorization": f"Bearer {made.json()['access_token']}"}
    theirs = _set_up(c, other, h)
    assert theirs["acs_url"] != here["acs_url"] and theirs["entity_id"] != here["entity_id"]
    test = c.post("/v1/sso/connection/test", headers=h).json()["url"]
    _finish(c, _reply(c, theirs, other.reply(theirs, _begin(c, theirs, "?" + test.split("?")[1]), boss)))
    assert c.patch("/v1/sso/connection", headers=h, json={"enabled": True}).status_code == 200

    # Their provider vouches for our administrator, at their own address.
    assert "is%20not%20in%20this%20workspace" in _reply(c, theirs, other.reply(theirs, _begin(c, theirs), admin))
    # Their provider answers a sign-in of ours, at our address, also while claiming to be our provider.
    for issuer in (None, idp.entity_id):
        assert "not%20accepted" in _reply(c, here, other.reply(here, _begin(c, here), admin, issuer=issuer))
    # A good reply for our workspace, carried to theirs, and the other way round.
    ours = _begin(c, here)
    assert "#sso_error=" in _reply(c, theirs, idp.reply(here, ours, admin))
    assert "#sso_error=" in _reply(c, here, other.reply(theirs, _begin(c, theirs), boss))
    # Both workspaces at one provider: only the audience tells them apart.
    assert "not%20accepted" in _reply(c, here, idp.reply(here, _begin(c, here), admin, audience=theirs["entity_id"]))
    # One administrator never sees or changes the other's settings.
    assert c.get("/v1/sso/connection", headers=h).json()["provider"] == other.entity_id


@pytest.mark.parametrize("wrong", [
    {"signed": ""}, {"audience": ""}, {"inner_id": ""}, {"inner_id": "ONELOGIN_other"}, {"issuer": "https://idp.example.test/evil"},
    {"expires": -10}, {"old_algorithm": True}])
def test_bad_replies_are_refused_and_explained_to_the_administrator(ready, wrong):
    c, _, idp, here, _, admin = ready
    assert "not%20accepted" in _reply(c, here, idp.reply(here, _begin(c, here), admin, **wrong))
    assert c.get("/v1/sso/connection").json()["problem"]
    assert c.delete("/v1/sso/connection/problem").status_code == 200 and not c.get("/v1/sso/connection").json()["problem"]


def test_changed_or_wrapped_replies_are_refused(ready):
    c, _, idp, here, person, admin = ready
    rid = _begin(c, here)
    good = idp.reply(here, rid, person, raw=True)
    b64 = lambda xml: base64.b64encode(xml.encode()).decode()  # noqa: E731
    assert "not%20accepted" in _reply(c, here, b64(good.replace(person, admin)))  # the name changed after signing
    # Signature wrapping: the signed assertion stays in the file, a forged one is put before it, or around it.
    start, end = good.index("<saml:Assertion"), good.index("</saml:Assertion>") + len("</saml:Assertion>")
    signed = good[start:end]
    forged = idp.reply(here, rid, admin, signed="", raw=True)
    forged = forged[forged.index("<saml:Assertion"):forged.index("</saml:Assertion>") + len("</saml:Assertion>")]
    for xml in (good[:start] + forged + signed + good[end:], good[:start] + signed + forged + good[end:],
                good[:start] + forged.replace("</saml:Assertion>", signed + "</saml:Assertion>") + good[end:],
                good[:start] + forged + good[end:].replace("</samlp:Response>", f"<samlp:Extensions>{signed}</samlp:Extensions></samlp:Response>")):
        assert "not%20accepted" in _reply(c, here, b64(xml))
    # A comment that splits the name must not cut it short: this is one address, and nobody here has it.
    odd = idp.reply(here, rid, f"{admin}<!-- x -->.evil.example")
    assert "is%20not%20in%20this%20workspace" in _reply(c, here, odd)
    for xml in ('<!DOCTYPE a [<!ENTITY x "y">]>' + good, "<a", ""):
        assert "#sso_error=" in _reply(c, here, b64(xml))
    assert "#sso_error=" in _reply(c, here, "%%%")
    assert _session(c, _finish(c, _reply(c, here, b64(good))))["email"] == person  # the untouched one still works


def test_a_reply_works_once_for_our_own_request_in_the_same_browser(ready):
    c, _, idp, here, person, _ = ready
    encoded = idp.reply(here, _begin(c, here), person)
    location = _reply(c, here, encoded)
    assert "already%20used" in _reply(c, here, encoded)  # replayed
    # A stranger who is handed the link, or a victim lured into someone else's sign-in, has another cookie or none.
    mine = list(c.cookies.jar)
    for cookie in ({}, {"proofos_sso": "x" * 40}):
        c.cookies.clear()
        c.cookies.update(cookie)
        assert "not%20started%20in%20this%20browser" in _finish(c, location)
    c.cookies.clear()
    for cookie in mine:
        c.cookies.jar.set_cookie(cookie)
    assert _session(c, _finish(c, location))["email"] == person
    assert "#sso_error=" in _finish(c, location)
    # Unasked for: opened from the provider's app list. It is never accepted, it starts a sign-in of our own.
    assert _reply(c, here, idp.reply(here, "", person), relay="") == here["login_url"]
    # A provider that leaves the request ID out of replies to us gets an error, not an endless loop.
    assert "#sso_error=" in _reply(c, here, idp.reply(here, "", person))
    # Too slow.
    rid = _begin(c, here)
    with SessionLocal() as db:
        db.get(SsoLogin, rid).created_at = saml.now() - dt.timedelta(minutes=saml.LOGIN_MINUTES + 1)
        db.commit()
    assert "took%20too%20long" in _reply(c, here, idp.reply(here, rid, person))


def test_people_who_left_stay_out(ready):
    c, org_id, idp, here, person, _ = ready
    location = _reply(c, here, idp.reply(here, _begin(c, here), person))
    with SessionLocal() as db:  # turned off between the reply and the last step
        db.query(User).filter(User.email == person).one().disabled_at = saml.now()
        db.commit()
    assert "turned%20off" in _finish(c, location)
    assert "turned%20off" in _reply(c, here, idp.reply(here, _begin(c, here), person))
    assert c.post("/v1/sso/saml/find", json={"email": person}).json() == c.post("/v1/sso/saml/find", json={"email": "nobody@e2e-test.dev"}).json()


def test_required_closes_the_other_ways_in_but_not_for_administrators(ready, monkeypatch):
    c, org_id, idp, here, person, admin = ready
    login = lambda email, pw=PW: c.post("/v1/auth/login", json={"email": email, "password": pw})  # noqa: E731
    old = login(person)
    assert old.status_code == 200
    assert c.patch("/v1/sso/connection", json={"required": True}).json()["required"]
    assert c.get("/v1/auth/me", headers={"Authorization": f"Bearer {old.json()['access_token']}"}).status_code == 401  # signed out
    assert c.get("/v1/auth/me").status_code == 200  # the administrator is not
    refused = login(person)
    assert refused.status_code == 403 and "single sign-on" in refused.json()["detail"]
    assert login(person, "wrong-password-1").status_code == 401  # a stranger learns nothing
    spare = f"spare-{person}"
    _person(org_id, spare, "admin")
    assert login(spare).status_code == 200

    from app.api import sso
    from app.services import google_sso

    monkeypatch.setattr(google_sso, "configured", lambda: True)
    monkeypatch.setattr(google_sso, "exchange_code", lambda code: {"id_token": "x"})
    monkeypatch.setattr(google_sso, "verify_id_token", lambda t: {"email": person, "email_verified": True, "sub": "1"})
    r = c.get(f"/v1/sso/google/callback?code=a&state={'s' * 32}", headers={"Cookie": f"{sso._GOOGLE_STATE_COOKIE}={'s' * 32}"}, follow_redirects=False)
    assert "single%20sign-on" in r.headers["location"] and "sso_token" not in r.headers["location"]
    assert _session(c, _finish(c, _reply(c, here, idp.reply(here, _begin(c, here), person))))["email"] == person

    with SessionLocal() as db:  # the plan ends: nobody is locked out
        db.get(Org, org_id).plan = "essentials"
        db.commit()
    assert login(person).status_code == 200 and _begin(c, here) is None
    assert c.patch("/v1/sso/connection", json={"enabled": True}).status_code == 402
    off = c.patch("/v1/sso/connection", json={"enabled": False}).json()  # turning it off never needs a plan
    assert not off["enabled"] and not off["required"]


def test_new_certificate_and_new_provider(ready, monkeypatch):
    c, org_id, idp, here, person, _ = ready
    served = {"xml": idp.metadata()}
    fetched = []
    monkeypatch.setattr(saml, "fetch_metadata", lambda url: fetched.append(url) or served["xml"].encode())
    assert c.put("/v1/sso/connection/provider", json={"metadata_url": "https://idp.example.test/meta"}).json()["enabled"]  # the same provider stays on

    def age():
        with SessionLocal() as db:
            db.query(SsoConfig).filter(SsoConfig.org_id == org_id).one().metadata_at = saml.now() - dt.timedelta(hours=1)
            db.commit()

    idp.new_key()
    served["xml"] = idp.metadata()
    assert "not%20accepted" in _reply(c, here, idp.reply(here, _begin(c, here), person))  # read a moment ago, so not read again
    age()
    assert _session(c, _finish(c, _reply(c, here, idp.reply(here, _begin(c, here), person))))["email"] == person
    # Bad replies cannot make the server read the address over and over.
    before = len(fetched)
    for _ in range(3):
        _reply(c, here, idp.reply(here, _begin(c, here), person, signed=""))
    assert len(fetched) == before
    # Metadata that suddenly names another provider is not followed without an administrator.
    other = Idp("https://idp.example.test/other")
    served["xml"] = other.metadata()
    age()
    assert "not%20accepted" in _reply(c, here, other.reply(here, _begin(c, here), person))
    changed = c.put("/v1/sso/connection/provider", json={"metadata_xml": other.metadata()}).json()
    assert changed["provider"] == other.entity_id and not changed["enabled"] and not changed["tested_at"]  # must be tested again


def test_bad_metadata_is_refused(auth_client):
    c, _, _ = auth_client
    c.post("/v1/sso/connection")
    idp = Idp()
    good = idp.metadata()
    cases = ({}, {"metadata_url": "https://a.example", "metadata_xml": good}, {"metadata_xml": "hello"}, {"metadata_xml": '<!DOCTYPE x>' + good},
             {"metadata_xml": idp.metadata(sso="http://idp.example.test/sso")}, {"metadata_xml": idp.metadata(sso="javascript:alert(1)")},
             {"metadata_xml": good.replace(saml.REDIRECT, saml.POST)}, {"metadata_xml": good.replace("MII", "AAA")},
             {"metadata_xml": f'<md:EntitiesDescriptor xmlns:md="{C.NS_MD}">{good}{good}</md:EntitiesDescriptor>'},
             {"metadata_url": "http://idp.example.test/m"}, {"metadata_url": "https://127.0.0.1/m"}, {"metadata_url": "https://169.254.169.254/latest"})
    for body in cases:
        r = c.put("/v1/sso/connection/provider", json=body)
        assert r.status_code == 422, (body, r.text)
    assert not c.get("/v1/sso/connection").json()["provider"]


def test_only_administrators_and_removal(ready):
    c, org_id, _, here, person, _ = ready
    r = c.post("/v1/auth/login", json={"email": person, "password": PW})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    for method, path in (("GET", ""), ("POST", ""), ("PATCH", ""), ("DELETE", ""), ("PUT", "/provider"), ("POST", "/test"), ("DELETE", "/problem")):
        assert c.request(method, f"/v1/sso/connection{path}", headers=h, json={}).status_code == 403
    assert c.delete("/v1/sso/connection").json() == {"connected": False}
    assert c.get(urlsplit(here["entity_id"]).path).status_code == 404
    assert c.post("/v1/sso/connection").json()["acs_url"] != here["acs_url"]
    with SessionLocal() as db:
        db.get(Org, org_id).kind = "home"
        db.query(SsoConfig).filter(SsoConfig.org_id == org_id).delete()
        db.commit()
    assert c.post("/v1/sso/connection").status_code == 400
