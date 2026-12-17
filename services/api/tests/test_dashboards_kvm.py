"""Custom dashboards and the embedded remote desktop."""
from __future__ import annotations


def test_dashboard_crud_and_data(auth_client):
    c, org_id, _ = auth_client
    device = c.post("/v1/devices", json={"org_id": org_id, "hostname": "dash-01", "os": "Ubuntu 24.04"}).json()
    c.post(f"/v1/devices/{device['id']}/heartbeat", headers={"X-Agent-Token": device["device_secret"]}, json={"agent_version": "2.6.2"})
    panels = [{"type": "fleet", "title": "Online", "stat": "online"},
              {"type": "query_count", "title": "Errors", "query": "severity:error", "minutes": 60},
              {"type": "metric", "title": "Queue", "name": "queue.depth", "minutes": 60},
              {"type": "monitors", "title": "Monitors"}]
    assert c.post("/v1/dashboards", json={"name": "Bad", "panels": [{"type": "query_count", "title": "x", "query": "nope:1"}]}).status_code == 422
    assert c.post("/v1/dashboards", json={"name": "Bad", "panels": [{"type": "sql", "title": "x"}]}).status_code == 422
    d = c.post("/v1/dashboards", json={"name": "NOC", "panels": panels})
    assert d.status_code == 201, d.text
    data = c.get(f"/v1/dashboards/{d.json()['id']}/data").json()
    assert [p["title"] for p in data["panels"]] == ["Online", "Errors", "Queue", "Monitors"]
    assert data["panels"][0]["data"]["count"] >= 1 and data["panels"][1]["data"]["count"] == 0
    assert data["panels"][2]["data"]["points"] == []
    assert c.put(f"/v1/dashboards/{d.json()['id']}", json={"name": "NOC 2", "panels": panels[:1]}).json()["name"] == "NOC 2"
    other = c.post("/v1/auth/bootstrap", json={"name": "Other dash tenant"}).json()
    assert c.get(f"/v1/dashboards/{d.json()['id']}/data", headers={"Authorization": f"Bearer {other['access_token']}"}).status_code == 404
    assert c.delete(f"/v1/dashboards/{d.json()['id']}").status_code == 204


def test_remote_desktop_link_and_url(auth_client, monkeypatch):
    from app.api import remote

    monkeypatch.setattr(remote.settings, "meshcentral_url", "https://mesh.example")
    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "kvm-01", "os": "Windows 11"}).json()
    s = c.post(f"/v1/remote/devices/{dev['id']}/remote-session", json={"kind": "kvm", "provider": "meshcentral"}).json()
    assert s["connect_url"] == "https://mesh.example/" and "Link this device" in s["note"]
    assert c.put(f"/v1/remote/devices/{dev['id']}/node", json={"remote_node_id": "x;alert(1)"}).status_code == 422
    assert c.put(f"/v1/remote/devices/{dev['id']}/node", json={"remote_node_id": "node//abc$DEF"}).status_code == 200
    s = c.post(f"/v1/remote/devices/{dev['id']}/remote-session", json={"kind": "kvm", "provider": "meshcentral"}).json()
    assert s["connect_url"] == "https://mesh.example/?viewmode=11&hide=31&gotonode=node%2F%2Fabc%24DEF"


def test_remote_desktop_and_files_use_expiring_links(auth_client, monkeypatch):
    from app.services import meshcentral

    calls = []

    def fake(command, timeout=10.0):
        calls.append(command)
        return {"url": "https://internal:8086/sharing?c=abc123", "publicid": "pub1"}

    monkeypatch.setattr(meshcentral, "_call", fake)
    for key, value in {"CONTROL_URL": "ws://mesh", "SERVICE_USER": "svc", "SERVICE_PASSWORD": "x", "PUBLIC_URL": "https://remote.example"}.items():
        monkeypatch.setenv(f"MESHCENTRAL_{key}", value)
    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "kvm-02", "os": "Windows 11"}).json()
    path = f"/v1/remote/devices/{dev['id']}/remote-session"
    desk = {"kind": "kvm", "provider": "meshcentral"}

    monkeypatch.setenv("MESHCENTRAL_ORG_IDS", "")
    assert c.post(path, json=desk).status_code == 403 and not calls  # closed until the workspace is listed
    monkeypatch.setenv("MESHCENTRAL_ORG_IDS", str(org_id))
    assert c.post(path, json=desk).status_code == 409 and not calls  # not linked yet
    assert c.put(f"/v1/remote/devices/{dev['id']}/node", json={"remote_node_id": "node//abc"}).status_code == 200

    for kind, protocol in (("kvm", 2), ("files", 4)):
        r = c.post(path, json={"kind": kind, "provider": "meshcentral"})
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["connect_url"] == "https://remote.example/sharing?c=abc123" and body["new_tab"] and body["token"] is None
        sent = calls[-1]
        assert sent["nodeid"] == "node//abc" and sent["p"] == protocol and sent["end"] - sent["start"] == 1800
        assert c.post(f"/v1/remote/{body['session_id']}/end").status_code == 200
        assert calls[-1] == {"action": "removeDeviceShare", "nodeid": "node//abc", "publicid": "pub1"}


def test_remote_session_from_a_ticket_leaves_a_summary_on_it(auth_client, monkeypatch):
    from app.services import meshcentral

    monkeypatch.setattr(meshcentral, "_call", lambda command, timeout=10.0: {"url": "https://internal/sharing?c=abc", "publicid": "pub2"})
    for key, value in {"CONTROL_URL": "ws://mesh", "SERVICE_USER": "svc", "SERVICE_PASSWORD": "x", "PUBLIC_URL": "https://remote.example"}.items():
        monkeypatch.setenv(f"MESHCENTRAL_{key}", value)
    c, org_id, _ = auth_client
    monkeypatch.setenv("MESHCENTRAL_ORG_IDS", str(org_id))
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "front-desk", "os": "Windows 11"}).json()
    other = c.post("/v1/devices", json={"org_id": org_id, "hostname": "back-office", "os": "Windows 11"}).json()
    for d in (dev, other):
        assert c.put(f"/v1/remote/devices/{d['id']}/node", json={"remote_node_id": "node//abc"}).status_code == 200
    made = c.post("/v1/tickets", json={"org_id": org_id, "title": "Printer missing", "device_id": dev["id"]})
    assert made.status_code in (200, 201), made.text
    tid = made.json()["id"]
    body = {"kind": "kvm", "provider": "meshcentral", "ticket_id": tid}
    assert c.post(f"/v1/remote/devices/{other['id']}/remote-session", json=body).status_code == 409
    assert c.post(f"/v1/remote/devices/{dev['id']}/remote-session", json={**body, "ticket_id": 999999}).status_code == 404
    opened = c.post(f"/v1/remote/devices/{dev['id']}/remote-session", json=body)
    assert opened.status_code == 201, opened.text
    assert c.get(f"/v1/tickets/{tid}/comments").json() == []
    ended = c.post(f"/v1/remote/{opened.json()['session_id']}/end", json={"summary": "Re-added the printer and printed a test page."})
    assert ended.status_code == 200, ended.text
    notes = c.get(f"/v1/tickets/{tid}/comments").json()
    assert len(notes) == 1 and not notes[0]["public"]
    for text in ("Remote support (screen) on front-desk", "Technician:", "Authorization:", "Re-added the printer"):
        assert text in notes[0]["body"]


def _mesh(monkeypatch, org_id):
    from app.services import meshcentral

    calls = []

    def fake(command, timeout=10.0):
        calls.append(command)
        return {"url": "https://internal/sharing?c=abc", "publicid": f"pub{len(calls)}"}

    monkeypatch.setattr(meshcentral, "_call", fake)
    for key, value in {"CONTROL_URL": "ws://mesh", "SERVICE_USER": "svc", "SERVICE_PASSWORD": "x", "PUBLIC_URL": "https://remote.example"}.items():
        monkeypatch.setenv(f"MESHCENTRAL_{key}", value)
    monkeypatch.setenv("MESHCENTRAL_ORG_IDS", str(org_id))
    return calls


def test_screen_and_files_are_approved_separately_and_revoke_cuts_the_link(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    calls = _mesh(monkeypatch, org_id)
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "jit-01", "os": "Windows 11"}).json()
    c.put(f"/v1/remote/devices/{dev['id']}/node", json={"remote_node_id": "node//abc"})
    made = c.post("/v1/auth/users", json={"org_id": org_id, "email": "second-jit@proofos.dev", "password": "a-long-test-password", "role": "manager"})
    assert made.status_code in (200, 201), made.text
    token = c.post("/v1/auth/login", json={"email": "second-jit@proofos.dev", "password": "a-long-test-password"}).json()["access_token"]
    second = {"Authorization": f"Bearer {token}"}
    tid = c.post("/v1/tickets", json={"org_id": org_id, "title": "Slow", "device_id": dev["id"]}).json()["id"]
    path = f"/v1/remote/devices/{dev['id']}/remote-session"
    screen = {"kind": "kvm", "provider": "meshcentral"}
    files = {"kind": "files", "provider": "meshcentral"}
    assert c.post(path, json=screen).status_code == 403

    grant = c.post("/v1/access", json={"capability": "desktop", "target_id": dev["id"], "ticket_id": tid, "reason": "look at the slow startup", "minutes": 5}).json()
    assert c.post(f"/v1/access/{grant['id']}/approve", headers=second).status_code == 200
    assert c.post(path, json=screen).status_code == 403  # approved for that ticket only
    denied = c.post(path, json={**files, "ticket_id": tid})
    assert denied.status_code == 403 and "file transfer" in denied.json()["detail"]  # screen approval is not file approval
    opened = c.post(path, json={**screen, "ticket_id": tid})
    assert opened.status_code == 201, opened.text
    assert calls[-1]["end"] - calls[-1]["start"] <= 300  # not longer than the 5-minute approval

    assert c.post(f"/v1/access/{grant['id']}/revoke", headers=second).status_code == 200
    assert calls[-1]["action"] == "removeDeviceShare"
    notes = c.get(f"/v1/tickets/{tid}/comments").json()
    assert len(notes) == 1 and "revoked or expired" in notes[0]["body"]
    assert c.post(f"/v1/remote/{opened.json()['session_id']}/end").status_code == 409


def test_link_past_its_time_is_closed_and_retried_if_meshcentral_is_down(auth_client, monkeypatch):
    import datetime as dt

    from app.core.db import get_db
    from app.main import app
    from app.models.models import RemoteSession
    from app.services import meshcentral, remote_support

    c, org_id, _ = auth_client
    _mesh(monkeypatch, org_id)
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "jit-02", "os": "Windows 11"}).json()
    c.put(f"/v1/remote/devices/{dev['id']}/node", json={"remote_node_id": "node//abc"})
    sid = c.post(f"/v1/remote/devices/{dev['id']}/remote-session", json={"kind": "kvm", "provider": "meshcentral"}).json()["session_id"]
    gen = app.dependency_overrides.get(get_db, get_db)()
    db = next(gen)
    assert remote_support.close_stale(db) == 0
    row = db.get(RemoteSession, sid)
    row.expires_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1)
    db.commit()

    def down(command, timeout=10.0):
        raise meshcentral.MeshError("down")

    monkeypatch.setattr(meshcentral, "_call", down)
    assert remote_support.close_stale(db) == 0
    db.expire_all()
    assert db.get(RemoteSession, sid).status == "active"  # not marked over while the link may still work
    monkeypatch.setattr(meshcentral, "_call", lambda command, timeout=10.0: {})
    assert remote_support.close_stale(db) == 1
    db.expire_all()
    assert db.get(RemoteSession, sid).status == "ended"


def test_file_checksums_come_from_the_computer_and_land_on_the_ticket(auth_client, monkeypatch):
    from app.core.db import get_db
    from app.main import app
    from app.models.models import Device, ScriptRun

    c, org_id, _ = auth_client
    _mesh(monkeypatch, org_id)
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "sum-01", "os": "Windows 11"}).json()
    c.put(f"/v1/remote/devices/{dev['id']}/node", json={"remote_node_id": "node//abc"})
    gen = app.dependency_overrides.get(get_db, get_db)()
    db = next(gen)
    db.get(Device, dev["id"]).agent_exec_enabled = True
    db.commit()
    tid = c.post("/v1/tickets", json={"org_id": org_id, "title": "Send installer", "device_id": dev["id"]}).json()["id"]
    path = f"/v1/remote/devices/{dev['id']}/remote-session"
    screen = c.post(path, json={"kind": "kvm", "provider": "meshcentral"}).json()["session_id"]
    assert c.post(f"/v1/remote/{screen}/checksums", json={"path": "C:\\a.txt"}).status_code == 409
    sid = c.post(path, json={"kind": "files", "provider": "meshcentral", "ticket_id": tid}).json()["session_id"]
    for bad in ("relative.txt", "C:\\a'; Remove-Item C:\\ -Recurse; '", "C:\\a\u2019; whoami", "C:\\a$(whoami).txt", "C:\\a\nwhoami"):
        assert c.post(f"/v1/remote/{sid}/checksums", json={"path": bad}).status_code == 422, bad
    queued = c.post(f"/v1/remote/{sid}/checksums", json={"path": "C:\\Temp\\setup.msi"})
    assert queued.status_code == 201, queued.text
    assert queued.json() == [{"path": "C:\\Temp\\setup.msi", "status": "waiting", "sha256": None}]
    run = db.query(ScriptRun).filter(ScriptRun.device_id == dev["id"]).order_by(ScriptRun.id.desc()).first()
    run.status, run.exit_code, run.output = "completed", 0, "AB" * 32 + "\n"
    db.commit()
    assert c.get(f"/v1/remote/{sid}/checksums").json()[0] == {"path": "C:\\Temp\\setup.msi", "status": "done", "sha256": "ab" * 32}
    assert c.post(f"/v1/remote/{sid}/end").status_code == 200
    notes = c.get(f"/v1/tickets/{tid}/comments").json()
    assert "SHA-256 of C:\\Temp\\setup.msi: " + "ab" * 32 in notes[0]["body"]
