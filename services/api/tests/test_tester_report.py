"""Regression coverage for the December 2–3 pilot tester report."""
import datetime as dt
import json

from app.core.db import SessionLocal
from app.models.models import Alert, Device, ProofRecord, RecoveryObservation, RecoveryPolicy, ScriptRun
from app.services import anomaly, command_vault, patch_scan, storage, vybe


def endpoint(c, org_id, name="pilot-linux"):
    response = c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": "Ubuntu 22.04"})
    assert response.status_code == 201, response.text
    dev = response.json()
    return dev, {"X-Agent-Token": dev["device_secret"]}


def test_patch_compliance_requires_fresh_successful_inventory(auth_client):
    c, org_id, _ = auth_client
    dev, agent = endpoint(c, org_id)
    endpoint(c, org_id, "awaiting-agent")
    c.post(f"/v1/devices/{dev['id']}/heartbeat", headers=agent, json={"agent_version": "2.6.2"})
    report = lambda: c.get("/v1/patching/compliance").json()
    assert report()["compliance_rate"] is None
    run = c.post(f"/v1/patches/scan?org_id={org_id}&device_id={dev['id']}").json()
    assert "apt-get update" in run["command"]
    c.post(f"/v1/scripts/runs/{run['run_id']}/complete", headers=agent, json={"exit_code": 0, "output": "Listing... Done\n"})
    assert report()["assessed_devices"] == 0
    run = c.post(f"/v1/patches/scan?org_id={org_id}&device_id={dev['id']}").json()
    c.post(f"/v1/scripts/runs/{run['run_id']}/complete", headers=agent, json={"exit_code": 0, "output": "Listing... Done\n" + patch_scan.COMPLETE_MARKER})
    assert report()["compliant_devices"] == 1
    assert report()["unassessed_devices"] == 1
    assert report()["compliance_rate"] == .5
    with SessionLocal() as db:
        db.get(ScriptRun, run["run_id"]).completed_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)
        db.commit()
    assert report()["compliant_devices"] == 0

    run = c.post(f"/v1/patches/scan?org_id={org_id}&device_id={dev['id']}").json()
    output = "curl/noble-security 8.5.0-2 amd64 [upgradable from: 8.5.0-1]\n" + patch_scan.COMPLETE_MARKER
    assert c.post(f"/v1/scripts/runs/{run['run_id']}/complete", headers=agent, json={"exit_code": 0, "output": output}).status_code == 200
    coverage = report()
    assert coverage["assessed_devices"] == 1
    assert coverage["pending_patches"] == 1
    assert coverage["compliance_rate"] == 0


def test_reenrollment_requires_a_patch_scan_on_the_current_agent(auth_client):
    c, org_id, _ = auth_client
    dev, agent = endpoint(c, org_id)
    device_id = dev["id"]
    heartbeat = f"/v1/devices/{device_id}/heartbeat"
    assert c.post(heartbeat, headers=agent, json={"agent_version": "2.6.6"}).status_code == 200

    def scan_with(headers, output):
        run = c.post(f"/v1/patches/scan?org_id={org_id}&device_id={device_id}")
        assert run.status_code == 200, run.text
        run_id = run.json()["run_id"]
        assert c.post(f"/v1/agent/runs/{run_id}/start", headers=headers).status_code == 200
        completed = c.post(f"/v1/scripts/runs/{run_id}/complete", headers=headers,
                           json={"exit_code": 0, "output": output + "\n" + patch_scan.COMPLETE_MARKER})
        assert completed.status_code == 200, completed.text
        return run_id

    report = lambda: c.get("/v1/patching/compliance").json()
    previous_run = scan_with(agent, "Listing... Done")
    assert report()["compliance_rate"] == 1.0

    rotation = c.post(f"/v1/devices/{device_id}/rotate-secret")
    assert rotation.status_code == 200
    new_agent = {"X-Agent-Token": rotation.json()["device_secret"]}
    assert c.post(heartbeat, headers=new_agent, json={"agent_version": "2.6.6"}).status_code == 200
    after_rotation = report()
    assert after_rotation["assessed_devices"] == 0 and after_rotation["compliance_rate"] is None
    assert after_rotation["devices"][0]["scan_run_id"] == previous_run
    assert after_rotation["devices"][0]["scan_reason"] == "previous_endpoint_state"
    assert c.get(f"/v1/scripts/runs/{previous_run}/evidence").json()["signed_result_matches"]

    current_run = scan_with(new_agent, "zip/noble-security 3.0-13ubuntu0.3 amd64 [upgradable from: 3.0-13ubuntu0.2]")
    current = report()
    assert current["compliance_rate"] == 0 and current["pending_patches"] == 1
    assert current["devices"][0]["scan_run_id"] == current_run
    assert current["devices"][0]["scan_state"] == "assessed" and current["devices"][0]["scan_reason"] is None

    rebooted_at = dt.datetime.now(dt.timezone.utc).isoformat()
    inventory = f"/v1/devices/{device_id}/inventory"
    assert c.post(inventory, headers=new_agent, json={"hardware": {"boot_time": rebooted_at}}).status_code == 200
    assert report()["assessed_devices"] == 0
    # An old or incomplete snapshot cannot restore a scan from before that boot.
    assert c.post(inventory, headers=new_agent, json={"hardware": {"boot_time": ""}}).status_code == 200
    assert report()["devices"][0]["scan_reason"] == "previous_endpoint_state"


def test_storage_counts_btrfs_backing_capacity_once():
    disks = [{"device": f"/dev/vda1[{sub}]", "mountpoint": mount, "filesystem": "btrfs", "total_bytes": 150 << 30, "free_bytes": 148 << 30}
        for sub, mount in [("/@", "/"), ("/@home", "/home"), ("/@logs", "/var/log"), ("/@home", "/home")]]
    volumes = storage.unique_volumes(disks)
    assert len(volumes) == 1
    assert sum(d["total_bytes"] for d in volumes) == 150 << 30


def test_failed_third_party_repo_retains_update_candidates_without_claiming_compliance(auth_client):
    c, org_id, _ = auth_client
    dev, agent = endpoint(c, org_id)
    c.post(f"/v1/devices/{dev['id']}/heartbeat", headers=agent, json={"agent_version": "2.6.4"})
    run = c.post(f"/v1/patches/scan?org_id={org_id}&device_id={dev['id']}").json()
    run_id = run["run_id"]
    pending = c.get(f"/v1/agent/jobs?device_id={dev['id']}", headers=agent).json()["jobs"]
    envelope = next(job["envelope"] for job in pending if job["envelope"]["run_id"] == run_id)
    assert envelope["timeout_s"] == 3600
    assert c.post(f"/v1/agent/runs/{run_id}/start", headers=agent).status_code == 200
    assert c.get("/v1/patching/compliance").json()["devices"][0]["scan_state"] == "running"
    output = "E: Failed to fetch https://deb.nodesource.com/node_24.x: proxy unavailable\nListing... Done\nopenssl/noble-security 3.0.13-0ubuntu3.5 amd64 [upgradable from: 3.0.13-0ubuntu3.4]\n" + patch_scan.PARTIAL_MARKER
    result = c.post(f"/v1/scripts/runs/{run_id}/complete", headers=agent, json={"exit_code": 0, "output": output})
    assert result.status_code == 200, result.text
    patches = c.get(f"/v1/patches?org_id={org_id}").json()
    assert len(patches) == 1 and patches[0]["name"] == "openssl"
    coverage = c.get("/v1/patching/compliance").json()
    assert coverage["compliance_rate"] is None and coverage["devices"][0]["scan_state"] == "partial"
    assert coverage["devices"][0]["scan_run_id"] == run_id
    assert coverage["pending_patches"] == 1


def test_cancelled_scan_cannot_verify_compliance_or_add_patches(auth_client):
    c, org_id, _ = auth_client
    dev, agent = endpoint(c, org_id)
    device_id = dev["id"]
    c.post(f"/v1/devices/{device_id}/heartbeat", headers=agent, json={"agent_version": "2.6.4"})
    run_id = c.post(f"/v1/patches/scan?org_id={org_id}&device_id={device_id}").json()["run_id"]
    assert c.post(f"/v1/agent/runs/{run_id}/start", headers=agent).status_code == 200
    assert c.post(f"/v1/scripts/runs/{run_id}/cancel").status_code == 200
    output = "curl/noble-security 8.5.0-2 amd64 [upgradable from: 8.5.0-1]\n" + patch_scan.COMPLETE_MARKER
    assert c.post(f"/v1/scripts/runs/{run_id}/complete", headers=agent, json={"exit_code": 0, "output": output}).status_code == 200
    coverage = c.get("/v1/patching/compliance").json()
    assert coverage["assessed_devices"] == 0
    assert coverage["pending_patches"] == 0


def test_windows_alias_uses_native_patch_provider_and_support_is_not_2025(auth_client):
    import base64

    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "pilot-windows", "os": "Win 11"}).json()
    command = c.post(f"/v1/patches/scan?org_id={org_id}&device_id={dev['id']}").json()["command"]
    assert command.startswith("powershell ")
    assert "Microsoft.Update.Session" in base64.b64decode(command.split()[-1]).decode("utf-16-le")
    server = c.post("/v1/devices", json={"org_id": org_id, "hostname": "server-2022", "os": "Windows Server 2022"}).json()
    support = c.get(f"/v1/devices/{server['id']}/inventory").json()["os_support"]
    assert support["security_updates_through"] == "October 2031"


def test_zero_mad_does_not_invent_extreme_significance():
    assert anomaly._modified_z([2.5, 0, 0, 0, 0, 0]) == [0] * 6
    assert anomaly._modified_z([1, 2, 3, 4, 100])[-1] > 10


def test_old_metrics_do_not_appear_as_live_anomalies(auth_client):
    from app.models.models import DeviceMetric

    c, org_id, _ = auth_client
    dev, _ = endpoint(c, org_id, "anomaly-liveness")
    now = dt.datetime.now(dt.timezone.utc)
    with SessionLocal() as db:
        device = db.get(Device, dev["id"])
        device.agent_version = "2.6.4"
        device.last_seen = now - dt.timedelta(hours=1)
        for offset, cpu in enumerate([100, 4, 3, 2, 1]):
            db.add(DeviceMetric(org_id=org_id, device_id=device.id, cpu=cpu,
                created_at=device.last_seen - dt.timedelta(minutes=offset)))
        db.commit()
        assert anomaly.detect_anomalies(db, org_id) == []
        device.last_seen = now
        db.add(DeviceMetric(org_id=org_id, device_id=device.id, cpu=95, created_at=now))
        db.commit()
        assert [(item["hostname"], item["value"]) for item in anomaly.detect_anomalies(db, org_id)] == [(device.hostname, 95)]


def test_counts_and_ticket_assistance_use_current_tenant_facts(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    dev, _ = endpoint(c, org_id)
    ticket = c.post("/v1/tickets", json={"org_id": org_id, "title": "Patch scan stuck", "body": "Old run #1", "device_id": dev["id"]}).json()
    run = c.post(f"/v1/devices/{dev['id']}/command", json={"body": "hostname"}).json()
    with SessionLocal() as db:
        facts = vybe.facts(db, org_id, "How many proof records and reviewed commands?")
        assert facts["proof_records"]["total"] == db.query(ProofRecord).filter(ProofRecord.org_id == org_id).count()
        assert facts["reviewed_command_vault"]["total"] == len(command_vault.COMMANDS)
    monkeypatch.setattr("app.services.llm.get_llm_client", lambda *a, **k: None)
    assist = c.post(f"/v1/ai/tickets/{ticket['id']}/assist")
    assert assist.status_code == 200, assist.text
    assert f"Latest endpoint run #{run['run_id']}: pending" in assist.json()["summary"]


def test_patch_ticket_summary_uses_latest_scan_even_if_model_repeats_old_run(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    dev, _ = endpoint(c, org_id)
    unrelated, _ = endpoint(c, org_id, "unrelated")
    scan_url = f"/v1/patches/scan?org_id={org_id}&device_id={dev['id']}"
    old_scan = c.post(scan_url).json()["run_id"]
    ticket = c.post("/v1/tickets", json={
        "org_id": org_id, "device_id": dev["id"], "title": "Patch scan did not populate inventory",
        "body": f"Run #{old_scan} did not report patch candidates.",
    }).json()
    latest_scan = c.post(scan_url).json()["run_id"]
    c.post(f"/v1/devices/{dev['id']}/command", json={"body": "hostname"})
    c.post(f"/v1/patches/scan?org_id={org_id}&device_id={unrelated['id']}")

    class StaleModel:
        provider = "test"

        def is_configured(self):
            return True

        def chat(self, messages, **_):
            context = json.loads(messages[-1]["content"])
            assert context["latest_patch_scan"]["id"] == latest_scan
            return json.dumps({
                "summary": f"The latest scan is #{old_scan}.",
                "next_steps": ["Check the endpoint connection."],
                "reply": "We are checking the endpoint connection.",
            })

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda *_: StaleModel())
    response = c.post(f"/v1/ai/tickets/{ticket['id']}/assist")
    assert response.status_code == 200, response.text
    data = response.json()
    assert f"Latest patch scan #{latest_scan}: queued." in data["summary"]
    assert f"#{old_scan}" not in data["summary"]
    assert data["engine"] == "test" and data["proof_id"]


def test_never_connected_status_and_reconnect_clear_outage_alerts(auth_client):
    c, org_id, _ = auth_client
    dev, agent = endpoint(c, org_id)
    assert dev["status"] == "awaiting_agent"
    with SessionLocal() as db:
        for kind in ("device_stale", "device_offline", "disk_high"):
            db.add(Alert(org_id=org_id, device_id=dev["id"], kind=kind, severity="warning", message=kind))
        db.commit()
    heartbeat = c.post(f"/v1/devices/{dev['id']}/heartbeat", headers=agent, json={"agent_version": "2.6.2", "status": "online"})
    assert heartbeat.status_code == 200
    with SessionLocal() as db:
        alerts = {a.kind: a.acked for a in db.query(Alert).filter(Alert.device_id == dev["id"]).all()}
        assert alerts["device_stale"] and alerts["device_offline"]
        assert not alerts["disk_high"]
        db.get(Device, dev["id"]).last_seen = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)
        db.commit()
    assert c.get(f"/v1/devices/{dev['id']}").json()["status"] == "offline"


def test_cmdb_discovers_and_refreshes_inventory_without_duplicates(auth_client):
    c, org_id, _ = auth_client
    dev, agent = endpoint(c, org_id)
    cmdb = f"/v1/cmdb?org_id={org_id}"
    rows = c.get(cmdb).json()
    assert len(rows) == 1 and rows[0]["name"] == dev["hostname"] and rows[0]["status"] == "unknown"
    inv = c.post(f"/v1/devices/{dev['id']}/inventory", headers=agent, json={"software": [{"name": "curl", "version": "1"}], "software_status": "complete"})
    assert inv.status_code == 200, inv.text
    assert json.loads(c.get(cmdb).json()[0]["attributes"])["software_count"] == 1
    for _ in range(2):
        assert c.post("/v1/cmdb/sync").status_code == 200
    rows = c.get(cmdb).json()
    assert len(rows) == 1 and rows[0]["name"] == dev["hostname"]
    assert json.loads(rows[0]["attributes"])["software_count"] == 1


def test_cmdb_scheduler_backfills_never_connected_endpoints_without_a_page_visit(auth_client):
    from app.models.models import ConfigurationItem, Org
    from app.services.cmdb_sync import backfill

    c, org_id, _ = auth_client
    with SessionLocal() as db:
        other_org = Org(name="CMDB isolation test")
        db.add(other_org)
        db.flush()
        db.add(Device(org_id=other_org.id, hostname="isolated-endpoint", status="awaiting_agent"))
        db.add(Device(org_id=org_id, hostname="legacy-endpoint", status="awaiting_agent"))
        db.add(ConfigurationItem(org_id=org_id, name="legacy-endpoint", description="Manual record"))
        db.commit()
        other_org_id = other_org.id
    assert c.get(f"/v1/cmdb?org_id={other_org_id}").status_code == 403
    with SessionLocal() as db:
        assert db.query(ConfigurationItem).filter(ConfigurationItem.org_id == other_org_id).count() == 0
        backfill(db)
        backfill(db)
    rows = c.get(f"/v1/cmdb?org_id={org_id}").json()
    assert len(rows) == 2
    manual = next(row for row in rows if row["description"] == "Manual record")
    assert manual["status"] == "operational" and json.loads(manual["attributes"]) == {}
    discovered = next(row for row in rows if row["id"] != manual["id"])
    assert discovered["name"] == "legacy-endpoint" and discovered["status"] == "unknown"
    assert json.loads(discovered["attributes"])["source"] == "proofos_device"


def test_delete_endpoint_removes_nested_execution_dependencies_keeps_proof(auth_client):
    c, org_id, _ = auth_client
    dev, _ = endpoint(c, org_id)
    run = c.post(f"/v1/devices/{dev['id']}/command", json={"body": "hostname"}).json()
    with SessionLocal() as db:
        policy = RecoveryPolicy(org_id=org_id, run_id=run["run_id"], kind="http", target="https://example.com")
        db.add(policy); db.flush()
        db.add(RecoveryObservation(org_id=org_id, policy_id=policy.id, payload="{}", proof_id="proof-retained"))
        db.commit()
        proofs = db.query(ProofRecord).filter(ProofRecord.org_id == org_id).count()
    response = c.delete(f"/v1/devices/{dev['id']}")
    assert response.status_code == 204, response.text
    assert c.get(f"/v1/devices/{dev['id']}").status_code == 404
    assert c.get(f"/v1/cmdb?org_id={org_id}").json()[0]["status"] == "retired"
    with SessionLocal() as db:
        assert db.query(RecoveryPolicy).count() == db.query(RecoveryObservation).count() == 0
        assert db.query(ProofRecord).filter(ProofRecord.org_id == org_id).count() > proofs
