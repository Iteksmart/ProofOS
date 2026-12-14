"""Home workspaces: chosen at sign-up, five free devices, grouped by person."""
from __future__ import annotations


def test_home_workspace_from_signup(client):
    made = client.post("/v1/auth/bootstrap", json={"name": "The Smiths", "kind": "home", "email": "home@e2e-test.dev", "password": "At least 12 characters!"})
    assert made.status_code == 201, made.text
    client.headers.update({"Authorization": f"Bearer {made.json()['access_token']}"})
    current = client.get("/v1/plans/current").json()
    assert current["kind"] == "home" and current["endpoint_limit"] == 25 and not current["trial"]["available"]
    first = client.post("/v1/home/devices", json={"name": "Mum-Laptop", "person": "Mum"})
    assert first.status_code == 201, first.text
    for n in range(24):
        assert client.post("/v1/home/devices", json={"name": f"PC-{n}"}).status_code == 201
    assert client.post("/v1/home/devices", json={"name": "One too many"}).status_code == 402
    out = client.get("/v1/home/summary").json()
    assert [p["name"] for p in out["people"]] == ["Household", "Mum"] and out["totals"]["warn"] == 25
    assert client.put(f"/v1/home/devices/{first.json()['id']}/person", json={"person": "Dad"}).json()["person"] == "Dad"


def test_business_is_the_default_and_bad_kinds_are_refused(client):
    made = client.post("/v1/auth/bootstrap", json={"name": "Acme IT"})
    client.headers.update({"Authorization": f"Bearer {made.json()['access_token']}"})
    assert client.get("/v1/plans/current").json()["kind"] == "business"
    assert client.post("/v1/auth/bootstrap", json={"name": "Nope", "kind": "school"}).status_code == 422


def test_estate_forecast_wifi_watch_and_digest(client):
    made = client.post("/v1/auth/bootstrap", json={"name": "The Joneses", "kind": "home", "email": "jones@e2e-test.dev", "password": "At least 12 characters!"})
    client.headers.update({"Authorization": f"Bearer {made.json()['access_token']}"})
    org_id = made.json()["org"]["id"]
    did = client.post("/v1/home/devices", json={"name": "Old-PC"}).json()["id"]
    assert client.put(f"/v1/home/devices/{did}/age", json={"purchase_year": 2018}).status_code == 200
    assert client.put(f"/v1/home/devices/{did}/age", json={"purchase_year": 1900}).status_code == 422
    assert client.get("/v1/home/summary").json()["forecast"]["replace_now"][0]["name"] == "Old-PC"
    item = client.post("/v1/home/items", json={"kind": "account", "title": "Electric <company>", "notes": "Paid monthly"})
    assert item.status_code == 201
    assert client.get("/v1/home/inventory.pdf").content.startswith(b"%PDF")
    assert client.delete(f"/v1/home/items/{item.json()['id']}").status_code == 200
    assert client.put("/v1/home/settings", json={"weekly_digest": True, "watch_network": True, "emergency_contact": "Aunt May"}).status_code == 200

    from app.core.db import SessionLocal
    from app.models.models import Alert, Org
    from app.services import discovery, home, home_digest, network_watch

    with SessionLocal() as db:
        sent = []
        assert home_digest.sweep(db, home.summary, lambda to, s, b: sent.append((to, b))) >= 1
        assert any(to == "jones@e2e-test.dev" and "Old-PC" in body for to, body in sent)
        assert home_digest.sweep(db, home.summary, lambda to, s, b: sent.append(to)) == 0
        org = db.get(Org, org_id)
        scans = [[{"ip": "192.168.1.2", "mac": "aa"}], [{"ip": "192.168.1.2", "mac": "aa"}, {"ip": "192.168.1.9", "mac": "bb"}]]
        original = discovery.parse_sweep
        try:
            from app.models.models import Script, ScriptRun

            script = Script(org_id=org_id, name=discovery.SWEEP_SCRIPT, body="x", version="1")
            db.add(script)
            db.flush()
            db.add(ScriptRun(org_id=org_id, device_id=did, script_id=script.id, status="completed"))
            db.commit()
            discovery.parse_sweep = lambda text: scans[0]
            assert network_watch.check(db, org) == 0  # the first scan only learns
            discovery.parse_sweep = lambda text: scans[1]
            assert network_watch.check(db, org) == 1
            assert network_watch.check(db, org) == 0
        finally:
            discovery.parse_sweep = original
        assert db.query(Alert).filter(Alert.org_id == org_id, Alert.kind == "home.new_device").count() == 1


def test_bedtime_help_button_and_new_apps(client):
    made = client.post("/v1/auth/bootstrap", json={"name": "The Lees", "kind": "home", "email": "lee@e2e-test.dev", "password": "At least 12 characters!"})
    client.headers.update({"Authorization": f"Bearer {made.json()['access_token']}"})
    org_id = made.json()["org"]["id"]
    did = client.post("/v1/home/devices", json={"name": "Kid-PC", "person": "Sam"}).json()["id"]
    body = {"start": 21, "end": 7, "utc_offset_minutes": 0}
    assert client.put(f"/v1/home/devices/{did}/bedtime", json=body).status_code == 200
    assert client.put(f"/v1/home/devices/{did}/bedtime", json={**body, "end": -1}).status_code == 422

    import datetime as dt

    from app.core.db import SessionLocal
    from app.models.models import Alert, Device
    from app.services import bedtime, home_apps

    night = dt.datetime(2026, 1, 1, 22, tzinfo=dt.timezone.utc)
    with SessionLocal() as db:
        device = db.get(Device, did)
        device.status, device.agent_exec_enabled = "online", True
        db.commit()
        assert bedtime.sweep(db, night.replace(hour=12)) == 0
        assert bedtime.sweep(db, night) == 1
        assert bedtime.sweep(db, night + dt.timedelta(minutes=5)) == 0
        assert "'" not in bedtime.command("Windows 11")  # the agent runs it in cmd
        home_apps.note_new(db, device, {}, {"software": [{"name": "Old"}]})
        home_apps.note_new(db, device, {"software": [{"name": "Old"}]}, {"software": [{"name": "Old"}, {"name": "NewGame"}]})
        db.commit()
        assert [a.message for a in db.query(Alert).filter(Alert.org_id == org_id, Alert.kind == "home.new_app")] == ["New on Kid-PC: NewGame."]

    assert client.post("/v1/home/items", json={"title": "   "}).status_code == 422
    path = client.post("/v1/home/help-link").json()["path"]
    token = path.split("#")[1]
    assert client.get("/v1/home/help-link").json()["path"] == path
    client.headers.pop("Authorization")
    assert client.post("/v1/home/help", json={"token": "x" * 30}).status_code == 401
    for _ in range(5):
        assert client.post("/v1/home/help", json={"token": token, "name": "Gran"}).status_code == 202
    assert client.post("/v1/home/help", json={"token": token}).status_code == 429
    with SessionLocal() as db:
        assert db.query(Alert).filter(Alert.org_id == org_id, Alert.kind == "home.help").count() == 5
