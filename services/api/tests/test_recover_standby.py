"""Recover a service onto its standby: needs approval, restores into a new folder on the standby, nothing before approval."""
from __future__ import annotations

from tests.test_continuum import _dev


def _backed_up(c, org_id):
    src, a_src = _dev(c, org_id, "app-01")
    standby, a_sb = _dev(c, org_id, "app-02")
    repo = c.post("/v1/backups/repositories", json={"name": "NAS", "kind": "local", "settings": {"path": "/mnt/nas"}}).json()
    c.post("/v1/backups/policies", json={"name": "App", "repository_id": repo["id"], "paths": ["/srv/app"], "device_ids": [src["id"]]})
    t = c.get(f"/v1/agent/backup-tasks?device_id={src['id']}", headers=a_src).json()["envelope"]["tasks"][0]
    c.post(f"/v1/agent/backup-tasks/{t['run_id']}/result?device_id={src['id']}", headers=a_src, json={"status": "success", "snapshot_id": "abc123"})
    svc = c.post("/v1/continuum/services", json={"name": "Payroll", "tier": "warm", "rto_s": 900, "rpo_s": 86400, "device_ids": [src["id"]],
                                                "standby_device_id": standby["id"], "runbook": "Start the app."}).json()
    return svc, src, standby, a_sb


def test_recovery_needs_approval_then_restores_onto_the_standby(auth_client):
    c, org_id, _ = auth_client
    svc, src, standby, a_sb = _backed_up(c, org_id)
    plan = c.get(f"/v1/continuum/services/{svc['id']}/recovery").json()["plan"]
    assert plan["ready"] and plan["steps"][0]["snapshot_id"] == "abc123" and plan["standby"] == "app-02"

    r = c.post(f"/v1/continuum/services/{svc['id']}/recover")
    assert r.status_code == 202, r.text
    # nothing is sent to the standby before an admin approves
    assert c.get(f"/v1/agent/backup-tasks?device_id={standby['id']}", headers=a_sb).json()["envelope"]["tasks"] == []

    assert c.post(f"/v1/approvals/{r.json()['approval_id']}/approve").status_code == 200
    task = c.get(f"/v1/agent/backup-tasks?device_id={standby['id']}", headers=a_sb).json()["envelope"]["tasks"][0]
    assert task["kind"] == "restore" and task["snapshot_id"] == "abc123" and task["env"]["RESTIC_REPOSITORY"] == "/mnt/nas"
    done = c.post(f"/v1/agent/backup-tasks/{task['run_id']}/result?device_id={standby['id']}", headers=a_sb,
                  json={"status": "success", "snapshot_id": "abc123", "stats": {"files_restored": 12, "target": "/var/lib/proofos-restores/restore-9"}})
    assert done.status_code == 200, done.text
    runs = c.get(f"/v1/continuum/services/{svc['id']}/recovery").json()["runs"]
    assert runs[0]["status"] == "success" and runs[0]["target"].endswith("restore-9") and runs[0]["source"] == "app-01"
    whats = [p["what"] for p in c.get("/v1/proof?limit=60").json()]
    assert {"continuum.recovery.requested", "continuum.recovery.approved"} <= set(whats)


def test_denied_recovery_restores_nothing_and_blockers_are_explained(auth_client):
    c, org_id, _ = auth_client
    svc, src, standby, a_sb = _backed_up(c, org_id)
    ap = c.post(f"/v1/continuum/services/{svc['id']}/recover").json()["approval_id"]
    assert c.post(f"/v1/approvals/{ap}/deny").status_code == 200
    assert c.get(f"/v1/agent/backup-tasks?device_id={standby['id']}", headers=a_sb).json()["envelope"]["tasks"] == []
    # a service with no standby cannot be recovered, and no approval is created for it
    bare = c.post("/v1/continuum/services", json={"name": "Bare", "tier": "cold", "device_ids": [src["id"]]}).json()
    r = c.post(f"/v1/continuum/services/{bare['id']}/recover")
    assert r.status_code == 409 and "no standby" in r.json()["detail"]
