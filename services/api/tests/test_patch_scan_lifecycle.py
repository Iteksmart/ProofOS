"""Patch scans whose agent never reports a result close with audit evidence."""

import datetime as dt

from app.core.db import SessionLocal
from app.models.models import ScriptRun
from app.services import agent_jobs, patch_scan


def endpoint(client, org_id, hostname):
    response = client.post("/v1/devices", json={"org_id": org_id, "hostname": hostname, "os": "Ubuntu"})
    assert response.status_code == 201
    device = response.json()
    return device["id"], {"X-Agent-Token": device["device_secret"]}


def queue(client, org_id, device_id):
    response = client.post(f"/v1/patches/scan?org_id={org_id}&device_id={device_id}")
    assert response.status_code == 200
    return response.json()["run_id"]


def get_run(client, run_id):
    return client.get(f"/v1/scripts/runs/{run_id}").json()


def test_rotate_interrupts_started_patch_scan_and_keeps_queued_scan(auth_client):
    client, org_id, _ = auth_client
    device_id, old_agent = endpoint(client, org_id, "re-enroll-scan")
    run_id = queue(client, org_id, device_id)
    queued_id = queue(client, org_id, device_id)
    assert client.post(f"/v1/agent/runs/{run_id}/start", headers=old_agent).status_code == 200
    captured = "Refreshing APT package indexes.\n"
    assert client.post(f"/v1/agent/runs/{run_id}/output", headers=old_agent, json={"chunk": captured}).status_code == 200

    rotation = client.post(f"/v1/devices/{device_id}/rotate-secret")
    assert rotation.status_code == 200
    new_agent = {"X-Agent-Token": rotation.json()["device_secret"]}
    stopped = get_run(client, run_id)
    assert stopped["status"] == "interrupted" and stopped["completed_at"]
    assert stopped["exit_code"] is None
    assert stopped["output"].startswith(captured) and patch_scan.REENROLLED_REASON in stopped["output"]
    assert get_run(client, queued_id)["status"] == "pending"
    assert client.get(f"/v1/agent/jobs?device_id={device_id}", headers=old_agent).status_code == 401
    jobs = client.get(f"/v1/agent/jobs?device_id={device_id}", headers=new_agent).json()["jobs"]
    assert [job["envelope"]["run_id"] for job in jobs] == [queued_id]

    late = {"exit_code": 0, "output": patch_scan.COMPLETE_MARKER}
    assert client.post(f"/v1/scripts/runs/{run_id}/complete", headers=new_agent, json=late).status_code == 409
    evidence = client.get(f"/v1/scripts/runs/{run_id}/evidence").json()
    assert evidence["signed_interruption_matches"] and evidence["signed_result_matches"] is False
    assert evidence["receipts"][-1]["body"]["what"] == "device.secret.rotated"


def test_only_overdue_scan_is_interrupted_by_deadline(auth_client):
    client, org_id, _ = auth_client
    device_id, agent = endpoint(client, org_id, "deadline-scan")
    expired = queue(client, org_id, device_id)
    in_grace = queue(client, org_id, device_id)
    queued = queue(client, org_id, device_id)
    unrelated = client.post(f"/v1/devices/{device_id}/command", json={"body": "hostname"}).json()["run_id"]
    for run_id in [expired, in_grace, unrelated]:
        assert client.post(f"/v1/agent/runs/{run_id}/start", headers=agent).status_code == 200

    now = dt.datetime.now(dt.timezone.utc)
    duration = dt.timedelta(seconds=agent_jobs.PATCH_SCAN_TIMEOUT)
    with SessionLocal() as db:
        old = now - duration - patch_scan.RESULT_GRACE - dt.timedelta(seconds=1)
        db.get(ScriptRun, expired).started_at = old
        db.get(ScriptRun, unrelated).started_at = old
        db.get(ScriptRun, in_grace).started_at = now - duration - dt.timedelta(seconds=1)
        db.commit()
        assert patch_scan.interrupt_overdue_scans(db, now) == 1
        assert patch_scan.interrupt_overdue_scans(db, now) == 0

    assert get_run(client, expired)["status"] == "interrupted"
    assert get_run(client, expired)["exit_code"] is None
    assert get_run(client, in_grace)["status"] == "running"
    assert get_run(client, unrelated)["status"] == "running"
    assert get_run(client, queued)["status"] == "pending"
    evidence = client.get(f"/v1/scripts/runs/{expired}/evidence").json()
    assert evidence["signed_interruption_matches"] and not evidence["signed_result_matches"]
    assert evidence["receipts"][-1]["body"]["what"] == "patch.scan.interrupted"
