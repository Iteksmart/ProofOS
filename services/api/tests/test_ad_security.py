"""Active Directory collection via a domain controller's agent, findings and import; Nemotron security review."""
from __future__ import annotations

import base64
import datetime as dt
import gzip
import json

from app.services import active_directory, security_ai


def _snapshot():
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=200)).isoformat()
    recent = dt.datetime.now(dt.timezone.utc).isoformat()
    return {"domain": "corp.acme.local", "collected": recent,
            "computers": [{"n": "DC01", "dns": "dc01.corp.acme.local", "os": "Windows Server 2022 Datacenter", "ver": "10.0 (20348)", "ip": "10.0.0.10", "on": True, "last": recent, "ou": "OU=Domain Controllers,DC=corp"},
                          {"n": "WS-OLD", "os": "Windows 7 Professional", "on": True, "last": old, "ou": "OU=Workstations,DC=corp"},
                          {"n": "WS-NEW", "os": "Windows 11 Pro", "on": True, "last": recent, "ip": "10.0.1.20", "ou": "OU=Workstations,DC=corp"},
                          {"n": "WS-GONE", "os": "Windows 10 Pro", "on": False, "last": old}],
            "users": {"total": 120, "enabled": 100, "stale": [{"u": "jsmith", "last": old}], "never_expire": ["svc_backup", "admin_bob"]},
            "admins": [{"g": "Domain Admins", "u": u} for u in ("administrator", "admin_bob", "a1", "a2", "a3", "a4")],
            "gpos": [{"name": "Default Domain Policy", "id": "31b2f340", "status": "AllSettingsEnabled", "linked": True},
                     {"name": "Old Kiosk", "id": "aaaa", "status": "AllSettingsDisabled", "linked": False}],
            "policy": {"min_length": 7, "complexity": True, "lockout": 0, "max_age_days": 42, "history": 24}}


def _encode(snap):
    return "noise before\nADCOLLECT:" + base64.b64encode(gzip.compress(json.dumps(snap).encode())).decode() + "\n"


def test_parse_and_findings():
    snap = _snapshot()
    assert active_directory.parse(_encode(snap))["domain"] == "corp.acme.local"
    assert active_directory.parse("no marker") is None
    titles = {f["title"]: f for f in active_directory.findings(snap)}
    assert any("unsupported Windows" in t for t in titles)
    assert any("not seen for 90+ days" in t and "WS-OLD" in f["items"] for t, f in titles.items())
    assert titles["Privileged accounts with non-expiring passwords"]["items"] == ["admin_bob"]
    assert any(t.startswith("6 accounts hold Domain") for t in titles)
    assert "minimum length 7" in titles["Domain password policy is weak"]["detail"] and "no account lockout" in titles["Domain password policy is weak"]["detail"]
    assert titles["1 Group Policy objects are not linked anywhere"]["items"] == ["Old Kiosk"]
    assert active_directory.findings(snap)[0]["severity"] == "critical"
    assert "COLLECT" in active_directory.COLLECT_SCRIPT and "Get-GPO -All" in active_directory.COLLECT_SCRIPT


def test_ad_connector_end_to_end(auth_client):
    c, org_id, _ = auth_client
    linux = c.post("/v1/devices", json={"org_id": org_id, "hostname": "nas", "os": "Ubuntu 24.04"}).json()
    assert c.post("/v1/connectors", json={"kind": "active_directory", "name": "AD", "settings": {"dc_device_id": linux["id"]}}).status_code == 422
    dc = c.post("/v1/devices", json={"org_id": org_id, "hostname": "DC01", "os": "Windows Server 2022"}).json()
    existing_ws = c.post("/v1/devices", json={"org_id": org_id, "hostname": "ws-new", "os": "Windows 11"}).json()
    conn = c.post("/v1/connectors", json={"kind": "active_directory", "name": "corp.acme.local", "settings": {"dc_device_id": dc["id"]}}).json()
    assert c.get(f"/v1/connectors/{conn['id']}/active-directory").json() == {"collected": False, "pending": 0, "error": None}

    run_id = c.post(f"/v1/connectors/{conn['id']}/sync").json()["result"]["run_id"]
    agent = {"X-Agent-Token": dc["device_secret"]}
    job = c.get(f"/v1/agent/jobs?device_id={dc['id']}", headers=agent).json()["jobs"][0]["envelope"]
    assert job["run_id"] == run_id and job["body"].startswith("#proofos:shell=powershell") and "Get-ADComputer" in job["body"]
    assert c.get(f"/v1/connectors/{conn['id']}/active-directory").json()["pending"] == 1
    c.post(f"/v1/agent/runs/{run_id}/start", headers=agent)
    big = _encode(_snapshot()) + "x" * 30000  # more than the normal 20,000-character limit
    assert c.post(f"/v1/scripts/runs/{run_id}/complete", headers=agent, json={"output": big, "exit_code": 0}).status_code == 200

    view = c.get(f"/v1/connectors/{conn['id']}/active-directory").json()
    assert view["collected"] and view["summary"]["domain"] == "corp.acme.local" and view["summary"]["gpos"] == 2
    assert view["imported"] == {"created": 1, "updated": 2, "skipped_over_limit": 0}  # WS-OLD new; DC01 and ws-new matched; WS-GONE disabled
    hosts = {d["hostname"]: d for d in c.get(f"/v1/devices?org_id={org_id}").json()}
    assert "WS-OLD" in hosts and "WS-GONE" not in hosts and hosts["ws-new"]["id"] == existing_ws["id"]
    again = c.get(f"/v1/connectors/{conn['id']}/active-directory").json()["imported"]
    assert again["created"] == 0  # idempotent


def test_gpo_diagnostic(auth_client):
    c, org_id, _ = auth_client
    win = c.post("/v1/devices", json={"org_id": org_id, "hostname": "ws-gpo", "os": "Windows 11"}).json()
    lin = c.post("/v1/devices", json={"org_id": org_id, "hostname": "lin-gpo", "os": "Ubuntu"}).json()
    assert c.post(f"/v1/devices/{win['id']}/diagnostics", json={"kind": "gpo"}).status_code == 201
    body = c.get(f"/v1/agent/jobs?device_id={win['id']}", headers={"X-Agent-Token": win["device_secret"]}).json()["jobs"][0]["envelope"]["body"]
    assert "gpresult /r /scope computer" in body
    r = c.post(f"/v1/devices/{lin['id']}/diagnostics", json={"kind": "gpo"})
    assert r.status_code == 422 and "only available on Windows" in r.json()["detail"]


class FakeLLM:
    def __init__(self, reply):
        self.reply = reply

    def chat(self, messages, max_tokens=None, model=None):
        self.seen = messages
        return self.reply

    def identity(self):
        return {"engine": "nemotron-via-bridge", "model": "nvidia/nemotron-3.5-super-vl-120b-a12b"}


def test_security_review(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "web-01", "os": "Ubuntu 24.04"}).json()
    c.post(f"/v1/devices/{dev['id']}/inventory", headers={"X-Agent-Token": dev["device_secret"]},
           json={"software": [], "software_status": "complete", "posture": {"disk_encryption": "off", "firewall": "off", "antivirus": "on"}})
    reply = json.dumps({"risk_level": "high", "summary": "Firewall and encryption are off on a web server.",
                        "findings": [{"title": "Host firewall disabled", "severity": "high", "evidence": "posture check failed",
                                      "recommendation": "Enable the firewall (needs approval)", "endpoints": ["web-01", "made-up-host"]}]})
    import app.services.llm as llm

    fake = FakeLLM("Here you go:\n" + reply)
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: fake)
    r = c.post("/v1/ai/security/assess", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["engine"] == "nemotron-via-bridge" and body["risk_level"] == "high"
    assert body["findings"][0]["endpoints"] == ["web-01"]  # invented host removed
    facts = json.loads(fake.seen[1]["content"])
    assert facts["posture_failures"][0]["endpoint"] == "web-01" and "Disk encryption" in " ".join(facts["posture_failures"][0]["failing"])
    assert "security.monitor.reviewed" in [p["what"] for p in c.get("/v1/proof?limit=20").json()]

    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM("sorry, I cannot"))
    fallback = c.post("/v1/ai/security/assess", json={"device_id": dev["id"]}).json()
    assert fallback["engine"].startswith("rules") and fallback["findings"][0]["title"] == "web-01 fails required security checks"
    assert c.post("/v1/ai/security/assess", json={"device_id": 999999}).status_code == 404
