"""App catalogue and staged rollouts."""
from __future__ import annotations

import pytest

from app.services import app_catalog, rollouts


def _dev(c, org_id, name, os_name="Windows 11"):
    d = c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": os_name}).json()
    return d, {"X-Agent-Token": d["device_secret"]}


def _finish(c, run_id, agent, code=0):
    c.post(f"/v1/agent/runs/{run_id}/start", headers=agent)
    c.post(f"/v1/scripts/runs/{run_id}/complete", headers=agent, json={"output": "done", "exit_code": code})


def test_catalog_commands_and_coverage(auth_client):
    chrome = app_catalog.CATALOG["chrome"]
    assert app_catalog.command(chrome, "Windows 11", "update").startswith("winget upgrade --id Google.Chrome --exact --silent")
    assert app_catalog.command(chrome, "macOS 14", "install") == "brew install --cask google-chrome"
    assert app_catalog.command(app_catalog.CATALOG["git"], "macOS 14", "install") == "brew install git"
    assert "apt-get remove -y firefox" in app_catalog.command(app_catalog.CATALOG["firefox"], "Ubuntu 24.04", "uninstall")
    with pytest.raises(ValueError):
        app_catalog.command(chrome, "Ubuntu 24.04", "install")

    c, org_id, _ = auth_client
    a, a_agent = _dev(c, org_id, "cat-a")
    b, b_agent = _dev(c, org_id, "cat-b")
    for d, agent, version in ((a, a_agent, "120.0.6099.71"), (b, b_agent, "131.0.6778.86")):
        c.post(f"/v1/devices/{d['id']}/inventory", headers=agent, json={"software_status": "complete",
            "software": [{"name": "Google Chrome", "version": version}, {"name": "7-Zip 23.01 (x64)", "version": "23.01"}]})
    apps = {x["key"]: x for x in c.get("/v1/software/catalog").json()["apps"]}
    assert apps["chrome"]["installed_count"] == 2 and apps["chrome"]["newest_version"] == "131.0.6778.86"
    assert [x["hostname"] for x in apps["chrome"]["behind"]] == ["cat-a"]
    assert apps["7zip"]["installed_count"] == 2 and apps["vlc"]["installed_count"] == 0 and apps["vlc"]["missing_count"] == 2


def test_rings_plan():
    assert rollouts.plan_rings(list(range(1, 11)), [10, 50, 100]) == [[1], [2, 3, 4, 5], [6, 7, 8, 9, 10]]
    assert rollouts.plan_rings([5, 6, 7, 8], [25, 100], pilot_ids=[8]) == [[8], [5, 6, 7]]
    assert rollouts.plan_rings([1, 2], [10, 50, 100]) == [[1], [2]]


def test_staged_rollout_promotes_pauses_and_records(auth_client):
    c, org_id, _ = auth_client
    devs = [_dev(c, org_id, f"ring-{i}") for i in range(4)]
    ids = [d["id"] for d, _ in devs]
    agents = {d["id"]: agent for d, agent in devs}
    assert c.post("/v1/software/rollouts", json={"name": "bad", "kind": "app", "app_key": "nope", "device_ids": ids}).status_code == 422
    assert c.post("/v1/software/rollouts", json={"name": "bad", "kind": "app", "app_key": "chrome", "device_ids": ids,
                                                 "ring_percents": [50, 25, 100]}).status_code == 422
    r = c.post("/v1/software/rollouts", json={"name": "Chrome update", "kind": "app", "app_key": "chrome", "action": "update",
                                             "device_ids": ids, "ring_percents": [25, 100], "failure_threshold": 0, "soak_minutes": 0})
    assert r.status_code == 201, r.text
    r = r.json()
    assert r["status"] == "running" and [len(x["device_ids"]) for x in r["rings"]] == [1, 3]
    pilot = r["rings"][0]["device_ids"][0]
    job = c.get(f"/v1/agent/jobs?device_id={pilot}", headers=agents[pilot]).json()["jobs"][0]["envelope"]
    assert job["body"].startswith("winget upgrade --id Google.Chrome")
    other = r["rings"][1]["device_ids"][0]
    assert c.get(f"/v1/agent/jobs?device_id={other}", headers=agents[other]).json()["jobs"] == []  # ring 2 not queued yet

    _finish(c, job["run_id"], agents[pilot])
    r = c.get(f"/v1/software/rollouts/{r['id']}").json()
    assert r["current_ring"] == 2 and r["status"] == "running"

    for i, device_id in enumerate(r["rings"][1]["device_ids"]):
        job = c.get(f"/v1/agent/jobs?device_id={device_id}", headers=agents[device_id]).json()["jobs"][0]["envelope"]
        _finish(c, job["run_id"], agents[device_id], code=1 if i == 0 else 0)
    r = c.get(f"/v1/software/rollouts/{r['id']}").json()
    assert r["status"] == "paused" and "above the 0.0% limit" in r["note"] and r["rings"][1]["failed"] == 1
    assert c.post(f"/v1/software/rollouts/{r['id']}/resume").json()["status"] == "paused"  # still over the limit
    assert c.post(f"/v1/software/rollouts/{r['id']}/promote").json()["status"] == "completed"
    whats = [p["what"] for p in c.get("/v1/proof?limit=100").json()]
    for what in ("rollout.created", "rollout.ring.started", "rollout.ring.passed", "rollout.paused", "rollout.completed"):
        assert what in whats


def test_soak_holds_next_ring_and_patch_rollout(auth_client):
    c, org_id, _ = auth_client
    devs = [_dev(c, org_id, f"soak-{i}", "Ubuntu 24.04") for i in range(2)]
    for d, _ in devs:
        c.post("/v1/patches", json={"org_id": org_id, "device_id": d["id"], "name": "openssl", "category": "security",
                                    "available_version": "3.0.13", "severity": "critical"})
    r = c.post("/v1/software/rollouts", json={"name": "OpenSSL", "kind": "patch", "patch_name": "openssl",
                                             "device_ids": [d["id"] for d, _ in devs], "ring_percents": [50, 100], "soak_minutes": 120})
    assert r.status_code == 201, r.text
    r = r.json()
    d0, agent0 = next((d, a) for d, a in devs if d["id"] == r["rings"][0]["device_ids"][0])
    job = c.get(f"/v1/agent/jobs?device_id={d0['id']}", headers=agent0).json()["jobs"][0]["envelope"]
    assert "--only-upgrade openssl" in job["body"]
    _finish(c, job["run_id"], agent0)
    r = c.get(f"/v1/software/rollouts/{r['id']}").json()
    assert r["current_ring"] == 1 and r["rings"][0]["succeeded"] == 1  # waiting out the 2-hour soak
    assert c.post(f"/v1/software/rollouts/{r['id']}/promote").json()["current_ring"] == 2
    other = c.post("/v1/auth/bootstrap", json={"name": "Other rollout tenant"}).json()
    assert c.get(f"/v1/software/rollouts/{r['id']}", headers={"Authorization": f"Bearer {other['access_token']}"}).status_code == 404


def test_rollback_reverses_app_update_and_patch(auth_client):
    import json as _json

    from app.core.db import SessionLocal
    from app.models.models import DeviceInventory

    c, org_id, _ = auth_client
    devs = [_dev(c, org_id, f"rb-{i}") for i in range(2)]
    with SessionLocal() as db:
        for d, _ in devs:
            db.add(DeviceInventory(org_id=org_id, device_id=d["id"], payload=_json.dumps({"software": [{"name": "Google Chrome", "version": "131.0.6778.86"}]})))
        db.commit()
    agents = {d["id"]: a for d, a in devs}
    r = c.post("/v1/software/rollouts", json={"name": "Chrome 132", "kind": "app", "app_key": "chrome", "action": "update",
                                             "device_ids": list(agents), "ring_percents": [100], "soak_minutes": 0}).json()
    assert c.post(f"/v1/software/rollouts/{r['id']}/rollback").status_code == 409  # nothing finished yet
    ok_dev, bad_dev = r["rings"][0]["device_ids"]
    for device_id, code in ((ok_dev, 0), (bad_dev, 1)):
        job = c.get(f"/v1/agent/jobs?device_id={device_id}", headers=agents[device_id]).json()["jobs"][0]["envelope"]
        _finish(c, job["run_id"], agents[device_id], code=code)
    assert c.get(f"/v1/software/rollouts/{r['id']}").json()["can_roll_back"] is True

    res = c.post(f"/v1/software/rollouts/{r['id']}/rollback")
    assert res.status_code == 200, res.text
    back = res.json()["rollback"]
    assert res.json()["rolled_back"]["status"] == "cancelled" and back["action"] == "rollback" and back["rollback_of"] == r["id"]
    assert back["rings"][0]["device_ids"] == [ok_dev]  # only where the update actually succeeded
    job = c.get(f"/v1/agent/jobs?device_id={ok_dev}", headers=agents[ok_dev]).json()["jobs"][0]["envelope"]
    assert job["body"].startswith("winget install --id Google.Chrome --exact --version 131.0.6778.86 --force")
    assert c.post(f"/v1/software/rollouts/{r['id']}/rollback").status_code == 409  # only once
    assert c.post(f"/v1/software/rollouts/{back['id']}/rollback").status_code == 409  # a rollback is not rolled back
    _finish(c, job["run_id"], agents[ok_dev])
    assert c.get(f"/v1/software/rollouts/{back['id']}").json()["status"] == "completed"
    assert "rollout.rollback.started" in [p["what"] for p in c.get("/v1/proof?limit=60").json()]

    # Patches go back to the version recorded before the update.
    lin, agent = _dev(c, org_id, "rb-linux", "Ubuntu 24.04")
    c.post("/v1/patches", json={"org_id": org_id, "device_id": lin["id"], "name": "openssl", "category": "security",
                                "current_version": "3.0.13-0ubuntu3.4", "available_version": "3.0.13-0ubuntu3.5", "severity": "critical"})
    p = c.post("/v1/software/rollouts", json={"name": "OpenSSL", "kind": "patch", "patch_name": "openssl", "device_ids": [lin["id"]],
                                             "ring_percents": [100], "soak_minutes": 0}).json()
    job = c.get(f"/v1/agent/jobs?device_id={lin['id']}", headers=agent).json()["jobs"][0]["envelope"]
    _finish(c, job["run_id"], agent)
    back = c.post(f"/v1/software/rollouts/{p['id']}/rollback").json()["rollback"]
    job = next(j["envelope"] for j in c.get(f"/v1/agent/jobs?device_id={lin['id']}", headers=agent).json()["jobs"] if j["envelope"]["name"] != "patch-scan")  # a confirming scan may be queued ahead of it
    assert "apt-get install -y --allow-downgrades openssl=3.0.13-0ubuntu3.4" in job["body"] and back["status"] == "running"


def test_rollback_commands_for_windows_kb_and_unsupported_cases():
    from types import SimpleNamespace

    from app.services import rollouts

    class FakeQuery:
        def __init__(self, row): self.row = row
        def filter(self, *a): return self
        def first(self): return self.row

    class FakeDb:
        def __init__(self, row): self.row = row
        def query(self, *a): return FakeQuery(self.row)

    win = SimpleNamespace(id=1, os="Windows Server 2022")
    mac = SimpleNamespace(id=2, os="macOS 14")
    patch_r = SimpleNamespace(kind="patch", org_id=1, patch_name="2026-11 Cumulative Update (KB5048667)", before="{}", action="update", app_key="")
    cmd, _ = rollouts.rollback_command(FakeDb(SimpleNamespace(name=patch_r.patch_name, current_version="")), patch_r, win)
    assert cmd == "wusa.exe /uninstall /kb:5048667 /quiet /norestart"
    app_r = SimpleNamespace(kind="app", org_id=1, app_key="chrome", action="update", before='{"2": "131.0"}', patch_name="")
    cmd, why = rollouts.rollback_command(FakeDb(None), app_r, mac)
    assert cmd is None and "Homebrew" in why
    evil = SimpleNamespace(kind="app", org_id=1, app_key="chrome", action="update", before='{"1": "1.0; rm -rf /"}', patch_name="")
    assert rollouts.rollback_command(FakeDb(None), evil, win)[0] is None  # unsafe version text is never put in a command
