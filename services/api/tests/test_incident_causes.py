"""Likely causes come only from recorded evidence, ranked, and only from the right place and time."""
import datetime as dt
import json

from app.core.db import SessionLocal
from app.models.models import (Alert, AlertIncident, ChangeRequest, NetworkConfig, NetworkDevice, Script, ScriptRun,
                               ServiceDependency, ServiceNode, User)
from app.services import incident_causes, incidents


def now():
    return dt.datetime.now(dt.timezone.utc)


def ago(**kw):
    return now() - dt.timedelta(**kw)


def _device(c, org_id, host, customer_id):
    r = c.post("/v1/devices", json={"org_id": org_id, "hostname": host, "os": "Windows 11", "customer_id": customer_id})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _incident(c, org_id):
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    pcs = [_device(c, org_id, f"ACME-{n}", acme) for n in (1, 2)]
    with SessionLocal() as db:
        for n, pc in enumerate(pcs):
            db.add(Alert(org_id=org_id, device_id=pc, kind="device_offline", severity="critical", message="offline", created_at=ago(minutes=10 - n)))
        db.commit()
        incidents.sweep(db)
        iid = db.query(AlertIncident.id).filter(AlertIncident.org_id == org_id).scalar()
    return iid, acme, pcs


def _causes(iid):
    with SessionLocal() as db:
        return incident_causes.rank(db, db.get(AlertIncident, iid))


def _switch(db, org_id, device_id, collector, neighbours):
    nd = NetworkDevice(org_id=org_id, device_id=device_id, collector_id=collector, host="10.0.0.2", neighbors=json.dumps(neighbours))
    db.add(nd)
    db.flush()
    return nd.id


def test_nothing_recorded_means_no_guess(auth_client):
    c, org_id, _ = auth_client
    iid, _, _ = _incident(c, org_id)
    assert _causes(iid) == []


def test_the_switch_they_are_plugged_into_ranks_first(auth_client):
    c, org_id, _ = auth_client
    iid, acme, pcs = _incident(c, org_id)
    sw = _device(c, org_id, "ACME-SWITCH", acme)
    with SessionLocal() as db:
        _switch(db, org_id, sw, pcs[0], [{"remote_name": "acme-1.local"}, {"remote_name": "ACME-2"}])
        db.add(Alert(org_id=org_id, device_id=sw, kind="network.unreachable", severity="critical", message="down", created_at=ago(minutes=12)))
        script = Script(org_id=org_id, name="Clear temp files", body="echo ok")
        db.add(script)
        db.flush()
        db.add(ScriptRun(org_id=org_id, device_id=pcs[0], script_id=script.id, status="completed", exit_code=0, completed_at=ago(hours=10)))
        db.commit()
    found = _causes(iid)
    assert [f["title"] for f in found] == ["ACME-SWITCH", "Job: Clear temp files"]
    assert found[0]["confidence"] == "Likely" and "2 of the affected computers are plugged into it" in found[0]["why"]
    assert found[1]["confidence"] == "Worth checking"


def test_another_clients_switch_is_not_blamed(auth_client):
    c, org_id, _ = auth_client
    iid, _, pcs = _incident(c, org_id)
    globex = c.post("/v1/customers", json={"name": "Globex"}).json()["id"]
    sw = _device(c, org_id, "GLOBEX-SWITCH", globex)
    with SessionLocal() as db:
        _switch(db, org_id, sw, pcs[0], [])
        db.add(Alert(org_id=org_id, device_id=sw, kind="network.unreachable", severity="critical", message="down", created_at=ago(minutes=12)))
        db.commit()
    assert _causes(iid) == []


def test_a_server_they_depend_on_that_failed_first(auth_client):
    c, org_id, _ = auth_client
    iid, acme, pcs = _incident(c, org_id)
    srv = _device(c, org_id, "FILES-01", None)
    with SessionLocal() as db:
        a, b = ServiceNode(org_id=org_id, name="front desk app", device_id=pcs[0]), ServiceNode(org_id=org_id, name="file server", device_id=srv)
        db.add_all([a, b])
        db.flush()
        db.add(ServiceDependency(org_id=org_id, source_id=a.id, target_id=b.id))
        db.add(Alert(org_id=org_id, device_id=srv, severity="critical", message="disk full", created_at=ago(minutes=25)))
        db.commit()
    found = _causes(iid)
    assert found[0]["title"] == "file server" and "disk full" in found[0]["why"] and "before the first alert" in found[0]["why"]


def test_changes_count_only_if_they_touched_these_computers_beforehand(auth_client):
    c, org_id, _ = auth_client
    iid, _, pcs = _incident(c, org_id)
    with SessionLocal() as db:
        who = db.query(User.id).filter(User.org_id == org_id).first()[0]
        common = {"org_id": org_id, "requester_id": who, "status": "implemented"}
        db.add(ChangeRequest(title="New print driver", device_ids=json.dumps([pcs[0]]), implemented_at=ago(hours=1), **common))
        db.add(ChangeRequest(title="Unrelated laptop", device_ids=json.dumps([999999]), implemented_at=ago(hours=1), **common))
        db.add(ChangeRequest(title="Done afterwards", device_ids=json.dumps([pcs[0]]), implemented_at=now(), **common))
        db.commit()
    assert [f["title"] for f in _causes(iid)] == ["Change: New print driver"]


def test_first_config_backup_is_not_a_change_but_a_later_one_is(auth_client):
    c, org_id, _ = auth_client
    iid, acme, pcs = _incident(c, org_id)
    sw = _device(c, org_id, "ACME-FW", acme)
    with SessionLocal() as db:
        nd = _switch(db, org_id, sw, pcs[0], [])
        db.add(NetworkConfig(org_id=org_id, network_device_id=nd, status="success", lines_added=400, finished_at=ago(hours=3)))
        db.commit()
    assert _causes(iid) == []
    with SessionLocal() as db:
        db.add(NetworkConfig(org_id=org_id, network_device_id=nd, status="success", lines_added=4, lines_removed=1, finished_at=ago(minutes=40)))
        db.commit()
    found = _causes(iid)
    assert found[0]["title"] == "Configuration change on ACME-FW" and "4 lines added and 1 removed" in found[0]["why"]


def test_the_incident_endpoint_returns_causes(auth_client):
    c, org_id, _ = auth_client
    iid, _, pcs = _incident(c, org_id)
    with SessionLocal() as db:
        script = Script(org_id=org_id, name="Install updates", body="echo ok")
        db.add(script)
        db.flush()
        for pc in pcs:
            db.add(ScriptRun(org_id=org_id, device_id=pc, script_id=script.id, status="failed", exit_code=1, completed_at=ago(minutes=30)))
        db.commit()
    causes = c.get(f"/v1/incidents/{iid}").json()["causes"]
    assert causes[0]["title"] == "Job: Install updates" and causes[0]["confidence"] == "Possible"
    assert "2 of the affected computers" in causes[0]["why"] and "It failed 2 times" in causes[0]["why"]
