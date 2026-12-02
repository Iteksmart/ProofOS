"""Remote power: power on runs at once, power off needs approval, keep-on brings servers back after an outage."""
from __future__ import annotations

from tests.test_network_devices import _collector


def _tasks(c, col, agent):
    env = c.get(f"/v1/agent/power-tasks?device_id={col['id']}", headers=agent).json()
    assert env["envelope"]["purpose"] == "proofos.power.v1" and env["signature"]
    return env["envelope"]["tasks"]


def _report(c, col, agent, task, **result):
    r = c.post(f"/v1/agent/power-tasks/{task['task_id']}/result?device_id={col['id']}", headers=agent, json={"status": "success", **result})
    assert r.status_code == 200, r.text
    return r.json()


def test_redfish_on_now_off_with_approval(auth_client):
    c, org_id, _ = auth_client
    col, agent = _collector(c, org_id, "collector-pw")
    assert c.post("/v1/power/targets", json={"name": "esx-01", "method": "redfish", "collector_id": col["id"], "host": "10.0.0.50"}).status_code == 422
    t = c.post("/v1/power/targets", json={"name": "esx-01", "method": "redfish", "collector_id": col["id"], "host": "10.0.0.50",
                                         "username": "proofos", "password": "idrac-secret-1"}).json()
    assert "idrac-secret-1" not in str(c.get("/v1/power").json())
    first = _tasks(c, col, agent)
    assert first[0]["action"] == "status" and first[0]["password"] == "idrac-secret-1"  # credentials only to the collector
    _report(c, col, agent, first[0], power_state="off", detail="restore policy: AlwaysOff")

    on = c.post(f"/v1/power/targets/{t['id']}/action", json={"action": "on"}).json()
    assert on["status"] == "queued"
    task = _tasks(c, col, agent)[0]
    assert task["action"] == "on"
    _report(c, col, agent, task, power_state="on", detail="On accepted")
    assert c.get("/v1/power").json()["targets"][0]["state"] == "on"

    off = c.post(f"/v1/power/targets/{t['id']}/action", json={"action": "force_off"}).json()
    assert off["status"] == "awaiting_approval" and off["approval_id"]
    assert all(x["action"] != "force_off" for x in _tasks(c, col, agent))  # not sent before approval
    assert c.post(f"/v1/approvals/{off['approval_id']}/approve").status_code == 200
    assert any(x["action"] == "force_off" for x in _tasks(c, col, agent))

    cyc = c.post(f"/v1/power/targets/{t['id']}/action", json={"action": "cycle"}).json()
    c.post(f"/v1/approvals/{cyc['approval_id']}/deny", json={"reason": "not now"})
    recent = c.get("/v1/power").json()["targets"][0]["recent"]
    assert next(r for r in recent if r["action"] == "cycle")["status"] == "denied"
    whats = [p["what"] for p in c.get("/v1/proof?limit=30").json()]
    assert {"power.target.added", "power.requested", "power.success"} <= set(whats)


def test_keep_on_after_power_cut_and_wol(auth_client):
    c, org_id, _ = auth_client
    col, agent = _collector(c, org_id, "collector-pw2")
    t = c.post("/v1/power/targets", json={"name": "file-srv", "method": "redfish", "collector_id": col["id"], "host": "10.0.0.51",
                                         "username": "proofos", "password": "secret-2", "keep_on": True}).json()
    _report(c, col, agent, _tasks(c, col, agent)[0], power_state="off")  # found off after the outage
    alerts = [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "power.off"]
    assert len(alerts) == 1 and "switching it back on" in alerts[0]["message"]
    task = _tasks(c, col, agent)[0]
    assert task["action"] == "on"  # switched back on without anyone asking
    _report(c, col, agent, task, power_state="on")
    assert [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "power.off" and not a.get("acked")] == []

    assert c.post("/v1/power/targets", json={"name": "pc", "method": "wol", "collector_id": col["id"], "mac": "nope"}).status_code == 422
    w = c.post("/v1/power/targets", json={"name": "Reception PC", "method": "wol", "collector_id": col["id"], "mac": "00-1A-2B-3C-4D-5E",
                                         "broadcast": "192.168.1.255"}).json()
    assert w["mac"] == "00:1a:2b:3c:4d:5e"
    assert c.post(f"/v1/power/targets/{w['id']}/action", json={"action": "off"}).status_code == 422  # WoL can only switch on
    c.post(f"/v1/power/targets/{w['id']}/action", json={"action": "on"})
    wol = [x for x in _tasks(c, col, agent) if x["method"] == "wol"][0]
    assert wol["mac"] == "00:1a:2b:3c:4d:5e" and wol["broadcast"] == "192.168.1.255"

    other, other_agent = _collector(c, org_id, "collector-pw3")
    assert c.post(f"/v1/agent/power-tasks/{wol['task_id']}/result?device_id={other['id']}", headers=other_agent, json={"status": "success"}).status_code == 404
    org2 = c.post("/v1/auth/bootstrap", json={"name": "Power other"}).json()
    h2 = {"Authorization": f"Bearer {org2['access_token']}"}
    assert c.post(f"/v1/power/targets/{t['id']}/action", headers=h2, json={"action": "on"}).status_code == 404
