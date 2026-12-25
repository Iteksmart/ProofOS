"""The "an endpoint goes offline" automation trigger: once per outage, held by maintenance windows, safe with scripts."""
import datetime as dt

import pytest

from app.core.db import SessionLocal
from app.models.models import (Alert, AlertIncident, AlertMute, Approval, Automation, AutomationRun, Device, DeviceMetric, KillSwitch, Script,
                               ScriptRun, Ticket)
from app.services import automation_engine, incidents, status_sync


def now():
    return dt.datetime.now(dt.timezone.utc)


def _pc(c, org_id, name="FILES-01", kind="server"):
    pc = c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": "Windows Server 2022", "device_type": kind}).json()["id"]
    with SessionLocal() as db:
        d = db.get(Device, pc)
        d.agent_version, d.status, d.last_seen = "2.13.0", "online", now()
        db.add(DeviceMetric(org_id=org_id, device_id=pc, cpu=1, mem=1, disk=1))
        db.commit()
    return pc


def _rule(org_id, action="alert", autonomy="semi", condition="", script=False):
    with SessionLocal() as db:
        sid = None
        if script:
            s = Script(org_id=org_id, name="fix", body="echo hi", version="1.0.0")
            db.add(s)
            db.flush()
            sid = s.id
        db.add(Automation(org_id=org_id, name="Tell me", trigger="device.offline", action=action, autonomy=autonomy, condition=condition,
                          remediation_script_id=sid, enabled=True))
        db.commit()


def _silent(pc, minutes):
    with SessionLocal() as db:
        db.get(Device, pc).last_seen = now() - dt.timedelta(minutes=minutes)
        db.commit()


def _sweep(org_id):
    with SessionLocal() as db:
        status_sync.sync_device_statuses(db, org_id)


def _runs():
    with SessionLocal() as db:
        return [r.result for r in db.query(AutomationRun).order_by(AutomationRun.id)]


def _rule_alerts():
    with SessionLocal() as db:
        return [(a.message, a.acked) for a in db.query(Alert).filter(Alert.kind == "device.offline").order_by(Alert.id)]


def test_it_fires_once_per_outage_and_closes_when_the_endpoint_is_back(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    _rule(org_id)
    _sweep(org_id)
    _silent(pc, 5)  # quiet, but not offline yet
    _sweep(org_id)
    assert _runs() == []
    _silent(pc, 20)
    _sweep(org_id)
    _sweep(org_id)
    assert _rule_alerts() == [("Automation 'Tell me': FILES-01 went offline", False)]
    _silent(pc, 0)
    _sweep(org_id)
    assert _rule_alerts() == [("Automation 'Tell me': FILES-01 went offline", True)]
    _silent(pc, 20)
    _sweep(org_id)
    assert len(_rule_alerts()) == 2


def test_the_rule_does_not_turn_one_outage_into_an_incident(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    _rule(org_id)
    _silent(pc, 20)
    _sweep(org_id)
    with SessionLocal() as db:
        assert db.query(Alert).filter(Alert.device_id == pc, Alert.acked.is_(False)).count() == 2
        incidents.group(db, now())
        assert db.query(AlertIncident).count() == 0


def test_only_if_limits_the_rule(auth_client):
    c, org_id, _ = auth_client
    server, laptop = _pc(c, org_id), _pc(c, org_id, "LAPTOP-9", "workstation")
    _rule(org_id, condition='{"field":"device_type","op":"eq","value":"server"}')
    _silent(server, 20)
    _silent(laptop, 20)
    _sweep(org_id)
    assert [m for m, _ in _rule_alerts()] == ["Automation 'Tell me': FILES-01 went offline"]


def test_a_maintenance_window_holds_the_rule_until_it_ends(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    _rule(org_id, "remediate", "auto", script=True)
    with SessionLocal() as db:
        m = AlertMute(org_id=org_id, device_id=pc, kind="", reason="patching", starts_at=now() - dt.timedelta(minutes=60), ends_at=now() + dt.timedelta(minutes=30))
        db.add(m)
        db.commit()
        mute = m.id
    _silent(pc, 20)
    _sweep(org_id)
    _sweep(org_id)
    assert _runs() == []
    with SessionLocal() as db:
        db.get(AlertMute, mute).ends_at = now() - dt.timedelta(seconds=1)
        db.commit()
    _sweep(org_id)
    _sweep(org_id)
    assert len(_runs()) == 1 and "reconnects within 24 hours" in _runs()[0]


@pytest.mark.parametrize("autonomy, table", [("auto", ScriptRun), ("semi", Approval), ("manual", Ticket)])
def test_an_endpoint_that_keeps_dropping_does_not_pile_up_work(auth_client, autonomy, table):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    _rule(org_id, "remediate", autonomy, script=True)
    for _ in range(3):
        _silent(pc, 20)
        _sweep(org_id)
        _silent(pc, 0)
        _sweep(org_id)
    assert len(_runs()) == 3 and _runs()[2].endswith("still waiting")
    with SessionLocal() as db:
        assert db.query(table).count() == 1


def test_the_kill_switch_stops_scripts_but_not_messages(auth_client):
    c, org_id, _ = auth_client
    pc = _pc(c, org_id)
    _rule(org_id)
    _rule(org_id, "remediate", "auto", script=True)
    with SessionLocal() as db:
        db.add(KillSwitch(org_id=org_id, engaged=True, reason="stop"))
        db.commit()
    _silent(pc, 20)
    _sweep(org_id)
    with SessionLocal() as db:
        assert db.query(ScriptRun).count() == 0
    assert len(_rule_alerts()) == 1 and "kill switch" in _runs()[1]


def test_a_broken_rule_does_not_stop_the_watch(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    first, second = _pc(c, org_id), _pc(c, org_id, "FILES-02")
    _rule(org_id)
    real = automation_engine.evaluate

    def evaluate(db, org, trigger, context):
        if context["device_id"] == first:
            raise RuntimeError("bad rule")
        return real(db, org, trigger, context)

    monkeypatch.setattr(automation_engine, "evaluate", evaluate)
    _silent(first, 20)
    _silent(second, 20)
    _sweep(org_id)
    assert [m for m, _ in _rule_alerts()] == ["Automation 'Tell me': FILES-02 went offline"]
    with SessionLocal() as db:
        assert db.query(Alert).filter(Alert.kind == "device_offline").count() == 2


def test_a_network_device_that_stops_answering(auth_client):
    c, org_id, _ = auth_client
    col = c.post("/v1/devices", json={"org_id": org_id, "hostname": "col", "os": "Ubuntu 24.04", "device_type": "server"}).json()
    agent = {"X-Agent-Token": col["device_secret"]}
    c.post(f"/v1/devices/{col['id']}/heartbeat", headers=agent, json={"status": "online", "agent_version": "2.5.0"})
    nd = c.post("/v1/network-devices", json={"collector_id": col["id"], "devices": [{"host": "10.0.1.5", "name": "core-sw"}],
                                             "snmp": {"version": "2c", "community": "public"}}).json()["added"][0]
    _rule(org_id)
    _rule(org_id, "remediate", "auto", script=True)

    def poll(up):
        r = c.post(f"/v1/agent/netpolls/{nd['id']}/result?device_id={col['id']}", headers=agent, json={"reachable": up, "snmp_ok": up, "system": {}, "interfaces": []})
        assert r.status_code == 200, r.text

    poll(False)  # never seen answering: a wrong address, not an outage
    assert _runs() == []
    poll(True)
    poll(False)
    poll(False)
    assert len(_rule_alerts()) == 1 and "no agent" in _runs()[1] and len(_runs()) == 2
    with SessionLocal() as db:  # someone acknowledges; it is still the same outage
        db.query(Alert).update({"acked": True})
        db.commit()
    poll(False)
    assert len(_runs()) == 2
    poll(True)
    poll(False)
    assert len(_runs()) == 4
