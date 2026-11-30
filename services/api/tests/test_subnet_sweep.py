"""Active subnet sweep: private ranges only, size-limited, parsed with ports, names and MACs."""
from __future__ import annotations

import subprocess
import sys

import pytest

from app.services import discovery

OUTPUT = """HOST|192.168.1.10|22,443|nas.local
HOST|192.168.1.20|9100|
HOST|192.168.1.30|135,445,3389|desk-30
  192.168.1.10          aa-bb-cc-00-00-10     dynamic
  192.168.1.40          aa-bb-cc-00-00-40     dynamic
"""


def test_sweep_command_guards():
    for bad in ("8.8.8.0/24", "10.0.0.0/16", "127.0.0.0/24", "169.254.0.0/24", "x"):
        with pytest.raises(ValueError):
            discovery.sweep_command(bad)
    body = discovery.sweep_command("192.168.1.7/24")
    assert body.startswith("#proofos:shell=python") and "ip_network('192.168.1.0/24')" in body


def test_sweep_script_runs(tmp_path):
    body = discovery.sweep_command("10.255.255.252/30").split("\n", 1)[1]
    script = tmp_path / "sweep.py"
    script.write_text(body)
    done = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def test_parse_and_list(auth_client):
    rows = {r["ip"]: r for r in discovery.parse_sweep(OUTPUT)}
    assert rows["192.168.1.10"]["mac"] == "aa:bb:cc:00:00:10" and rows["192.168.1.10"]["services"] == ["ssh", "https"]
    assert rows["192.168.1.20"]["kind"] == "printer" and rows["192.168.1.30"]["kind"] == "windows"
    assert rows["192.168.1.40"]["open_ports"] == []

    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "scanner-01", "os": "Ubuntu 24.04", "ip": "192.168.1.10"}).json()
    assert c.post("/v1/fleet/discover", json={"device_id": dev["id"], "cidr": "8.8.8.0/24"}).status_code == 422
    queued = c.post("/v1/fleet/discover", json={"device_id": dev["id"], "cidr": "192.168.1.0/24"})
    assert queued.status_code == 201, queued.text
    run_id = queued.json()["run_id"]
    agent = {"X-Agent-Token": dev["device_secret"]}
    c.post(f"/v1/agent/runs/{run_id}/start", headers=agent)
    c.post(f"/v1/scripts/runs/{run_id}/complete", headers=agent, json={"output": OUTPUT, "exit_code": 0})
    found = {r["ip"]: r for r in c.get("/v1/fleet/discovered").json()["devices"]}
    assert found["192.168.1.10"]["managed_hostname"] == "scanner-01"
    assert found["192.168.1.20"]["kind"] == "printer" and found["192.168.1.20"]["managed_device_id"] is None
