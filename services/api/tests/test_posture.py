"""Device posture evaluation and conditional-access enforcement on secure workspaces."""
from __future__ import annotations


def _inventory(c, dev, posture):
    r = c.post(f"/v1/devices/{dev['id']}/inventory", headers={"X-Agent-Token": dev["device_secret"]},
               json={"software": [], "software_status": "complete", "posture": posture})
    assert r.status_code == 200, r.text


def test_posture_scores_enforces_and_resumes(auth_client):
    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "byod-laptop", "os": "Windows 11"}).json()
    c.post(f"/v1/devices/{dev['id']}/heartbeat", headers={"X-Agent-Token": dev["device_secret"]},
           json={"agent_version": "2.2.0", "reboot_required": False})
    healthy = {"disk_encryption": "on", "firewall": "on", "antivirus": "on", "antivirus_products": "AVG Antivirus"}
    _inventory(c, dev, healthy)
    p = c.get(f"/v1/posture/{dev['id']}").json()
    checks = {x["check"]: x["status"] for x in p["checks"]}
    assert p["compliant"] is True and checks["disk_encryption"] == "pass" and checks["os_updates"] == "pass" and checks["check_in"] == "pass"
    assert next(x for x in p["checks"] if x["check"] == "antivirus")["detail"] == "AVG Antivirus"

    enclave = c.post("/v1/enclaves", json={"org_id": org_id, "device_id": dev["id"], "name": "Work"}).json()["enclave"]
    assert c.get(f"/v1/posture/enclaves/{enclave['id']}/access").json()["allow"] is True

    # BitLocker turned off: the device fails a required check and the workspace is suspended automatically.
    _inventory(c, dev, {**healthy, "disk_encryption": "off"})
    p = c.get(f"/v1/posture/{dev['id']}").json()
    assert p["compliant"] is False and p["score"] < 100
    access = c.get(f"/v1/posture/enclaves/{enclave['id']}/access").json()
    assert access["allow"] is False and "workspace is suspended" in access["reasons"] and "Disk encryption" in access["reasons"]
    assert c.get(f"/v1/enclaves/{enclave['id']}").json()["status"] == "suspended"
    kinds = [e["kind"] for e in c.get(f"/v1/enclaves/{enclave['id']}/events").json()]
    assert "posture_suspended" in kinds

    # Fixed: compliant again, and the workspace this policy suspended is resumed.
    _inventory(c, dev, healthy)
    assert c.get(f"/v1/enclaves/{enclave['id']}").json()["status"] == "active"
    whats = [r["what"] for r in c.get("/v1/proof?limit=60").json()]
    assert "device.posture.changed" in whats and "enclave.suspended" in whats

    # A workspace an admin suspended by hand is not resumed by posture.
    c.patch(f"/v1/enclaves/{enclave['id']}", json={"status": "suspended"})
    _inventory(c, dev, healthy)
    assert c.get(f"/v1/enclaves/{enclave['id']}").json()["status"] == "suspended"

    # Outstanding critical patches fail the os_updates check; unknown facts are not failures.
    c.post("/v1/patches", json={"org_id": org_id, "device_id": dev["id"], "name": "KB5099999", "severity": "critical"})
    _inventory(c, dev, {"disk_encryption": "unknown", "firewall": "on", "antivirus": "on"})
    checks = {x["check"]: x["status"] for x in c.get(f"/v1/posture/{dev['id']}").json()["checks"]}
    assert checks["os_updates"] == "fail" and checks["disk_encryption"] == "unknown"

    fleet = c.get("/v1/posture").json()
    assert fleet["summary"]["evaluated"] >= 1 and fleet["summary"]["non_compliant"] >= 1
    assert ["Critical updates installed", 1] in [list(x) for x in fleet["summary"]["top_failures"]]

    other = c.post("/v1/auth/bootstrap", json={"name": "Other posture tenant"}).json()
    assert c.get(f"/v1/posture/{dev['id']}", headers={"Authorization": f"Bearer {other['access_token']}"}).status_code == 404
