"""Agent-run monitors (signed list, results, alerts) and read-only endpoint diagnostics."""
from __future__ import annotations

import base64
import pathlib

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.core.proof import canonical
from app.services import diagnostics, monitoring


def test_agent_runs_service_monitor_and_alerts(auth_client):
    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "branch-01", "os": "Windows 11"}).json()
    agent = {"X-Agent-Token": dev["device_secret"]}
    base = {"name": "Spooler", "kind": "service", "host": "Spooler", "failures_to_alert": 1}
    assert c.post("/v1/monitor/definitions", json=base).status_code == 422  # must run on an agent
    made = c.post("/v1/monitor/definitions", json={**base, "run_from": "agent", "device_id": dev["id"]})
    assert made.status_code in (200, 201), made.text
    mid = made.json()["id"]

    listed = c.get(f"/v1/agent/monitors?device_id={dev['id']}", headers=agent).json()
    key = c.get("/v1/agent/server-key").json()["public_key"]
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(base64.b64decode(listed["signature"]), canonical(listed["envelope"]))
    assert [m["id"] for m in listed["envelope"]["monitors"]] == [mid]

    other = c.post("/v1/devices", json={"org_id": org_id, "hostname": "branch-02", "os": "Windows 11"}).json()
    result = {"status": "critical", "detail": "service Spooler is stopped", "value": "stopped"}
    assert c.post(f"/v1/agent/monitors/{mid}/result", json=result, headers={"X-Agent-Token": other["device_secret"]}).status_code == 401
    assert c.post(f"/v1/agent/monitors/{mid}/result", json=result, headers=agent).json()["alert"] == "new"
    assert c.get(f"/v1/agent/monitors?device_id={dev['id']}", headers=agent).json()["envelope"]["monitors"] == []  # not due again
    ok = {"status": "ok", "detail": "service Spooler is running"}
    assert c.post(f"/v1/agent/monitors/{mid}/result", json=ok, headers=agent).json()["alert"] == "resolved"

    from app.core.db import SessionLocal
    with SessionLocal() as db:
        assert mid not in [m.id for m in monitoring.due(db)]  # the server never runs agent monitors


def test_diagnostics_are_fixed_commands(auth_client):
    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "diag-01", "os": "Windows Server 2022"}).json()
    url = f"/v1/devices/{dev['id']}/diagnostics"
    run = c.post(url, json={"kind": "events", "log": "System", "level": "error", "count": 20})
    assert run.status_code == 201, run.text
    body = c.get(f"/v1/agent/jobs?device_id={dev['id']}", headers={"X-Agent-Token": dev["device_secret"]}).json()["jobs"][0]["envelope"]["body"]
    assert "Get-WinEvent" in body and "LogName='System'" in body and "-MaxEvents 20" in body
    assert c.post(url, json={"kind": "events", "log": "System'; rm -rf /"}).status_code == 422
    assert c.post(url, json={"kind": "events", "count": 100000}).status_code == 422
    assert "journalctl -p err" in diagnostics.command("Ubuntu 24.04", "events")
    with pytest.raises(ValueError):
        diagnostics.command("Ubuntu", "events", log="x")


def test_agent_probe_code_matches_server():
    root = pathlib.Path(__file__).resolve().parents[3]
    server = (root / "services/api/app/services/probes.py").read_text(encoding="utf-8")
    assert (root / "apps/agent/proofos_agent/probes.py").read_text(encoding="utf-8") == server
