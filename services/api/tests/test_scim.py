"""SCIM provisioning, with the requests Entra ID and Okta really send."""
from __future__ import annotations

import datetime as dt

import pytest

from app.core.db import SessionLocal
from app.models.models import OnCallShift, ProofRecord, ScimConnection, Ticket, User
from app.services import scim

U, G = "/v1/scim/v2/Users", "/v1/scim/v2/Groups"
PW = "Long-enough-pass-1"


class Provider:
    def __init__(self, client, key):
        self.c, self.h = client, {"Authorization": f"Bearer {key}", "Content-Type": "application/scim+json"}

    def __call__(self, method, path, body=None, expect=200):
        r = self.c.request(method, path, json=body, headers=self.h)
        assert r.status_code == expect, r.text
        if r.status_code != 204:
            assert r.headers["content-type"].startswith("application/scim+json")
            return r.json()

    def add(self, email, **more):
        return self("POST", U, {"schemas": [scim.USER_URN], "userName": email, "active": True, **more}, 201)

    def patch(self, path, *ops, expect=200):
        return self("PATCH", path, {"schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"], "Operations": list(ops)}, expect)

    def group(self, name, *ids):
        return self("POST", G, {"displayName": name, "externalId": f"ext-{name}", "members": [{"value": i} for i in ids]}, 201)

    def find(self, email):
        return self("GET", f'{U}?filter=userName eq "{email}"')["Resources"]


@pytest.fixture
def idp(auth_client):
    c, org_id, _ = auth_client
    return Provider(c, c.post("/v1/scim/connection", json={"default_role": "engineer"}).json()["key"])


def _sign_in(c, email):
    """A signed-in session for someone who set a password."""
    from app.core.security import hash_password

    with SessionLocal() as db:
        db.query(User).filter(User.email == email).one().hashed_password = hash_password(PW)
        db.commit()
    r = c.post("/v1/auth/login", json={"email": email, "password": PW})
    return r.status_code, {"Authorization": f"Bearer {r.json().get('access_token')}"}


def _role(user_id):
    with SessionLocal() as db:
        return db.get(User, int(user_id)).role


def test_key_is_required_replaced_and_admin_only(auth_client):
    c, org_id, _ = auth_client
    first = c.post("/v1/scim/connection", json={}).json()["key"]
    assert c.get(U, headers={"Authorization": "Bearer pscim_wrong"}).json()["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]
    assert c.get(U).status_code == 401  # an administrator's own sign-in is not a provisioning key
    Provider(c, first)("GET", U)
    second = c.post("/v1/scim/connection", json={}).json()
    assert second["replaced"] and Provider(c, first)("GET", U, expect=401) and Provider(c, second["key"])("GET", U)
    assert c.get("/v1/auth/me", headers={"Authorization": f"Bearer {second['key']}"}).status_code == 401  # and it opens nothing else
    with SessionLocal() as db:
        assert second["key"] not in str(vars(db.query(ScimConnection).one()))
    c.post("/v1/auth/users", json={"org_id": org_id, "email": "m@e2e-test.dev", "password": PW, "role": "manager"})
    _, manager = _sign_in(c, "m@e2e-test.dev")
    assert c.get("/v1/scim/connection", headers=manager).status_code == 403
    assert c.post("/v1/scim/connection", headers=manager, json={}).status_code == 403


def test_entra_adds_changes_and_turns_off(idp, auth_client):
    c, org_id, _ = auth_client
    assert idp.find("ana@e2e-test.dev") == []
    ana = idp.add("Ana@E2E-test.dev", externalId="obj-1", displayName="Ana Silva", name={"givenName": "Ana", "familyName": "Silva"},
                  **{"urn:ietf:params:scim:schemas:extension:enterprise:2.0:User": {"department": "IT"}})
    assert ana["userName"] == "ana@e2e-test.dev" and ana["active"] and ana["externalId"] == "obj-1" and ana["name"]["familyName"] == "Silva"
    assert ana["meta"]["location"].endswith(f"{U}/{ana['id']}") and _role(ana["id"]) == "engineer"
    assert idp.find("ANA@e2e-test.dev")[0]["id"] == ana["id"]
    assert idp("GET", f'{U}?filter=externalId eq "obj-1"')["totalResults"] == 1
    assert idp("GET", f'{U}?filter=emails[type eq "work"].value eq "ana@e2e-test.dev"')["totalResults"] == 1
    status, session = _sign_in(c, "ana@e2e-test.dev")
    assert status == 200 and c.get("/v1/auth/me", headers=session).json()["display_name"] == "Ana Silva"
    with SessionLocal() as db:
        now = dt.datetime.now(dt.timezone.utc)
        db.add(OnCallShift(org_id=org_id, user_id=int(ana["id"]), starts_at=now, ends_at=now + dt.timedelta(hours=4)))
        db.add(Ticket(org_id=org_id, title="t", assignee="ana@e2e-test.dev", status="open"))
        db.commit()

    path = f"{U}/{ana['id']}"
    idp.patch(path, {"op": "Replace", "path": "name.familyName", "value": "Souza"}, {"op": "Add", "path": "userName", "value": "ana.souza@e2e-test.dev"},
              {"op": "Add", "path": 'phoneNumbers[type eq "work"].value', "value": "555"})
    with SessionLocal() as db:
        assert db.query(Ticket).filter_by(org_id=org_id).one().assignee == "ana.souza@e2e-test.dev"
    _, session = _sign_in(c, "ana.souza@e2e-test.dev")
    off = idp.patch(path, {"op": "Replace", "path": "active", "value": "False"})  # Entra sends text
    assert off["active"] is False and off["name"]["familyName"] == "Souza"
    assert c.get("/v1/auth/me", headers=session).status_code == 401 and _sign_in(c, "ana.souza@e2e-test.dev")[0] == 403
    with SessionLocal() as db:
        assert db.query(OnCallShift).one().ends_at.replace(tzinfo=dt.timezone.utc) <= dt.datetime.now(dt.timezone.utc)
    assert c.post(f"/v1/auth/users/{ana['id']}/activate").status_code == 409  # the identity provider decides
    assert idp.patch(path, {"op": "Replace", "path": "active", "value": "True"})["active"] is True
    assert _sign_in(c, "ana.souza@e2e-test.dev")[0] == 200
    with SessionLocal() as db:
        kinds = {w for (w,) in db.query(ProofRecord.what)}
    assert {"user.created", "user.deactivated", "user.reactivated", "user.email.changed"} <= kinds


def test_okta_put_and_patch_without_a_path(idp):
    bo = idp.add("bo@e2e-test.dev", displayName="Bo")
    path = f"{U}/{bo['id']}"
    assert idp("PUT", path, {**bo, "displayName": "Bo Li"})["displayName"] == "Bo Li"
    assert idp.patch(path, {"op": "replace", "value": {"active": False}})["active"] is False
    assert idp("PUT", path, {**bo, "active": True})["active"] is True
    assert idp("GET", path)["id"] == bo["id"]


def test_turned_off_by_hand_stays_off(idp, auth_client):
    c, *_ = auth_client
    cy = idp.add("cy@e2e-test.dev")
    path = f"{U}/{cy['id']}"
    c.post(f"/v1/auth/users/{cy['id']}/deactivate")
    assert idp.patch(path, {"op": "replace", "path": "active", "value": True})["active"] is False
    idp("DELETE", path, expect=204)
    assert idp.add("cy@e2e-test.dev")["active"] is False  # deleting and adding again is no way round it
    assert c.post(f"/v1/auth/users/{cy['id']}/activate").status_code == 200
    assert idp("GET", path)["active"] is True


def test_delete_turns_off_and_coming_back_starts_with_the_default_role(idp, auth_client):
    c, org_id, _ = auth_client
    di = idp.add("di@e2e-test.dev")
    c.patch(f"/v1/auth/users/{di['id']}/role", json={"role": "manager"})
    path = f"{U}/{di['id']}"
    idp("DELETE", path, expect=204)
    idp("GET", path, expect=404)
    idp("DELETE", path, expect=404)
    assert idp.find("di@e2e-test.dev") == [] and _sign_in(c, "di@e2e-test.dev")[0] == 403
    row = next(u for u in c.get(f"/v1/auth/users?org_id={org_id}").json() if u["email"] == "di@e2e-test.dev")
    assert row["disabled_at"] and row["scim_state"] == "deleted"  # history stays and an administrator can still see them
    back = idp("POST", U, {"userName": "di@e2e-test.dev", "active": False}, 201)
    assert back["id"] == di["id"] and back["active"] is False
    assert idp.patch(path, {"op": "replace", "path": "active", "value": True})["active"] is True
    idp("DELETE", path, expect=204)
    assert idp.add("di@e2e-test.dev")["active"] and _role(di["id"]) == "engineer"


def test_the_last_administrator_is_safe(idp, auth_client):
    c, org_id, _ = auth_client
    me = c.get("/v1/auth/me").json()
    path = f"{U}/{me['id']}"
    for method, body in (("PATCH", {"Operations": [{"op": "replace", "path": "active", "value": False}]}), ("PUT", {"userName": me["email"], "active": False}), ("DELETE", None)):
        assert "last administrator" in idp(method, path, body, 409)["detail"]
    viewers = idp.group("Viewers", str(me["id"]))
    second = c.post("/v1/auth/users", json={"org_id": org_id, "email": "boss@e2e-test.dev", "password": PW, "role": "admin"}).json()
    _, boss = _sign_in(c, "boss@e2e-test.dev")
    c.post(f"/v1/auth/users/{second['id']}/deactivate")
    assert c.patch(f"/v1/scim/connection/groups/{viewers['id']}", json={"role": "viewer"}).status_code == 400  # not to yourself
    with SessionLocal() as db:
        conn = db.query(ScimConnection).one()
        scim.group(db, conn, viewers["id"]).role = "viewer"
        db.commit()
        scim.sync_roles(db, conn, {me["id"]})
    assert _role(me["id"]) == "admin" and "last administrator" in c.get("/v1/scim/connection").json()["problem"]
    assert c.delete("/v1/scim/connection/problem").json()["ok"] and c.get("/v1/scim/connection").json()["problem"] == ""


def test_groups_decide_roles(idp, auth_client):
    c, *_ = auth_client
    ed, fay = idp.add("ed@e2e-test.dev"), idp.add("fay@e2e-test.dev")
    ops, leads = idp.group("Ops", ed["id"]), idp.group("Leads")
    idp("POST", G, {"displayName": "ops"}, 409)
    assert _role(ed["id"]) == "engineer"  # a group gives nothing until an administrator says so
    _, session = _sign_in(c, "ed@e2e-test.dev")
    c.patch(f"/v1/scim/connection/groups/{ops['id']}", json={"role": "auditor"})
    assert _role(ed["id"]) == "auditor" and c.get("/v1/auth/me", headers=session).status_code == 401
    c.patch(f"/v1/scim/connection/groups/{leads['id']}", json={"role": "manager"})
    gp = f"{G}/{leads['id']}"
    idp.patch(gp, {"op": "Add", "path": "members", "value": [{"value": ed["id"]}, {"value": fay["id"]}]})
    assert _role(ed["id"]) == _role(fay["id"]) == "manager"  # the highest wins
    r = c.patch(f"/v1/auth/users/{ed['id']}/role", json={"role": "admin"})
    assert r.status_code == 409 and "identity provider" in r.json()["detail"]
    assert idp("GET", f"{U}/{ed['id']}")["groups"] == [{"value": ops["id"], "display": "Ops"}, {"value": leads["id"], "display": "Leads"}]

    idp.patch(gp, {"op": "remove", "path": f'members[value eq "{ed["id"]}"]'})  # Okta
    idp.patch(gp, {"op": "Remove", "path": "members", "value": [{"value": fay["id"]}]})  # Entra
    assert _role(ed["id"]) == "auditor" and _role(fay["id"]) == "engineer"  # back to the default
    idp.patch(gp, {"op": "replace", "value": {"id": leads["id"], "displayName": "Team leads"}})
    idp.patch(gp, {"op": "replace", "path": "members", "value": [{"value": fay["id"]}]})
    got = idp("GET", gp)
    assert got["displayName"] == "Team leads" and [m["value"] for m in got["members"]] == [fay["id"]]
    assert "members" not in idp("GET", f'{G}?excludedAttributes=members&filter=displayName eq "Team leads"')["Resources"][0]
    assert idp("GET", f'{G}?filter=id eq "{leads["id"]}" and members eq "{fay["id"]}"')["totalResults"] == 1
    assert idp("GET", f'{G}?filter=id eq "{leads["id"]}" and members eq "{ed["id"]}"')["totalResults"] == 0
    idp("PUT", gp, {"displayName": "Team leads", "members": []})
    assert _role(fay["id"]) == "engineer"
    idp("DELETE", f"{G}/{ops['id']}", expect=204)
    assert _role(ed["id"]) == "engineer"


def test_workspaces_cannot_reach_each_other(idp, auth_client):
    c, *_ = auth_client
    mine = idp.add("mine@e2e-test.dev")
    team = idp.group("Team", mine["id"])
    other = c.post("/v1/auth/bootstrap", headers={"Authorization": ""}, json={"name": "Other Org"}).json()
    h = {"Authorization": f"Bearer {other['access_token']}"}
    theirs = Provider(c, c.post("/v1/scim/connection", headers=h, json={}).json()["key"])
    for path in (f"{U}/{mine['id']}", f"{G}/{team['id']}"):
        for method in ("GET", "PUT", "PATCH", "DELETE"):
            theirs(method, path, {"userName": "x@e2e-test.dev", "displayName": "x", "Operations": [{"op": "add", "path": "displayName", "value": "x"}]}, 404)
    assert theirs.find("mine@e2e-test.dev") == [] and theirs("GET", G)["totalResults"] == 0
    assert theirs("POST", U, {"userName": "mine@e2e-test.dev"}, 409)["scimType"] == "uniqueness"
    assert "mine@e2e-test.dev" in c.get("/v1/scim/connection", headers=h).json()["problem"]
    theirs("POST", G, {"displayName": "Grab", "members": [{"value": mine["id"]}]}, 400)
    assert c.patch(f"/v1/scim/connection/groups/{team['id']}", headers=h, json={"role": "admin"}).status_code == 404


def test_nobody_can_claim_a_platform_operator_address(idp, monkeypatch):
    monkeypatch.setenv("PROOFOS_PLATFORM_ADMINS", "operator@e2e-test.dev")
    idp("POST", U, {"userName": "Operator@e2e-test.dev"}, 409)
    gus = idp.add("gus@e2e-test.dev")
    idp.patch(f"{U}/{gus['id']}", {"op": "replace", "path": "userName", "value": "operator@e2e-test.dev"}, expect=409)
    assert idp("GET", f"{U}/{gus['id']}")["userName"] == "gus@e2e-test.dev"


def test_bad_requests_say_what_is_wrong(idp):
    hal = idp.add("hal@e2e-test.dev")
    assert idp("POST", U, {"userName": "not an email"}, 400)["scimType"] == "invalidValue"
    assert idp("POST", U, {"displayName": "x"}, 400)["scimType"] == "invalidValue"
    for bad in ('userName co "a"', 'userName eq "a" and', 'title eq "x"', "userName eq a", 'userName eq "a" or active eq "x"'):
        assert idp("GET", f"{U}?filter={bad}", expect=400)["scimType"] == "invalidFilter"
    path = f"{U}/{hal['id']}"
    for ops in ([{"op": "swap", "path": "active", "value": True}], [{"op": "replace", "path": "active", "value": "maybe"}], [{"op": "remove"}], [{"op": "remove", "path": "userName"}], []):
        idp.patch(path, *ops, expect=400)
    r = idp.c.post(U, headers=idp.h, content="{nope")
    assert r.status_code == 400 and r.json()["scimType"] == "invalidSyntax"
    idp("GET", f"{U}/abc", expect=404)


def test_paging_and_discovery(idp):
    for n in range(5):
        idp.add(f"p{n}@e2e-test.dev")
    page = idp("GET", f"{U}?startIndex=2&count=2")
    assert (page["totalResults"], page["startIndex"], page["itemsPerPage"]) == (6, 2, 2)  # five and the administrator
    assert idp("GET", f"{U}?count=0")["Resources"] == []
    assert idp("GET", "/v1/scim/v2/ServiceProviderConfig")["patch"]["supported"] is True
    assert {s["name"] for s in idp("GET", "/v1/scim/v2/Schemas")["Resources"]} == {"User", "Group"}
    assert idp("GET", f"/v1/scim/v2/Schemas/{scim.USER_URN}")["name"] == "User" and idp("GET", "/v1/scim/v2/ResourceTypes/Group")["endpoint"] == "/Groups"


def test_plan_stops_new_people_but_never_a_leaver(idp, auth_client):
    c, org_id, _ = auth_client
    ivy = idp.add("ivy@e2e-test.dev")
    from app.models.models import Org

    with SessionLocal() as db:
        db.get(Org, org_id).plan = "essentials"
        db.commit()
    idp("POST", U, {"userName": "new@e2e-test.dev"}, 403)
    assert idp.patch(f"{U}/{ivy['id']}", {"op": "replace", "path": "active", "value": False})["active"] is False
    assert c.post("/v1/scim/connection", json={}).status_code == 402


def test_disconnect_hands_people_back_to_administrators(idp, auth_client):
    c, *_ = auth_client
    jo, kim = idp.add("jo@e2e-test.dev"), idp.add("kim@e2e-test.dev")
    team = idp.group("Team", jo["id"])
    c.patch(f"/v1/scim/connection/groups/{team['id']}", json={"role": "manager"})
    idp.patch(f"{U}/{kim['id']}", {"op": "replace", "path": "active", "value": False})
    assert c.get("/v1/scim/connection").json()["people"] == 2
    assert c.delete("/v1/scim/connection").json() == {"connected": False}
    idp("GET", U, expect=401)
    assert _role(jo["id"]) == "manager"  # nobody loses access by surprise
    assert c.patch(f"/v1/auth/users/{jo['id']}/role", json={"role": "viewer"}).status_code == 200
    assert c.post(f"/v1/auth/users/{kim['id']}/activate").status_code == 200


def test_scheduler_lock_is_given_back_only_by_its_holder(monkeypatch):
    from app.services import push_bridge

    held = {push_bridge.LEADER_KEY: "someone-else"}

    class Fake:
        def eval(self, _script, _n, key, mine):
            return held.pop(key, None) if held.get(key) == mine else 0

    monkeypatch.setattr(push_bridge, "enabled", lambda: True)
    monkeypatch.setattr(push_bridge, "client", lambda: Fake())
    push_bridge.stop_leading()
    assert held
    held[push_bridge.LEADER_KEY] = push_bridge.PROCESS_ID
    push_bridge.stop_leading()
    assert not held
