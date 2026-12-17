"""Related alerts become one incident, go to whoever is on call, and never cross clients or workspaces."""
import datetime as dt
import json

import pytest

from app.core.db import SessionLocal
from app.models.models import Alert, AlertIncident, DeviceMetric, OnCallShift, TelemetryEvent, User
from app.services import escalation, incidents


def now():
    return dt.datetime.now(dt.timezone.utc)


def _device(c, org_id, host, customer_id=None):
    r = c.post("/v1/devices", json={"org_id": org_id, "hostname": host, "os": "Windows 11", "customer_id": customer_id})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _alert(org_id, device_id, message, minutes_ago=0, **kw):
    with SessionLocal() as db:
        a = Alert(org_id=org_id, device_id=device_id, message=message, severity="critical", created_at=now() - dt.timedelta(minutes=minutes_ago), **kw)
        db.add(a)
        db.commit()
        return a.id


def _sweep():
    with SessionLocal() as db:
        return incidents.sweep(db)


@pytest.fixture
def mail(monkeypatch):
    sent = []
    monkeypatch.setattr(escalation, "_email", lambda to, subject, body: sent.append((to, subject, body)))
    return sent


def test_fifteen_alerts_from_one_client_are_one_incident(auth_client, mail):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    pcs = [_device(c, org_id, f"ACME-{n}", acme) for n in range(15)]
    for n, pc in enumerate(pcs):
        _alert(org_id, pc, f"ACME-{n} is offline", minutes_ago=15 - n)
    assert _sweep() == 1
    rows = c.get("/v1/incidents").json()
    assert len(rows) == 1 and rows[0]["alerts"] == 15 and "Acme" in rows[0]["title"]
    _alert(org_id, pcs[0], "ACME-0 disk full")
    assert _sweep() == 0
    assert c.get("/v1/incidents").json()[0]["alerts"] == 16


def test_unrelated_alerts_stay_apart(auth_client):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    globex = c.post("/v1/customers", json={"name": "Globex"}).json()["id"]
    a, g = _device(c, org_id, "ACME-1", acme), _device(c, org_id, "GLOBEX-1", globex)
    _alert(org_id, a, "Acme offline")
    _alert(org_id, g, "Globex offline")
    _alert(org_id, a, "too far apart", minutes_ago=50)
    _alert(org_id, a, "already cleared", acked=True)
    _alert(org_id, a, "marked unrelated", no_group=True)
    assert _sweep() == 0
    assert c.get("/v1/incidents").json() == []


def test_goes_to_the_person_on_call_once(auth_client, mail):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "PC-1")
    _alert(org_id, pc, "disk full")
    _alert(org_id, pc, "service stopped")
    _sweep()
    assert mail == []  # nobody is scheduled
    with SessionLocal() as db:
        me = db.query(User).filter(User.org_id == org_id).first()
        db.add(OnCallShift(org_id=org_id, user_id=me.id, starts_at=now() - dt.timedelta(hours=1), ends_at=now() + dt.timedelta(hours=1)))
        db.commit()
        email = me.email
    _sweep()
    _sweep()
    assert [m[0] for m in mail] == [email] and "disk full" in mail[0][2]
    assert c.get("/v1/incidents").json()[0]["assigned_to"]["email"] == email


def test_timeline_has_logs_load_and_only_this_computer(auth_client):
    c, org_id, _ = auth_client
    pc, other = _device(c, org_id, "PC-1"), _device(c, org_id, "PC-2")
    _alert(org_id, pc, "disk full", minutes_ago=5)
    _alert(org_id, pc, "service stopped", minutes_ago=2)
    with SessionLocal() as db:
        t = now() - dt.timedelta(minutes=4)
        db.add(TelemetryEvent(org_id=org_id, kind="log", service="spooler", severity="ERROR", body="write failed", attributes=json.dumps({"host.name": "PC-1"}), observed_at=t))
        db.add(TelemetryEvent(org_id=org_id, kind="log", service="spooler", severity="ERROR", body="someone else", attributes=json.dumps({"host.name": "PC-2"}), observed_at=t))
        db.add(DeviceMetric(org_id=org_id, device_id=pc, cpu=97, mem=61, disk=99, created_at=t))
        db.add(DeviceMetric(org_id=org_id, device_id=other, cpu=12, mem=20, disk=30, created_at=t))
        db.add(Alert(org_id=org_id, kind="slo_breach", message="[SLO checkout] errors high", severity="critical", created_at=t))
        db.commit()
    _sweep()
    iid = c.get("/v1/incidents").json()[0]["id"]
    d = c.get(f"/v1/incidents/{iid}").json()
    texts = [e["text"] for e in d["events"]]
    assert "write failed" in texts and "someone else" not in texts
    assert {e["type"] for e in d["events"]} == {"alert", "log", "slo"}
    assert d["load"] == [{"hostname": "PC-1", "cpu": 97, "mem": 61, "disk": 99, "samples": 1}]


def test_take_remove_and_resolve(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "PC-1")
    first = _alert(org_id, pc, "disk full")
    _alert(org_id, pc, "service stopped")
    _sweep()
    iid = c.get("/v1/incidents").json()[0]["id"]
    assert c.post(f"/v1/incidents/{iid}/ack").json()["acked_by"]
    with SessionLocal() as db:
        assert all(a.escalated_at is not None and not a.acked for a in db.query(Alert).filter(Alert.incident_id == iid))
    assert c.post(f"/v1/incidents/{iid}/alerts/{first}/unrelated").json()["alerts"] == 1
    assert c.post(f"/v1/incidents/{iid}/resolve").json()["status"] == "resolved"
    with SessionLocal() as db:
        assert db.get(Alert, first).acked is False  # the one marked unrelated is left alone
    assert c.post(f"/v1/incidents/{iid}/resolve").status_code == 409


def test_closes_itself_when_every_alert_recovers(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "PC-1")
    ids = [_alert(org_id, pc, "one"), _alert(org_id, pc, "two")]
    _sweep()
    with SessionLocal() as db:
        db.get(Alert, ids[0]).acked = True
        db.commit()
    _sweep()
    assert len(c.get("/v1/incidents").json()) == 1
    with SessionLocal() as db:
        db.get(Alert, ids[1]).acked = True
        db.commit()
    _sweep()
    assert c.get("/v1/incidents").json() == []
    assert len(c.get("/v1/incidents?status=resolved").json()) == 1


def test_another_workspace_is_refused(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "PC-1")
    aid = _alert(org_id, pc, "one")
    _alert(org_id, pc, "two")
    _sweep()
    iid = c.get("/v1/incidents").json()[0]["id"]
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    h = {"Authorization": f"Bearer {b['access_token']}"}
    assert c.get("/v1/incidents", headers=h).json() == []
    assert c.get(f"/v1/incidents/{iid}", headers=h).status_code == 404
    for path in ("ack", "resolve", f"alerts/{aid}/unrelated"):
        assert c.post(f"/v1/incidents/{iid}/{path}", headers=h).status_code == 404
    assert c.post(f"/v1/incidents/{iid}/assign", headers=h, json={"user_id": 1}).status_code == 404
    with SessionLocal() as db:
        outsider = db.query(User).filter(User.org_id != org_id).first().id
    assert c.post(f"/v1/incidents/{iid}/assign", json={"user_id": outsider}).status_code == 422
