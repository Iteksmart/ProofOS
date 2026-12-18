"""A maintenance window holds back offline, limit and check alerts, and nothing is lost when it ends."""
import datetime as dt

from app.core.db import SessionLocal
from app.models.models import Alert, AlertMute, AlertThreshold, Device, DeviceMetric
from app.services import status_sync, thresholds


def now():
    return dt.datetime.now(dt.timezone.utc)


def _device(c, org_id, silent_minutes=20):
    pc = c.post("/v1/devices", json={"org_id": org_id, "hostname": "FILES-01", "os": "Windows Server 2022"}).json()["id"]
    with SessionLocal() as db:
        d = db.get(Device, pc)
        d.agent_version, d.status, d.last_seen = "1.0.0", "online", now() - dt.timedelta(minutes=silent_minutes)
        db.add(DeviceMetric(org_id=org_id, device_id=pc, cpu=10, mem=10, disk=99))
        db.commit()
    return pc


def _window(org_id, pc, starts=-30, ends=30, kind=""):
    with SessionLocal() as db:
        m = AlertMute(org_id=org_id, device_id=pc, kind=kind, reason="patching", starts_at=now() + dt.timedelta(minutes=starts),
                      ends_at=now() + dt.timedelta(minutes=ends), created_by="t")
        db.add(m)
        db.commit()
        return m.id


def _sweep(org_id):
    with SessionLocal() as db:
        return status_sync.sync_device_statuses(db, org_id)


def _alerts(pc):
    with SessionLocal() as db:
        return [a.kind for a in db.query(Alert).filter(Alert.device_id == pc).order_by(Alert.id)]


def _end(mute):
    with SessionLocal() as db:
        db.get(AlertMute, mute).ends_at = now() - dt.timedelta(seconds=1)
        db.commit()


def test_offline_is_held_during_the_window_and_raised_once_after_it(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id)
    mute = _window(org_id, pc)
    assert _sweep(org_id) == {"changed": 1, "alerts": 0}
    assert _sweep(org_id) == {"changed": 0, "alerts": 0}
    _end(mute)
    assert _sweep(org_id) == {"changed": 0, "alerts": 1}
    with SessionLocal() as db:
        db.query(Alert).filter(Alert.device_id == pc).update({"acked": True})
        db.commit()
    assert _sweep(org_id) == {"changed": 0, "alerts": 0}
    assert _alerts(pc) == ["device_offline"]


def test_a_computer_back_before_the_window_ends_raises_nothing(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id)
    mute = _window(org_id, pc)
    _sweep(org_id)
    with SessionLocal() as db:
        db.get(Device, pc).last_seen = now()
        db.commit()
    _sweep(org_id)
    _end(mute)
    _sweep(org_id)
    assert _alerts(pc) == []


def test_an_old_window_does_not_reopen_an_old_silence(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, silent_minutes=60)
    _window(org_id, pc, starts=-600, ends=-300)
    with SessionLocal() as db:
        db.get(Device, pc).status = "offline"
        db.commit()
    assert _sweep(org_id) == {"changed": 0, "alerts": 0}


def test_limits_wait_for_the_window_to_end(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, silent_minutes=0)
    with SessionLocal() as db:
        db.add(AlertThreshold(org_id=org_id, metric="disk", limit=90, samples=1, severity="critical", enabled=True, device_type=""))
        db.commit()
    mute = _window(org_id, pc)
    with SessionLocal() as db:
        assert thresholds.evaluate(db, db.get(Device, pc)) == []
    assert _alerts(pc) == []
    _end(mute)
    with SessionLocal() as db:
        thresholds.evaluate(db, db.get(Device, pc))
    assert _alerts(pc) == ["threshold_disk"]


def test_a_reported_check_is_recorded_but_not_alerted(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, silent_minutes=0)
    mute = _window(org_id, pc)
    body = {"org_id": org_id, "device_id": pc, "kind": "ping", "status": "critical", "latency_ms": 0}
    assert c.post("/v1/monitor", json=body).status_code == 201
    assert _alerts(pc) == []
    _end(mute)
    assert c.post("/v1/monitor", json=body).status_code == 201
    assert _alerts(pc) == ["ping"]
