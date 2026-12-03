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
