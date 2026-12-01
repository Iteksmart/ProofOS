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
