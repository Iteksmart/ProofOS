"""Agentless network devices: add via a collector, signed poll list, results, alerts that open and clear."""
from __future__ import annotations

from app.services import agent_jobs


def _collector(c, org_id, name="collector-01"):
    d = c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": "Ubuntu 24.04", "device_type": "server"}).json()
    agent = {"X-Agent-Token": d["device_secret"]}
    c.post(f"/v1/devices/{d['id']}/heartbeat", headers=agent, json={"status": "online", "agent_version": "2.5.0"})
    return d, agent


SYSTEM = {"name": "core-sw-01", "descr": "Cisco IOS Software, C2960X Software (C2960X-UNIVERSALK9-M), Version 15.2(7)E8",
          "object_id": "1.3.6.1.4.1.9.1.1208", "uptime": 8640000, "location": "Rack 2", "contact": "noc@example.com"}


def _ifs(gi2="up"):
    return [{"index": "1", "name": "Gi1/0/1", "alias": "uplink", "admin": "up", "oper": "up", "speed_bps": 1_000_000_000},
            {"index": "2", "name": "Gi1/0/2", "alias": "", "admin": "up", "oper": gi2, "speed_bps": 1_000_000_000},
            {"index": "3", "name": "Gi1/0/3", "alias": "", "admin": "down", "oper": "down", "speed_bps": None}]


def test_add_poll_alerts_and_recovery(auth_client):
    c, org_id, _ = auth_client
    col, agent = _collector(c, org_id)
    bad = c.post("/v1/network-devices", json={"collector_id": col["id"], "devices": [{"host": "10.0.0.2"}],
                                             "snmp": {"version": "3", "user": "mon", "auth_protocol": "SHA256", "auth_password": "short"}})
    assert bad.status_code == 422 and "at least 8" in bad.json()["detail"]
    assert c.post("/v1/network-devices", json={"collector_id": col["id"], "devices": [{"host": "10.0.0.2"}],
                                              "snmp": {"version": "3", "user": "mon", "auth_protocol": "MD5", "auth_password": "x" * 10}}).status_code == 422
    r = c.post("/v1/network-devices", json={"collector_id": col["id"], "devices": [{"host": "10.0.0.2"}, {"host": "10.0.0.3", "name": "edge-fw"}],
                                           "snmp": {"version": "3", "user": "mon", "auth_protocol": "SHA256", "auth_password": "authpass456",
                                                    "priv_protocol": "AES", "priv_password": "privpass456"}})
    assert r.status_code == 201, r.text
    sw, fw = r.json()["added"]
    assert "authpass456" not in r.text  # never sent back

    # The collector gets a signed list with the credentials; another device cannot.
    polls = c.get(f"/v1/agent/netpolls?device_id={col['id']}", headers=agent).json()
    assert polls["envelope"]["purpose"] == "proofos.netpoll.v1" and polls["signature"]
    items = {i["host"]: i for i in polls["envelope"]["devices"]}
    assert items["10.0.0.2"]["snmp"] == {"version": "3", "user": "mon", "auth_protocol": "SHA256", "auth_password": "authpass456",
                                         "priv_protocol": "AES", "priv_password": "privpass456"}
    other, other_agent = _collector(c, org_id, "collector-02")
    assert c.post(f"/v1/agent/netpolls/{sw['id']}/result?device_id={other['id']}", headers=other_agent, json={"reachable": True}).status_code == 404

    res = c.post(f"/v1/agent/netpolls/{sw['id']}/result?device_id={col['id']}", headers=agent,
                 json={"reachable": True, "latency_ms": 1.4, "snmp_ok": True, "system": SYSTEM, "interfaces": _ifs()})
    assert res.status_code == 200, res.text
    d = c.get(f"/v1/network-devices/{sw['id']}").json()
    assert d["name"] == "core-sw-01" and d["vendor"] == "Cisco" and d["uptime_s"] == 86400 and d["interfaces_up"] == 2
    assert [i["name"] for i in d["interfaces"]] == ["Gi1/0/1", "Gi1/0/2", "Gi1/0/3"]
    assert c.get(f"/v1/agent/netpolls?device_id={col['id']}", headers=agent).json()["envelope"]["devices"][0]["host"] == "10.0.0.3"  # sw not due again yet

    # A port in use goes down: one warning, not repeated; an admin-down port never alerts.
    for _ in range(2):
        c.post(f"/v1/agent/netpolls/{sw['id']}/result?device_id={col['id']}", headers=agent,
               json={"reachable": True, "snmp_ok": True, "system": SYSTEM, "interfaces": _ifs(gi2="down")})
    alerts = [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "network.interface"]
    assert len(alerts) == 1 and "Gi1/0/2 went down" in alerts[0]["message"]
    assert c.get(f"/v1/network-devices/{sw['id']}").json()["interfaces_down"] == 1
    c.post(f"/v1/agent/netpolls/{sw['id']}/result?device_id={col['id']}", headers=agent,
           json={"reachable": True, "snmp_ok": True, "system": SYSTEM, "interfaces": _ifs(gi2="up")})
    assert not [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "network.interface" and not a.get("acked")]

    # Unreachable: critical alert and offline; back: cleared and online.
    c.post(f"/v1/agent/netpolls/{fw['id']}/result?device_id={col['id']}", headers=agent, json={"reachable": False, "error": "no reply"})
    down = [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "network.unreachable" and not a.get("acked")]
    assert len(down) == 1 and down[0]["severity"] == "critical" and "edge-fw" in down[0]["message"]
    assert next(x for x in c.get("/v1/network-devices").json()["devices"] if x["id"] == fw["id"])["reachable"] is False
    c.post(f"/v1/agent/netpolls/{fw['id']}/result?device_id={col['id']}", headers=agent, json={"reachable": True, "latency_ms": 2.0})
    assert not [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "network.unreachable" and not a.get("acked")]

    # Tenants are separate; poll-now and removal work.
    other_org = c.post("/v1/auth/bootstrap", json={"name": "Netdev other tenant"}).json()
    assert c.get(f"/v1/network-devices/{sw['id']}", headers={"Authorization": f"Bearer {other_org['access_token']}"}).status_code == 404
    assert c.post(f"/v1/network-devices/{sw['id']}/poll-now").json()["queued"] is True
    assert c.delete(f"/v1/network-devices/{fw['id']}").status_code == 204
    assert [x["host"] for x in c.get("/v1/network-devices").json()["devices"]] == ["10.0.0.2"]


def test_collector_must_run_the_agent(auth_client):
    c, org_id, _ = auth_client
    bare = c.post("/v1/devices", json={"org_id": org_id, "hostname": "no-agent", "os": "Linux"}).json()
    r = c.post("/v1/network-devices", json={"collector_id": bare["id"], "devices": [{"host": "10.0.0.9"}], "snmp": {"version": "2c", "community": "public"}})
    assert r.status_code == 422 and "runs the ProofOS agent" in r.json()["detail"]


def test_vendor_recognition():
    from app.services.network_devices import vendor_for

    assert vendor_for("1.3.6.1.4.1.12356.101.1.1") == "Fortinet"
    assert vendor_for("1.3.6.1.4.1.41112.1.6") == "Ubiquiti"
    assert vendor_for("", "pfSense 2.7 FreeBSD") == "pfSense"
    assert vendor_for("1.3.6.1.4.1.999999.1") == ""


def test_snmp_failure_while_reachable_warns_and_clears(auth_client):
    c, org_id, _ = auth_client
    col, agent = _collector(c, org_id, "collector-snmp")
    nd = c.post("/v1/network-devices", json={"collector_id": col["id"], "devices": [{"host": "10.0.1.5"}], "snmp": {"version": "2c", "community": "public"}}).json()["added"][0]
    c.post(f"/v1/agent/netpolls/{nd['id']}/result?device_id={col['id']}", headers=agent, json={"reachable": True, "snmp_ok": False, "error": "no SNMP answer"})
    warn = [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "network.snmp" and not a.get("acked")]
    assert len(warn) == 1 and warn[0]["severity"] == "warning" and "SNMP does not" in warn[0]["message"]
    c.post(f"/v1/agent/netpolls/{nd['id']}/result?device_id={col['id']}", headers=agent, json={"reachable": True, "snmp_ok": True, "system": SYSTEM, "interfaces": []})
    assert not [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "network.snmp" and not a.get("acked")]
