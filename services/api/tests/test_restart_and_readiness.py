"""Restarting a stopped service is opt-in and verified; a drop in recovery readiness opens one ticket."""
from __future__ import annotations

from app.models.models import Alert, ContinuumService, Device, Ticket
from app.services import autofix, continuum


def _alert(message):
    return Alert(kind="monitor.service", severity="critical", message=message)


def test_restart_is_offered_only_for_a_plain_stopped_service():
    win, mac = Device(hostname="a", os="Windows 11"), Device(hostname="b", os="macOS 15")
    stopped = _alert("Print spooler: service Spooler is stopped (2 consecutive failures)")
    assert autofix.candidates(stopped, win, ["service_restart"]) == ["service_restart"]
    assert autofix.candidates(stopped, win, autofix.DEFAULT_ON) == []  # off until an admin turns it on
    assert autofix.candidates(stopped, mac, ["service_restart"]) == []
    for bad in ("x: service Spooler not found", "x: service a'; rm -rf / # is stopped", "x: service -H is stopped"):
        assert autofix.candidates(_alert(bad), win, ["service_restart"]) == []
    assert "Start-Service -Name 'Spooler'" in autofix._command("service_restart", win, stopped)
    linux = autofix._command("service_restart", Device(hostname="c", os="Ubuntu 24.04"), _alert("n: service nginx is failed"))
    assert "systemctl restart -- 'nginx'" in linux


def test_readiness_drop_opens_one_ticket(auth_client):
    c, org_id, _ = auth_client
    from app.core.db import SessionLocal

    sid = c.post("/v1/continuum/services", json={"name": "Payroll", "device_ids": []}).json()["id"]
    with SessionLocal() as db:
        count = lambda: db.query(Ticket).filter(Ticket.org_id == org_id, Ticket.title == "Recovery readiness dropped: Payroll").count()  # noqa: E731
        continuum.watch_readiness(db, force=True)
        assert count() == 0  # never ready, so nothing dropped
        db.get(ContinuumService, sid).last_status = "ready"
        db.commit()
        continuum.watch_readiness(db, force=True)
        continuum.watch_readiness(db, force=True)
        assert count() == 1


def test_stopped_service_is_restarted_and_the_ticket_closes(auth_client, monkeypatch):
    from app.services import llm
    from tests.test_autofix import FakeLLM, _alert as raise_it, _dev, _enable, _finish_run, _sweep, _ticket

    c, org_id, _ = auth_client
    d = _dev(c, org_id)
    raise_it(org_id, d["id"], "monitor.service", "Spooler check: service Spooler is stopped (2 consecutive failures)")
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM('{"fix": "service_restart", "reason": "It stopped."}'))
    _enable(c, ("service_restart",))
    assert _sweep()["started"] == 1
    fix = c.get("/v1/autofix").json()["fixes"][0]
    from app.core.db import SessionLocal
    from app.models.models import AutoFix

    with SessionLocal() as db:
        run_id = db.get(AutoFix, fix["id"]).run_id
    _finish_run(run_id, "SERVICE|Running")
    _sweep()
    waiting = c.get("/v1/autofix").json()["fixes"][0]
    assert waiting["status"] == "verifying" and _ticket(c, waiting["ticket_id"])["status"] == "in_progress"
    import datetime as dt
    import json

    from app.services import autofix

    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=4)
    monkeypatch.setattr(autofix, "_now", lambda: later)
    _sweep()
    with SessionLocal() as db:
        check_id = json.loads(db.get(AutoFix, fix["id"]).detail)["check_run_id"]
    _finish_run(check_id, "CHECK|Running")
    _sweep()
    done = c.get("/v1/autofix").json()["fixes"][0]
    assert done["status"] == "fixed" and _ticket(c, done["ticket_id"])["status"] == "closed"
