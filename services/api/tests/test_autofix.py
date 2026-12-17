"""Nemotron auto-fix: choose from a fixed list, ticket opened and closed, checked by measuring, approvals for risky changes."""
from __future__ import annotations

import json


class FakeLLM:
    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    def chat(self, messages, max_tokens=None, model=None):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def _dev(c, org_id, name="ws-01", os_name="Win 11"):
    d = c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": os_name, "device_type": "workstation"}).json()
    c.post(f"/v1/devices/{d['id']}/heartbeat", headers={"X-Agent-Token": d["device_secret"]}, json={"status": "online", "agent_version": "2.6.0"})
    return d


def _alert(org_id, device_id, kind, message, severity="critical"):
    from app.core.db import SessionLocal
    from app.services.monitoring import raise_alert

    with SessionLocal() as db:
        a, _ = raise_alert(db, org_id, device_id, kind, severity, message, f"k:{kind}:{device_id}:{message[:20]}")
        db.commit()
        return a.id


def _sweep():
    from app.core.db import SessionLocal
    from app.services import autofix

    with SessionLocal() as db:
        return autofix.sweep(db)


def _finish_run(run_id, output, code=0):
    from app.core.db import SessionLocal
    from app.models.models import ScriptRun

    with SessionLocal() as db:
        r = db.get(ScriptRun, run_id)
        r.status, r.output, r.exit_code = "completed", output, code
        db.commit()


def _enable(c, playbooks=("disk_temp", "disk_recycle", "backup_retry", "firewall_block")):
    r = c.put("/v1/autofix/settings", json={"enabled": True, "playbooks": list(playbooks)})
    assert r.status_code == 200, r.text


def _ticket(c, tid):
    return c.get(f"/v1/tickets/{tid}").json()


def test_disk_full_fixed_ticket_opened_and_closed(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.services import llm

    d = _dev(c, org_id)
    _alert(org_id, d["id"], "storage.full", "ws-01 C:\\ is 96% full (4.0 GB free)")
    fake = FakeLLM('{"fix": "disk_temp", "reason": "Temp files are the safest space to free first."}')
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: fake)

    assert _sweep()["started"] == 0  # off by default: nothing happens
    assert fake.calls == 0
    _enable(c)
    assert _sweep()["started"] == 1
    fix = c.get("/v1/autofix").json()["fixes"][0]
    assert fix["playbook"] == "disk_temp" and fix["status"] == "running" and fix["ticket_id"]
    t = _ticket(c, fix["ticket_id"])
    assert t["status"] == "in_progress" and t["title"].startswith("Auto-fix:")

    from app.core.db import SessionLocal
    from app.models.models import AutoFix, Script, ScriptRun

    with SessionLocal() as db:
        row = db.get(AutoFix, fix["id"])
        body = db.get(Script, db.get(ScriptRun, row.run_id).script_id).body
        assert body.startswith("#proofos:shell=powershell") and "AddDays(-7)" in body  # the reviewed command, not model text
        run_id = row.run_id
    _finish_run(run_id, "FREED|2147483648\n")
    assert _sweep()["finished"] == 0
    fix = c.get("/v1/autofix").json()["fixes"][0]
    assert fix["status"] == "verifying" and _ticket(c, fix["ticket_id"])["status"] == "in_progress"  # freed space alone closes nothing
    _sweep()
    _finish_run(_check_run(fix["id"]), "CHECK|71\n")
    assert _sweep()["finished"] == 1
    fix = c.get("/v1/autofix").json()["fixes"][0]
    assert fix["status"] == "fixed" and fix["detail"]["freed_bytes"] == 2147483648
    assert _ticket(c, fix["ticket_id"])["status"] == "closed"
    whats = [p["what"] for p in c.get("/v1/proof?limit=40").json()]
    assert "autofix.started" in whats and "autofix.fixed" in whats

    # The next inventory clears it; the same problem again within 24 h is left for a person, no second fix.
    with SessionLocal() as db:
        from app.models.models import Alert
        db.query(Alert).filter(Alert.device_id == d["id"]).update({"acked": True})
        db.commit()
    _alert(org_id, d["id"], "threshold_disk", "ws-01: Disk at 97% (limit 90%)")  # same problem, different alert type
    _sweep()
    assert c.get("/v1/autofix").json()["fixes"][0]["status"] == "skipped"


def test_nemotron_cannot_invent_commands_or_run_without_ai(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.services import llm

    _enable(c)
    d = _dev(c, org_id, "ws-02")
    _alert(org_id, d["id"], "storage.forecast", "ws-02 C:\\ will be full in 5 days")
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: None)
    assert _sweep()["started"] == 0 and c.get("/v1/autofix").json()["fixes"] == []  # no AI: no action, retried later
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM('{"fix": "rm -rf /", "reason": "x"}'))
    _sweep()
    fix = c.get("/v1/autofix").json()["fixes"][0]
    assert fix["status"] == "skipped" and fix["ticket_id"] is None  # an invented key is "no fix"


def test_failed_cleanup_leaves_ticket_open(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.services import llm

    _enable(c)
    d = _dev(c, org_id, "srv-09", "Ubuntu 24.04")
    _alert(org_id, d["id"], "storage.full", "srv-09 / is 97% full")
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM('{"fix": "disk_temp", "reason": "r"}'))
    _sweep()
    fix = c.get("/v1/autofix").json()["fixes"][0]
    from app.core.db import SessionLocal
    from app.models.models import AutoFix

    with SessionLocal() as db:
        run_id = db.get(AutoFix, fix["id"]).run_id
    _finish_run(run_id, "FREED|0\n")
    _sweep()
    fix = c.get("/v1/autofix").json()["fixes"][0]
    assert fix["status"] == "failed"
    t = _ticket(c, fix["ticket_id"])
    assert t["status"] == "open" and t["assignee"] == ""


def test_firewall_change_needs_approval(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.services import llm

    _enable(c)
    d = _dev(c, org_id, "ws-03")
    _alert(org_id, d["id"], "security", "ws-03: RDP is reachable on the network", "warning")
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM('{"fix": "firewall_block", "reason": "RDP open to the LAN"}'))
    _sweep()
    fix = c.get("/v1/autofix").json()["fixes"][0]
    assert fix["mode"] == "approval" and fix["status"] == "awaiting_approval" and fix["approval_id"]
    from app.core.db import SessionLocal
    from app.models.models import Approval, ScriptRun

    with SessionLocal() as db:
        assert db.query(ScriptRun).filter(ScriptRun.device_id == d["id"]).count() == 0  # nothing ran yet
        payload = json.loads(db.get(Approval, fix["approval_id"]).payload)
        assert "-LocalPort 3389" in payload["body"]
    r = c.post(f"/v1/approvals/{fix['approval_id']}/deny", json={"reason": "we use RDP"})
    assert r.status_code in (200, 204), r.text
    _sweep()
    fix = c.get("/v1/autofix").json()["fixes"][0]
    assert fix["status"] == "declined" and _ticket(c, fix["ticket_id"])["status"] == "closed"


def test_settings_admin_only_and_validated(auth_client):
    c, org_id, _ = auth_client
    assert c.put("/v1/autofix/settings", json={"enabled": True, "playbooks": ["format_disk"]}).status_code == 422
    view = c.get("/v1/autofix").json()
    assert view["enabled"] is False and {p["key"] for p in view["playbooks"]} >= {"disk_temp", "firewall_block"}
    assert next(p for p in view["playbooks"] if p["key"] == "firewall_block")["mode"] == "approval"


def test_repeat_escalation_is_recorded_once(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.core.db import SessionLocal
    from app.models.models import Alert, AutoFix
    from app.services import llm

    _enable(c)
    d = _dev(c, org_id, "ws-77")
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM('{"fix": "disk_temp", "reason": "r"}'))
    _alert(org_id, d["id"], "storage.full", "ws-77 C: 96% full")
    _sweep()
    for msg in ("ws-77 C: 97% full", "ws-77 Disk at 97%", "ws-77 C: 98% full"):
        with SessionLocal() as db:
            db.query(Alert).filter(Alert.device_id == d["id"]).update({"acked": True})
            db.commit()
        _alert(org_id, d["id"], "storage.full", msg)
        _sweep()
    with SessionLocal() as db:
        rows = db.query(AutoFix).filter(AutoFix.device_id == d["id"]).all()
    assert sorted(r.status for r in rows) == ["running", "skipped"]  # one fix, one "left for a person", not one per alert


def _check_run(fix_id):
    from app.core.db import SessionLocal
    from app.models.models import AutoFix

    with SessionLocal() as db:
        return json.loads(db.get(AutoFix, fix_id).detail)["check_run_id"]


def _to_verifying(c, org_id, monkeypatch, name, kind, message, key, output, os_name="Win 11"):
    from app.services import llm

    _enable(c, (key,))
    d = _dev(c, org_id, name, os_name)
    _alert(org_id, d["id"], kind, message)
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM('{"fix": "%s", "reason": "r"}' % key))
    _sweep()
    fix = c.get("/v1/autofix").json()["fixes"][0]
    from app.core.db import SessionLocal
    from app.models.models import AutoFix

    with SessionLocal() as db:
        run_id = db.get(AutoFix, fix["id"]).run_id
    _finish_run(run_id, output)
    _sweep()
    return d, c.get("/v1/autofix").json()["fixes"][0]


def test_disk_still_full_after_cleanup_is_handed_to_a_person(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    _, fix = _to_verifying(c, org_id, monkeypatch, "ws-full", "storage.full", "ws-full D:\\ is 97% full", "disk_temp", "FREED|209715200\n")
    assert fix["status"] == "verifying"
    _sweep()
    from app.core.db import SessionLocal
    from app.models.models import Script, ScriptRun

    run_id = _check_run(fix["id"])
    with SessionLocal() as db:
        assert "DeviceID='D:'" in db.get(Script, db.get(ScriptRun, run_id).script_id).body  # measures the volume that alerted
    _finish_run(run_id, "CHECK|96\n")
    _sweep()
    fix = c.get("/v1/autofix").json()["fixes"][0]
    assert fix["status"] == "failed" and fix["detail"]["check_passed"] is False
    assert _ticket(c, fix["ticket_id"])["status"] == "open"
    notes = c.get(f"/v1/tickets/{fix['ticket_id']}/comments").json()
    assert any("96% full" in n["body"] and "technician" in n["body"] for n in notes)


def test_a_check_that_returns_nothing_does_not_close_the_ticket(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    _, fix = _to_verifying(c, org_id, monkeypatch, "srv-mute", "storage.full", "srv-mute / is 97% full", "disk_temp", "FREED|1048576\n", "Ubuntu 24.04")
    _sweep()
    _finish_run(_check_run(fix["id"]), "awk: command not found\n", code=127)
    _sweep()
    fix = c.get("/v1/autofix").json()["fixes"][0]
    assert fix["status"] == "failed" and _ticket(c, fix["ticket_id"])["status"] == "open"


def test_service_that_stops_again_is_not_closed(auth_client, monkeypatch):
    import datetime as dt

    from app.services import autofix

    c, org_id, _ = auth_client
    _, fix = _to_verifying(c, org_id, monkeypatch, "ws-svc", "monitor.service", "ws-svc: service Spooler is stopped", "service_restart", "SERVICE|Running\n")
    assert fix["status"] == "verifying"
    _sweep()
    assert "check_run_id" not in c.get("/v1/autofix").json()["fixes"][0]["detail"]  # waits before checking
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=4)
    monkeypatch.setattr(autofix, "_now", lambda: later)
    _sweep()
    _finish_run(_check_run(fix["id"]), "CHECK|Stopped\n")
    _sweep()
    fix = c.get("/v1/autofix").json()["fixes"][0]
    assert fix["status"] == "failed" and fix["detail"]["check_result"] == "the service is stopped"
    assert _ticket(c, fix["ticket_id"])["status"] == "open"


def test_end_user_ticket_is_picked_up_checked_and_answered(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.core.db import SessionLocal
    from app.models.models import Device
    from app.services import llm

    cust = c.post("/v1/customers", json={"org_id": org_id, "name": "Harbor Dental"}).json()
    d = _dev(c, org_id, "front-desk")
    other = _dev(c, org_id, "not-theirs")
    with SessionLocal() as db:
        db.get(Device, d["id"]).customer_id = cust["id"]
        db.commit()
    link = c.post("/v1/portal/links", json={"customer_id": cust["id"], "contact_email": "pat@e2e-test.dev"}).json()
    h = {"X-Portal-Token": link["token"]}
    assert c.get("/v1/portal/me", headers=h).json()["computers"] == [{"id": d["id"], "hostname": "front-desk"}]
    bad = c.post("/v1/portal/tickets", headers=h, json={"title": "Out of space", "device_id": other["id"], "problem": "disk_space"})
    assert bad.status_code == 404
    unrelated = c.post("/v1/portal/tickets", headers=h, json={"title": "Printer is jammed", "device_id": d["id"]}).json()
    theirs = c.post("/v1/portal/tickets", headers=h, json={"title": "Out of space", "device_id": d["id"], "problem": "disk_space"}).json()
    notes = c.get(f"/v1/tickets/{theirs['id']}/comments").json()
    assert "front-desk" in notes[0]["body"] and notes[0]["public"] is False

    _enable(c, ("disk_temp",))
    _alert(org_id, d["id"], "storage.full", "front-desk C:\\ is 96% full")
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM('{"fix": "disk_temp", "reason": "r"}'))
    _sweep()
    fix = c.get("/v1/autofix").json()["fixes"][0]
    assert fix["ticket_id"] == theirs["id"]  # their ticket, not a new one, and not the printer ticket
    from app.models.models import AutoFix

    with SessionLocal() as db:
        run_id = db.get(AutoFix, fix["id"]).run_id
    _finish_run(run_id, "FREED|21474836480\n")
    _sweep()
    _sweep()
    _finish_run(_check_run(fix["id"]), "CHECK|62\n")
    _sweep()
    assert _ticket(c, theirs["id"])["status"] == "closed"
    assert _ticket(c, unrelated["id"])["status"] == "open"
    seen = c.get(f"/v1/portal/tickets/{theirs['id']}", headers=h).json()["comments"]
    assert [x["body"] for x in seen] == ["We freed up space on your computer and checked that it worked. Reply here if you still see the problem."]
