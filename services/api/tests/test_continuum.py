"""Continuum: Infrastructure DNA and drift, recovery plans, readiness, what-if, drills."""
from __future__ import annotations

import datetime as dt

GB = 1 << 30


def _dev(c, org_id, name, os_name="Ubuntu 24.04"):
    d = c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": os_name, "device_type": "server"}).json()
    agent = {"X-Agent-Token": d["device_secret"]}
    c.post(f"/v1/devices/{d['id']}/heartbeat", headers=agent, json={"status": "online", "agent_version": "2.6.1"})
    return d, agent


def _inv(c, d, agent, software, posture=None):
    r = c.post(f"/v1/devices/{d['id']}/inventory", headers=agent, json={
        "hostname": d["hostname"], "os": "Ubuntu 24.04", "hardware": {"logical_cores": 8, "memory_bytes": 32 * GB},
        "disks": [{"device": "/dev/sda1", "mountpoint": "/", "filesystem": "ext4", "total_bytes": 100 * GB, "free_bytes": 40 * GB}],
        "software": [{"name": n, "version": v} for n, v in software], "software_status": "complete", "posture": posture or {"firewall": True}})
    assert r.status_code == 200, r.text


def test_dna_versions_only_on_change_and_drift_alerts(auth_client):
    c, org_id, _ = auth_client
    d, agent = _dev(c, org_id, "api-01")
    _inv(c, d, agent, [("nginx", "1.24"), ("postgresql", "16.2")])
    _inv(c, d, agent, [("nginx", "1.24"), ("postgresql", "16.2")])  # nothing changed: no new version
    dna = c.get(f"/v1/continuum/dna/{d['id']}").json()
    assert len(dna["versions"]) == 1 and dna["manifest"]["apiVersion"] == "continuum.itechsmart.dev/v1alpha1"
    assert dna["manifest"]["spec"]["compute"] == {"cpuCores": 8, "memoryGiB": 32.0, "architecture": "", "hardware": ""}
    # Free space changes every hour and is not part of the blueprint; software and security changes are.
    _inv(c, d, agent, [("nginx", "1.26"), ("redis", "7.2")], posture={"firewall": False})
    dna = c.get(f"/v1/continuum/dna/{d['id']}").json()
    drift = dna["versions"][0]["drift"]
    assert drift["software_added"] == ["redis"] and drift["software_removed"] == ["postgresql"] and drift["software_changed"] == ["nginx 1.24 → 1.26"]
    assert "security" in drift["sections_changed"]
    alerts = [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "continuum.drift"]
    assert len(alerts) == 1 and "1 removed" in alerts[0]["message"]
    exp = c.get(f"/v1/continuum/dna/{d['id']}/export")
    assert exp.status_code == 200 and "attachment" in exp.headers["content-disposition"] and '"kind": "InfrastructureDNA"' in exp.text


def test_plans_readiness_what_if_and_drill(auth_client):
    c, org_id, _ = auth_client
    db1, a1 = _dev(c, org_id, "db-01")
    app1, a2 = _dev(c, org_id, "app-01")
    standby, _ = _dev(c, org_id, "app-02")
    for d, a in ((db1, a1), (app1, a2)):
        _inv(c, d, a, [("postgresql", "16")])

    db_svc = c.post("/v1/continuum/services", json={"name": "Database", "tier": "cold", "rto_s": 3600, "rpo_s": 86400, "device_ids": [db1["id"]],
                                                    "runbook": "1. Restore db-01 from the latest backup. 2. Start PostgreSQL. 3. Check replication."}).json()
    app_svc = c.post("/v1/continuum/services", json={"name": "Payroll app", "tier": "warm", "rto_s": 900, "rpo_s": 3600, "device_ids": [app1["id"]],
                                                     "standby_device_id": standby["id"], "depends_on": [db_svc["id"]], "runbook": ""}).json()
    assert c.post("/v1/continuum/services", json={"name": "Self", "depends_on": [999999]}).status_code == 404
    r = app_svc["readiness"]
    assert r["status"] == "not ready" and any("not backed up" in f for f in r["findings"]) and any("runbook" in f for f in r["findings"])

    # What if db-01 fails? The database and the app that depends on it stop; recover the database first.
    wi = c.post("/v1/continuum/what-if", json={"device_id": db1["id"]}).json()
    assert wi["order"] == ["Database", "Payroll app"] and wi["impacted"][1]["recovery"].startswith("Fail over to the standby app-02")

    # Back up db-01 and prove a restore: readiness goes up; then a drill measures recovery for real.
    repo = c.post("/v1/backups/repositories", json={"name": "NAS", "kind": "local", "settings": {"path": "/mnt/nas"}}).json()
    c.post("/v1/backups/policies", json={"name": "DB", "repository_id": repo["id"], "paths": ["/var/lib/postgresql"], "device_ids": [db1["id"]]})
    t = c.get(f"/v1/agent/backup-tasks?device_id={db1['id']}", headers=a1).json()["envelope"]["tasks"][0]
    c.post(f"/v1/agent/backup-tasks/{t['run_id']}/result?device_id={db1['id']}", headers=a1, json={"status": "success", "snapshot_id": "abc123"})
    t = c.get(f"/v1/agent/backup-tasks?device_id={db1['id']}", headers=a1).json()["envelope"]["tasks"][0]
    assert t["kind"] == "restore_test"
    c.post(f"/v1/agent/backup-tasks/{t['run_id']}/result?device_id={db1['id']}", headers=a1, json={"status": "success", "stats": {"files_verified": 20}})
    ready = next(s for s in c.get("/v1/continuum").json()["services"] if s["name"] == "Database")["readiness"]
    assert ready["status"] == "ready", ready

    started = c.post(f"/v1/continuum/services/{db_svc['id']}/drill")
    assert started.status_code == 202
    assert c.post(f"/v1/continuum/services/{db_svc['id']}/drill").status_code == 409  # one at a time
    t = c.get(f"/v1/agent/backup-tasks?device_id={db1['id']}", headers=a1).json()["envelope"]["tasks"][0]
    assert t["kind"] == "restore_test"
    c.post(f"/v1/agent/backup-tasks/{t['run_id']}/result?device_id={db1['id']}", headers=a1, json={"status": "success", "stats": {"files_verified": 20}})
    from app.core.db import SessionLocal
    from app.services import continuum

    with SessionLocal() as db:
        assert continuum.follow_drills(db) == 1
    last = next(s for s in c.get("/v1/continuum").json()["services"] if s["name"] == "Database")["last_drill"]
    assert last["status"] == "passed" and last["detail"]["measured_rto_seconds"] <= 3600 and last["detail"]["problems"] == []
    whats = [p["what"] for p in c.get("/v1/proof?limit=40").json()]
    assert {"continuum.service.created", "continuum.drill.started", "continuum.drill.passed", "continuum.dna.captured"} <= set(whats)

    org2 = c.post("/v1/auth/bootstrap", json={"name": "Continuum other"}).json()
    h2 = {"Authorization": f"Bearer {org2['access_token']}"}
    assert c.get(f"/v1/continuum/dna/{db1['id']}", headers=h2).status_code == 404
    assert c.post(f"/v1/continuum/services/{db_svc['id']}/drill", headers=h2).status_code == 404
