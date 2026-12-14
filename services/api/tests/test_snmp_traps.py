"""SNMP traps: port down raises an alert, port up clears it, signed source list, collector isolation."""
from __future__ import annotations

from tests.test_netconfig import _add
from tests.test_network_devices import _collector

DOWN = "1.3.6.1.6.3.1.1.5.3"
UP = "1.3.6.1.6.3.1.1.5.4"


def _trap(nd, oid, idx="7", name="Gi1/0/7"):
    return {"nd_id": nd["id"], "trap_oid": oid, "binds": {"1.3.6.1.2.1.2.2.1.1." + idx: idx, "1.3.6.1.2.1.2.2.1.2." + idx: name}}


def test_link_down_raises_and_link_up_clears(auth_client):
    c, org_id, _ = auth_client
    col, agent = _collector(c, org_id)
    nd = _add(c, col, ["10.9.0.2"])[0]
    r = c.post(f"/v1/agent/network-traps?device_id={col['id']}", headers=agent, json={"events": [_trap(nd, DOWN)]})
    assert r.status_code == 200 and r.json()["accepted"] == 1
    alerts = [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "network.link_down"]
    assert len(alerts) == 1 and "Gi1/0/7 went down" in alerts[0]["message"] and not alerts[0]["acked"]
    c.post(f"/v1/agent/network-traps?device_id={col['id']}", headers=agent, json={"events": [_trap(nd, UP)]})
    alerts = [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "network.link_down"]
    assert alerts and all(a["acked"] for a in alerts)
    log = c.get(f"/v1/network-devices/{nd['id']}/traps").json()
    assert [t["kind"] for t in log] == ["linkUp", "linkDown"]


def test_restart_and_unknown_traps_and_collector_isolation(auth_client):
    c, org_id, _ = auth_client
    col, agent = _collector(c, org_id)
    other, other_agent = _collector(c, org_id, "collector-02")  # one name per device
    nd = _add(c, col, ["10.9.0.3"])[0]
    c.post(f"/v1/agent/network-traps?device_id={col['id']}", headers=agent,
           json={"events": [{"nd_id": nd["id"], "trap_oid": "1.3.6.1.6.3.1.1.5.1", "binds": {}}, {"nd_id": nd["id"], "trap_oid": "1.3.6.1.4.1.9.9.9", "binds": {}}]})
    kinds = [a["kind"] for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json()]
    assert "network.restarted" in kinds
    # another collector cannot report traps for a device it does not manage
    r = c.post(f"/v1/agent/network-traps?device_id={other['id']}", headers=other_agent, json={"events": [_trap(nd, DOWN)]})
    assert r.status_code == 200 and r.json()["accepted"] == 0
    assert c.post(f"/v1/agent/network-traps?device_id={col['id']}", headers=agent, json={"events": "x"}).status_code == 422


def test_trap_source_list_is_signed_and_has_only_v2c_devices(auth_client):
    c, org_id, _ = auth_client
    col, agent = _collector(c, org_id)
    _add(c, col, ["10.9.0.4"])
    r = c.get(f"/v1/agent/trap-config?device_id={col['id']}", headers=agent)
    assert r.status_code == 200, r.text
    env = r.json()["envelope"]
    assert env["purpose"] == "proofos.traps.v1" and env["device_id"] == col["id"]
    assert env["devices"][0]["host"] == "10.9.0.4" and env["devices"][0]["community"] == "public-ro" and r.json()["signature"]
