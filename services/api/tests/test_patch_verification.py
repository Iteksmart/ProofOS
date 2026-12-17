"""An installer exiting 0 is not proof: a patch is confirmed only by a later complete scan."""
import datetime as dt

from app.core.db import SessionLocal
from app.models.models import Device, Patch, Script, ScriptRun
from app.services import patch_scan, patch_verify

NAME = "Security Update (KB5000001)"
STILL = "WU|KB5000001|Critical|Security Updates|Security Update\n" + patch_scan.COMPLETE_MARKER
CLEAR = patch_scan.COMPLETE_MARKER


def _setup(client, org_id, hostname):
    device = client.post("/v1/devices", json={"org_id": org_id, "hostname": hostname, "os": "Windows 11"}).json()
    with SessionLocal() as db:
        db.get(Device, device["id"]).agent_exec_enabled = True
        db.commit()
    made = client.post("/v1/patches", json={"org_id": org_id, "device_id": device["id"], "name": NAME, "category": "security",
                       "available_version": "KB5000001", "severity": "critical"}).json()
    assert client.patch(f"/v1/patches/{made['id']}/approve").status_code == 200
    run = client.post(f"/v1/patches/{made['id']}/deploy")
    assert run.status_code == 200, run.text
    return device["id"], {"X-Agent-Token": device["device_secret"]}, made["id"], run.json()["run_id"]


def _finish(client, agent, run_id, code, output):
    r = client.post(f"/v1/scripts/runs/{run_id}/complete", headers=agent, json={"exit_code": code, "output": output})
    assert r.status_code == 200, r.text


def _patch(pid):
    with SessionLocal() as db:
        p = db.get(Patch, pid)
        return p.status, p.verification


def _queued_scans(device_id):
    with SessionLocal() as db:
        return [r.id for r in db.query(ScriptRun).join(Script, Script.id == ScriptRun.script_id)
                .filter(ScriptRun.device_id == device_id, Script.name == "patch-scan", ScriptRun.status == "pending").all()]


def test_failed_install_is_failed_and_asks_for_no_scan(auth_client):
    client, org_id, _ = auth_client
    device_id, agent, pid, run_id = _setup(client, org_id, "verify-fail")
    _finish(client, agent, run_id, 1, "0x80070070 not enough space")
    assert _patch(pid) == ("failed", "")
    assert _queued_scans(device_id) == []


def test_successful_install_waits_for_a_scan_then_is_confirmed(auth_client):
    client, org_id, _ = auth_client
    device_id, agent, pid, run_id = _setup(client, org_id, "verify-ok")
    _finish(client, agent, run_id, 0, "installed 1 update(s); reboot required: False")
    assert _patch(pid) == ("installed", "awaiting_rescan")
    scans = _queued_scans(device_id)
    assert len(scans) == 1
    _finish(client, agent, scans[0], 0, CLEAR)
    assert _patch(pid) == ("installed", "confirmed")
    listed = client.get(f"/v1/patches?org_id={org_id}&device_id={device_id}").json()
    assert listed[0]["verification"] == "confirmed" and listed[0]["verified_at"]


def test_update_still_offered_after_install_is_a_failure(auth_client):
    client, org_id, _ = auth_client
    device_id, agent, pid, run_id = _setup(client, org_id, "verify-still")
    _finish(client, agent, run_id, 0, "done")
    _finish(client, agent, _queued_scans(device_id)[0], 0, STILL)
    assert _patch(pid) == ("failed", "still_offered")
    with SessionLocal() as db:
        assert db.query(Patch).filter(Patch.device_id == device_id).count() == 1


def test_partial_scan_confirms_nothing(auth_client):
    client, org_id, _ = auth_client
    device_id, agent, pid, run_id = _setup(client, org_id, "verify-partial")
    _finish(client, agent, run_id, 0, "done")
    _finish(client, agent, _queued_scans(device_id)[0], 0, patch_scan.PARTIAL_MARKER)
    assert _patch(pid) == ("installed", "awaiting_rescan")


def test_restart_needed_then_scan_after_the_restart(auth_client):
    client, org_id, _ = auth_client
    device_id, agent, pid, run_id = _setup(client, org_id, "verify-reboot")
    _finish(client, agent, run_id, 3010, "installer finished")
    assert _patch(pid) == ("installed", "reboot_pending")
    assert _queued_scans(device_id) == []
    with SessionLocal() as db:
        db.get(Device, device_id).reboot_required = False
        db.commit()
        patch_verify.sweep(db)  # flag is clear but no boot has been recorded since the install
    assert _patch(pid) == ("installed", "reboot_pending")
    with SessionLocal() as db:
        db.get(Device, device_id).patch_scan_valid_after = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=5)
        db.commit()
        patch_verify.sweep(db)
    assert _patch(pid) == ("installed", "awaiting_rescan")
    assert len(_queued_scans(device_id)) == 1


def test_still_offered_while_a_restart_is_pending_is_not_a_failure(auth_client):
    client, org_id, _ = auth_client
    device_id, agent, pid, run_id = _setup(client, org_id, "verify-held")
    _finish(client, agent, run_id, 0, "done")
    with SessionLocal() as db:
        db.get(Device, device_id).reboot_required = True
        db.commit()
    _finish(client, agent, _queued_scans(device_id)[0], 0, STILL)
    assert _patch(pid) == ("installed", "reboot_pending")
    with SessionLocal() as db:
        assert db.query(Patch).filter(Patch.device_id == device_id).count() == 1
