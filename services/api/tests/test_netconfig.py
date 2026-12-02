"""LLDP topology and SSH configuration backups for network devices."""
from __future__ import annotations

from tests.test_network_devices import SYSTEM, _collector, _ifs


def _add(c, col, hosts):
    r = c.post("/v1/network-devices", json={"collector_id": col["id"], "devices": [{"host": h} for h in hosts],
                                           "snmp": {"version": "2c", "community": "public-ro"}})
    assert r.status_code == 201, r.text
    return r.json()["added"]


def _poll(c, agent, col, nd, system, lldp):
    r = c.post(f"/v1/agent/netpolls/{nd['id']}/result?device_id={col['id']}", headers=agent,
               json={"reachable": True, "snmp_ok": True, "system": system, "interfaces": _ifs(), "lldp": lldp})
    assert r.status_code == 200, r.text


def test_lldp_topology_dedupes_links_and_shows_unmanaged(auth_client):
    c, org_id, _ = auth_client
    col, agent = _collector(c, org_id)
    core, access = _add(c, col, ["10.0.0.2", "10.0.0.3"])
    _poll(c, agent, col, core, {**SYSTEM, "name": "core-sw-01"},
          [{"local_port": "Gi1/0/1", "remote_name": "access-sw-02.corp.local", "remote_port": "Gi0/48"},
           {"local_port": "Gi1/0/24", "remote_name": "ap-lobby", "remote_port": "eth0", "remote_descr": "UniFi AP"}])
    _poll(c, agent, col, access, {**SYSTEM, "name": "access-sw-02"},
          [{"local_port": "Gi0/48", "remote_name": "core-sw-01", "remote_port": "Gi1/0/1"}])
    topo = c.get("/v1/network-devices/topology").json()
    labels = {n["id"]: n for n in topo["nodes"]}
    core_link = [l for l in topo["links"] if {labels[l["source"]]["label"], labels[l["target"]]["label"]} == {"core-sw-01", "access-sw-02"}]
    assert len(core_link) == 1  # reported by both switches, shown once
    unmanaged = [n for n in topo["nodes"] if n["kind"] == "unmanaged"]
    assert [n["label"] for n in unmanaged] == ["ap-lobby"]


def test_config_backup_cycle(auth_client):
    c, org_id, _ = auth_client
    col, agent = _collector(c, org_id)
    (sw,) = _add(c, col, ["10.0.0.9"])
    _poll(c, agent, col, sw, SYSTEM, [])
    key = c.get("/v1/network-devices/ssh-key").json()
    assert key["public_key"].startswith("ssh-rsa ") and "BEGIN" not in key["public_key"]
    assert c.post(f"/v1/network-devices/{sw['id']}/config-backup/run").status_code == 409  # not set up yet
    on = c.put(f"/v1/network-devices/{sw['id']}/config-backup", json={"username": "proofos-ro"}).json()
    assert on == {"enabled": True, "platform": "ios"}  # recognised from the Cisco description

    def tasks():
        env = c.get(f"/v1/agent/netconfig-tasks?device_id={col['id']}", headers=agent).json()
        assert env["envelope"]["purpose"] == "proofos.netconfig.v1" and env["signature"]
        return env["envelope"]["tasks"]

    t1 = tasks()
    assert len(t1) == 1 and t1[0]["commands"] == ["show running-config"] and "PRIVATE KEY" in t1[0]["private_key"]
    assert tasks() == []  # running: not handed out twice
    other, other_agent = _collector(c, org_id, "collector-x")
    assert c.post(f"/v1/agent/netconfig-tasks/{t1[0]['task_id']}/result?device_id={other['id']}", headers=other_agent,
                  json={"status": "success", "config": "x"}).status_code == 404
    cfg1 = "hostname core-sw-01\ninterface Gi1/0/1\n description uplink\n!\nend\n"
    r = c.post(f"/v1/agent/netconfig-tasks/{t1[0]['task_id']}/result?device_id={col['id']}", headers=agent,
               json={"status": "success", "config": cfg1, "host_key": "ssh-rsa AAAAhostkey1"})
    assert r.json()["status"] == "success"

    def run_now_and_report(payload):
        c.post(f"/v1/network-devices/{sw['id']}/config-backup/run")
        t = tasks()[0]
        assert t["host_key"] == "ssh-rsa AAAAhostkey1"  # pinned on first contact
        return c.post(f"/v1/agent/netconfig-tasks/{t['task_id']}/result?device_id={col['id']}", headers=agent, json=payload).json()

    assert run_now_and_report({"status": "success", "config": cfg1, "host_key": "ssh-rsa AAAAhostkey1"})["status"] == "unchanged"
    cfg2 = cfg1.replace(" description uplink", " description uplink to core\n shutdown")
    assert run_now_and_report({"status": "success", "config": cfg2, "host_key": "ssh-rsa AAAAhostkey1"})["status"] == "success"
    alerts = [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "network.config"]
    assert len(alerts) == 1 and "+2 / -1" in alerts[0]["message"]
    versions = c.get(f"/v1/network-devices/{sw['id']}/configs").json()["versions"]
    assert [v["status"] for v in versions] == ["success", "unchanged", "success"]
    latest = c.get(f"/v1/network-devices/{sw['id']}/configs/{versions[0]['id']}").json()
    assert "+ shutdown" in latest["diff"] and "- description uplink" in latest["diff"] and latest["config"] == cfg2

    assert run_now_and_report({"status": "failed", "error": "AuthenticationException: Authentication failed."})["status"] == "failed"
    fail = [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "network.config_backup"]
    assert len(fail) == 1 and "Authentication failed" in fail[0]["message"]
    whats = [p["what"] for p in c.get("/v1/proof?limit=30").json()]
    assert {"network.config.first_backup", "network.config.changed", "network.config.viewed"} <= set(whats)

    from app.core.db import SessionLocal
    from app.models.models import NetworkConfig

    with SessionLocal() as db:  # stored encrypted
        assert "hostname core-sw-01" not in (db.get(NetworkConfig, versions[0]["id"]).config or "")
    org2 = c.post("/v1/auth/bootstrap", json={"name": "Netcfg other"}).json()
    h2 = {"Authorization": f"Bearer {org2['access_token']}"}
    assert c.get(f"/v1/network-devices/{sw['id']}/configs/{versions[0]['id']}", headers=h2).status_code == 404
