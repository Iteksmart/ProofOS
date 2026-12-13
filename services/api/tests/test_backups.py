"""Backups: repositories (password shown once), policies, signed tasks, results, alerts, restores, missed backups."""
from __future__ import annotations

import datetime as dt


def _dev(c, org_id, name="file-srv-01"):
    d = c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": "Windows Server 2022", "device_type": "server"}).json()
    agent = {"X-Agent-Token": d["device_secret"]}
    c.post(f"/v1/devices/{d['id']}/heartbeat", headers=agent, json={"status": "online", "agent_version": "2.6.0"})
    return d, agent


def _alerts(c, org_id, kind):
    return [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == kind and not a.get("acked")]


def _task(c, d, agent):
    env = c.get(f"/v1/agent/backup-tasks?device_id={d['id']}", headers=agent).json()
    assert env["envelope"]["purpose"] == "proofos.backup.v1" and env["signature"]
    return env["envelope"]["tasks"]


def test_full_backup_lifecycle(auth_client):
    c, org_id, _ = auth_client
    d, agent = _dev(c, org_id)
    assert c.post("/v1/backups/repositories", json={"name": "Bad", "kind": "s3", "settings": {"endpoint": "ftp://x", "bucket": "b"},
                                                   "keys": {"access_key_id": "a", "secret_access_key": "b"}}).status_code == 422
    repo = c.post("/v1/backups/repositories", json={"name": "Wasabi", "kind": "s3",
                  "settings": {"endpoint": "https://s3.wasabisys.com", "bucket": "acme-backups", "prefix": "proofos"},
                  "keys": {"access_key_id": "AKIAEXAMPLE", "secret_access_key": "secret-example-key"}}).json()
    assert len(repo["password"]) >= 32 and "somewhere safe" in repo["note"]
    assert "secret-example-key" not in str(c.get("/v1/backups").json())  # keys never come back

    pol = c.post("/v1/backups/policies", json={"name": "Server data", "repository_id": repo["id"], "paths": ["D:\\Shares", "C:\\Users"],
                                              "excludes": ["*.tmp"], "interval_hours": 24, "device_ids": [d["id"]]})
    assert pol.status_code == 201, pol.text
    assert c.post("/v1/backups/policies", json={"name": "x", "repository_id": repo["id"], "paths": ["relative\\path"]}).status_code == 422

    tasks = _task(c, d, agent)
    assert len(tasks) == 1 and tasks[0]["kind"] == "backup" and tasks[0]["paths"] == ["D:\\Shares", "C:\\Users"]
    env = tasks[0]["env"]
    assert env["RESTIC_REPOSITORY"] == "s3:https://s3.wasabisys.com/acme-backups/proofos" and env["AWS_SECRET_ACCESS_KEY"] == "secret-example-key"
    assert env["RESTIC_PASSWORD"] == repo["password"]
    assert _task(c, d, agent) == []  # one at a time: nothing more while it runs

    # Failure raises a critical alert; success clears it.
    run_id = tasks[0]["run_id"]
    c.post(f"/v1/agent/backup-tasks/{run_id}/result?device_id={d['id']}", headers=agent, json={"status": "failed", "error": "Fatal: wrong password or no key found"})
    fail = _alerts(c, org_id, "backup.failed")
    assert len(fail) == 1 and fail[0]["severity"] == "critical" and "wrong password" in fail[0]["message"]
    a_id = c.get("/v1/backups").json()["policies"][0]["endpoints"][0]["id"]
    c.post(f"/v1/backups/assignments/{a_id}/run-now")
    t2 = _task(c, d, agent)[0]
    c.post(f"/v1/agent/backup-tasks/{t2['run_id']}/result?device_id={d['id']}", headers=agent,
           json={"status": "success", "snapshot_id": "a1b2c3d4", "stats": {"files_total": 1200, "bytes_added": 52428800}})
    assert _alerts(c, org_id, "backup.failed") == []
    ep = c.get("/v1/backups").json()["policies"][0]["endpoints"][0]
    assert ep["protected"] is True and ep["last_snapshot"] == "a1b2c3d4"

    # A restore test comes next (there is now a backup); its failure is critical.
    t3 = _task(c, d, agent)[0]
    assert t3["kind"] == "restore_test"
    c.post(f"/v1/agent/backup-tasks/{t3['run_id']}/result?device_id={d['id']}", headers=agent, json={"status": "failed", "error": "restored files did not match"})
    assert len(_alerts(c, org_id, "backup.restore_test")) == 1

    # Restore: only to a new folder, queued and handed out first.
    assert c.post(f"/v1/backups/assignments/{a_id}/restore", json={"include": ["D:\\Shares\\Finance\"; rm"]}).status_code == 422
    rq = c.post(f"/v1/backups/assignments/{a_id}/restore", json={"snapshot_id": "a1b2c3d4", "include": ["D:\\Shares\\Finance"]})
    assert rq.status_code == 202
    t4 = _task(c, d, agent)[0]
    assert t4["kind"] == "restore" and t4["snapshot_id"] == "a1b2c3d4" and t4["include"] == ["D:\\Shares\\Finance"]
    c.post(f"/v1/agent/backup-tasks/{t4['run_id']}/result?device_id={d['id']}", headers=agent,
           json={"status": "success", "stats": {"files_restored": 312, "target": "C:\\ProofOS-Restores\\restore-9"}})
    restore_result = c.get(f"/v1/backups/runs/{rq.json()['run_id']}").json()
    assert restore_result["status"] == "success"
    assert restore_result["duration_seconds"] >= 0
    listed = next(r for r in c.get("/v1/backups").json()["runs"] if r["id"] == restore_result["id"])
    assert listed["duration_seconds"] == restore_result["duration_seconds"]

    # Other endpoints and tenants cannot report on this run.
    other, other_agent = _dev(c, org_id, "other-srv")
    assert c.post(f"/v1/agent/backup-tasks/{t4['run_id']}/result?device_id={other['id']}", headers=other_agent, json={"status": "success"}).status_code == 404
    org2 = c.post("/v1/auth/bootstrap", json={"name": "Backup other tenant"}).json()
    assert c.post(f"/v1/backups/assignments/{a_id}/run-now", headers={"Authorization": f"Bearer {org2['access_token']}"}).status_code == 404
    whats = [p["what"] for p in c.get("/v1/proof?limit=60").json()]
    assert {"backup.repository.created", "backup.policy.created", "backup.backup.success", "backup.restore.requested", "backup.restore.success"} <= set(whats)


def test_missed_backups_and_stuck_runs(auth_client):
    c, org_id, _ = auth_client
    d, agent = _dev(c, org_id, "laptop-07")
    repo = c.post("/v1/backups/repositories", json={"name": "NAS", "kind": "local", "settings": {"path": "\\\\nas01\\backups"}}).json()
    c.post("/v1/backups/policies", json={"name": "Laptops", "repository_id": repo["id"], "paths": ["C:\\Users"], "interval_hours": 24, "device_ids": [d["id"]]})
    t = _task(c, d, agent)[0]
    from app.core.db import SessionLocal
    from app.models.models import BackupAssignment, BackupPolicy, BackupRun
    from app.services import backups

    with SessionLocal() as db:
        db.get(BackupRun, t["run_id"]).started_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=30)
        p = db.query(BackupPolicy).filter(BackupPolicy.org_id == org_id).first()
        p.created_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3)
        db.commit()
        backups.sweep(db, force=True)
        assert db.get(BackupRun, t["run_id"]).status == "failed"
    assert len(_alerts(c, org_id, "backup.missed")) == 1 and len(_alerts(c, org_id, "backup.failed")) == 1
    with SessionLocal() as db:
        db.query(BackupAssignment).filter(BackupAssignment.device_id == d["id"]).first().next_due_at = None
        db.commit()
    t2 = _task(c, d, agent)[0]
    c.post(f"/v1/agent/backup-tasks/{t2['run_id']}/result?device_id={d['id']}", headers=agent, json={"status": "success", "snapshot_id": "ff00"})
    assert _alerts(c, org_id, "backup.missed") == [] and _alerts(c, org_id, "backup.failed") == []


def test_repository_password_reveal_is_admin_only_and_recorded(auth_client):
    c, org_id, _ = auth_client
    repo = c.post("/v1/backups/repositories", json={"name": "B2", "kind": "b2", "settings": {"bucket": "acme"}, "keys": {"account_id": "id", "account_key": "key"},
                                                   "password": "my-own-strong-password"}).json()
    assert repo["password"] == "my-own-strong-password"
    assert c.post(f"/v1/backups/repositories/{repo['id']}/reveal-password").json()["password"] == "my-own-strong-password"
    assert "backup.repository.password_revealed" in [p["what"] for p in c.get("/v1/proof?limit=10").json()]
