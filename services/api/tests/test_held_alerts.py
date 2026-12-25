"""Every alert source respects maintenance windows, one-time events are not lost, and attacks are never hidden."""
import copy
import datetime as dt
import json

import pytest

from app.core.db import SessionLocal
from app.models.models import Alert, AlertMute, Automation, Device, HeldAlert, Org, Script, ScriptRun, ServiceSlo
from app.services import automation_engine, discovery, home_apps, monitoring, network_watch, security_ai, security_monitor, slo


def now():
    return dt.datetime.now(dt.timezone.utc)


def _pc(c, org_id, name="FILES-01"):
    return c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": "Windows Server 2022"}).json()["id"]


def _window(org_id, device_id=None, kind="", ends=30):
    with SessionLocal() as db:
        m = AlertMute(org_id=org_id, device_id=device_id, kind=kind, reason="patching", starts_at=now() - dt.timedelta(minutes=30),
                      ends_at=now() + dt.timedelta(minutes=ends), created_by="t")
        db.add(m)
        db.commit()
        return m.id


def _end(mute):
    with SessionLocal() as db:
        db.get(AlertMute, mute).ends_at = now() - dt.timedelta(seconds=1)
        db.commit()


def _release():
    with SessionLocal() as db:
        return monitoring.release_held(db)


def _alerts(org_id):
    with SessionLocal() as db:
        return db.query(Alert).filter(Alert.org_id == org_id).order_by(Alert.id).all()


def _raise(org_id, pc, kind, key="k", severity="warning", message="it broke"):
    with SessionLocal() as db:
        out = monitoring.raise_alert(db, org_id, pc, kind, severity, message, key)[1]
        db.commit()
        return out


def test_a_one_time_event_waits_and_is_raised_once(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    mute = _window(org_id, pc)
    assert _raise(org_id, pc, "backup.failed") == "muted"
    assert _raise(org_id, pc, "backup.failed", severity="critical", message="it broke again") == "muted"
    assert _release() == 0 and _alerts(org_id) == []  # the window is still open
    waiting = c.get("/v1/monitor/held").json()
    assert [(w["message"], w["severity"], w["occurrences"]) for w in waiting] == [("it broke again", "critical", 2)]
    listed = c.get("/v1/monitor/mutes").json()[0]
    assert (listed["held"], listed["suppressed"]) == (1, 2)
    _end(mute)
    assert _release() == 1 and _release() == 0
    (alert,) = _alerts(org_id)
    assert alert.kind == "backup.failed" and alert.device_id == pc and alert.severity == "critical" and alert.occurrences == 2
    assert alert.message == "it broke again (Held back during maintenance: patching)"
    assert c.get("/v1/monitor/held").json() == []
    assert _raise(org_id, pc, "backup.failed") == "repeat"  # the same alert, not a second one
    with SessionLocal() as db:
        assert monitoring.resolve_alert(db, org_id, pc, "backup.failed", "k") is True


def test_a_problem_that_clears_during_the_window_is_dropped(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    mute = _window(org_id, pc)
    _raise(org_id, pc, "network.link_down")
    with SessionLocal() as db:
        monitoring.resolve_alert(db, org_id, pc, "network.link_down", "k")
        db.commit()
    _end(mute)
    assert _release() == 0 and _alerts(org_id) == []


def test_a_second_window_keeps_it_waiting(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    first = _window(org_id, pc)
    _raise(org_id, pc, "ansible")
    second = _window(org_id, None)
    _end(first)
    assert _release() == 0
    _end(second)
    assert _release() == 1


@pytest.mark.parametrize("kind", ["security.incident", "security.auto_response"])
def test_attacks_come_through_unless_chosen_by_name(auth_client, kind):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    _window(org_id, pc)
    assert _raise(org_id, pc, kind, severity="critical") == "new"
    named = _window(org_id, pc, kind="group:attacks")
    assert _raise(org_id, pc, kind, key="other") == "muted"
    _end(named)
    assert _release() == 1


def test_a_call_for_help_is_never_held(auth_client):
    c, org_id, _ = auth_client
    _window(org_id)
    with SessionLocal() as db:
        assert monitoring.active_mute(db, org_id, None, "home.help") is None
    assert c.post("/v1/monitor/mutes", json={"kind": "home.help", "reason": "quiet please"}).status_code == 422
    assert c.post("/v1/monitor/mutes", json={"kind": "group:nope", "reason": "quiet please"}).status_code == 422


def test_the_planned_work_itself_is_only_counted(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    mute = _window(org_id, pc)
    for kind in monitoring.EXPECTED:
        assert _raise(org_id, pc, kind) == "muted"
    _end(mute)
    assert _release() == 0 and _alerts(org_id) == []
    assert c.get("/v1/monitor/mutes").json()[0]["suppressed"] == len(monitoring.EXPECTED)


def test_a_group_holds_its_own_alerts_only(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    kinds = {k["kind"]: k["label"] for k in c.get("/v1/monitor/mutes/kinds").json()}
    assert c.post("/v1/monitor/mutes", json={"device_id": pc, "kind": "group:backup", "reason": "new backup disk"}).status_code == 201
    assert c.get("/v1/monitor/mutes").json()[0]["kind_label"] == kinds["group:backup"]
    assert _raise(org_id, pc, "backup.restore_test") == "muted"
    assert _raise(org_id, pc, "storage.full") == "new"


def test_a_recurring_check_is_counted_and_not_held(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    _window(org_id, pc)
    with SessionLocal() as db:
        assert monitoring.raise_alert(db, org_id, pc, "storage.full", "critical", "full", "k", recurring=True) == (None, "muted")
        db.commit()
        assert db.query(HeldAlert).count() == 0


def test_another_workspace_sees_and_loses_nothing(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    _window(org_id, pc)
    _raise(org_id, pc, "ansible")
    with SessionLocal() as db:
        other = Org(name="Other")
        db.add(other)
        db.commit()
        other_id = other.id
        assert monitoring.drop_held(db, other_id, db.query(HeldAlert).one().fingerprint) is False
        assert monitoring.active_mute(db, other_id, None, "ansible") is None


def test_deleting_the_computer_drops_what_was_waiting(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    mute = _window(org_id, pc)
    _raise(org_id, pc, "ansible")
    assert c.delete(f"/v1/devices/{pc}").status_code == 204
    _end(mute)
    assert _release() == 0 and _alerts(org_id) == []


# ------------------------------------------------------------------------------------------- outside alerts
def _hook(c, org_id):
    row = c.post(f"/v1/integrations/connections?org_id={org_id}", json={"name": "Graf", "provider": "grafana"}).json()

    def send(status, name="Queue stuck"):
        r = c.post(f"/v1/integrations/webhooks/{row['id']}", headers={"X-Integration-Token": row["token"]},
                   json={"alerts": [{"status": status, "labels": {"alertname": name, "severity": "critical"}, "annotations": {}}]})
        assert r.status_code == 202, r.text
    return send


def test_an_outside_alert_waits_and_later_updates_reach_the_same_alert(auth_client):
    c, org_id, _ = auth_client
    send = _hook(c, org_id)
    mute = _window(org_id)
    send("firing")
    send("firing")
    assert _alerts(org_id) == []
    _end(mute)
    assert _release() == 1
    send("firing")
    (alert,) = _alerts(org_id)
    assert alert.kind == "grafana" and not alert.acked
    send("resolved")
    (alert,) = _alerts(org_id)
    assert alert.acked
    send("firing")
    (alert,) = _alerts(org_id)
    assert not alert.acked  # reopened, not duplicated


def test_an_acknowledged_released_alert_is_not_raised_again(auth_client):
    c, org_id, _ = auth_client
    send = _hook(c, org_id)
    mute = _window(org_id)
    send("firing")
    _end(mute)
    _release()
    with SessionLocal() as db:
        db.query(Alert).update({"acked": True})
        db.commit()
    send("firing")
    (alert,) = _alerts(org_id)
    assert alert.acked


def test_an_outside_alert_that_resolves_in_the_window_is_dropped(auth_client):
    c, org_id, _ = auth_client
    send = _hook(c, org_id)
    mute = _window(org_id)
    send("firing")
    send("resolved")
    _end(mute)
    assert _release() == 0 and _alerts(org_id) == []


def test_an_old_outside_alert_does_not_reopen_in_the_window(auth_client):
    c, org_id, _ = auth_client
    send = _hook(c, org_id)
    send("firing")
    send("resolved")
    mute = _window(org_id)
    send("firing")
    assert [a.acked for a in _alerts(org_id)] == [True]
    _end(mute)
    assert _release() == 1
    send("resolved")
    assert [a.acked for a in _alerts(org_id)] == [True, True]


# ------------------------------------------------------------------------------------------- the other sources
def test_automation_alerts_wait(auth_client):
    c, org_id, _ = auth_client
    with SessionLocal() as db:
        db.add(Automation(org_id=org_id, name="Tell me", trigger="ticket.opened", action="alert", condition="", enabled=True))
        db.commit()
    mute = _window(org_id, kind="group:automations")
    with SessionLocal() as db:
        (run,) = automation_engine.evaluate(db, org_id, "ticket.opened", {"ticket_id": 7})
        assert "held back" in run.result
    assert _alerts(org_id) == []
    _end(mute)
    assert _release() == 1
    assert "Tell me" in _alerts(org_id)[0].message


def test_a_service_objective_is_raised_by_the_next_check(auth_client):
    c, org_id, _ = auth_client
    with SessionLocal() as db:
        db.add(ServiceSlo(org_id=org_id, service="shop", max_error_rate=0.01, max_p95_ms=0, window_minutes=5, min_requests=1))
        db.commit()
    mute = _window(org_id)
    real = slo.evaluate
    slo.evaluate = lambda db, row: {"service": row.service, "status": "breaching", "reasons": ["errors"]}
    try:
        with SessionLocal() as db:
            slo.check(db, org_id)
        assert _alerts(org_id) == []
        _end(mute)
        with SessionLocal() as db:
            slo.check(db, org_id)
            slo.check(db, org_id)
    finally:
        slo.evaluate = real
    assert [a.kind for a in _alerts(org_id)] == ["slo_breach"]


def test_a_security_finding_fixed_in_the_window_is_forgotten(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    _pc(c, org_id, "web-01")
    monkeypatch.setattr("app.services.llm.get_llm_client", lambda *a, **k: None)
    facts = {"scope": "fleet", "endpoint_count": 1, "endpoints": [{"name": "web-01"}], "posture_failures": [{"endpoint": "web-01", "failing": ["Firewall", "Disk encryption"]}],
             "open_vulnerabilities": [], "open_alerts": [], "missing_important_patches": [], "exposed_services": [], "active_directory": None}
    monkeypatch.setattr(security_ai, "gather", lambda db, org, *a, **k: copy.deepcopy(facts))
    mute = _window(org_id)
    with SessionLocal() as db:
        security_monitor.review(db, org_id)
        assert db.query(HeldAlert).count() == 2 and db.query(Alert).count() == 0
        facts["posture_failures"] = [{"endpoint": "web-01", "failing": ["Firewall"]}]
        security_monitor.review(db, org_id)
        assert db.query(HeldAlert).count() == 1
    _end(mute)
    assert _release() == 1
    (alert,) = _alerts(org_id)
    assert "Firewall" in alert.message
    with SessionLocal() as db:
        security_monitor.review(db, org_id, force=True)
    assert len(_alerts(org_id)) == 1


def test_home_new_devices_wait_and_new_apps_are_counted(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    mute = _window(org_id)
    with SessionLocal() as db:
        org = db.get(Org, org_id)
        org.kind, org.known_hosts = "home", json.dumps(["aa:aa"])
        s = Script(org_id=org_id, name=discovery.SWEEP_SCRIPT, body="x", version="1")
        db.add(s)
        db.flush()
        db.add(ScriptRun(org_id=org_id, device_id=pc, script_id=s.id, status="completed", output="x"))
        db.commit()
        real = discovery.parse_sweep
        discovery.parse_sweep = lambda out: [{"ip": "192.168.1.9", "mac": "bb:bb", "hostname": "tv"}]
        try:
            assert network_watch.check(db, org) == 1
        finally:
            discovery.parse_sweep = real
        home_apps.note_new(db, db.get(Device, pc), {"software": [{"name": "a"}]}, {"software": [{"name": "a"}, {"name": "b"}]})
        db.commit()
    assert _alerts(org_id) == []
    _end(mute)
    assert _release() == 1
    assert _alerts(org_id)[0].kind == "home.new_device"


def test_every_alert_kind_in_the_code_can_be_chosen():
    """A new source must be added to a group, or people cannot choose it."""
    kinds = ["device_offline", "device_stale", "threshold_cpu", "monitor.http", "ping", "tcp", "storage.full", "storage.forecast", "storage.health",
             "backup.failed", "backup.missed", "backup.restore_test", "network.unreachable", "network.snmp", "network.interface", "network.config",
             "network.config_backup", "network.link_down", "network.restarted", "network.snmp_auth_failure", "power.off", "power.failed",
             "continuum.drift", "change.postcheck", "ansible", "slo_breach", "grafana", "alertmanager", "ticket.opened", "security",
             "security.incident", "security.auto_response", "home.new_app", "home.new_device"]
    for kind in kinds:
        found = [g for g in monitoring.GROUPS if monitoring.covers(AlertMute(device_id=None, kind=g), None, kind)]
        assert len(found) == 1, (kind, found)
