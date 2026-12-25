"""The check after a change: measured from real signals, honest when nothing can be measured, workspace-scoped."""
import datetime as dt
import json

from app.core.db import SessionLocal
from app.models.models import Alert, ChangeRequest, Device, MonitorCheck, ProofRecord, Ticket, TicketComment, User
from app.services import change_postcheck


def now():
    return dt.datetime.now(dt.timezone.utc)


def _device(c, org_id, host, agent=True):
    r = c.post("/v1/devices", json={"org_id": org_id, "hostname": host, "os": "Windows Server 2022"})
    assert r.status_code == 201, r.text
    if not agent:
        with SessionLocal() as db:
            db.get(Device, r.json()["id"]).secret_hash = ""
            db.commit()
    return r.json()["id"]


def _change(org_id, device_ids, minutes_ago=30, ticket_id=None, status="implemented"):
    with SessionLocal() as db:
        uid = db.query(User.id).filter(User.org_id == org_id).first()[0]
        ch = ChangeRequest(org_id=org_id, title="Patch the file server", status=status, requester_id=uid, ticket_id=ticket_id,
                           device_ids=json.dumps(device_ids), implemented_at=now() - dt.timedelta(minutes=minutes_ago))
        db.add(ch)
        db.commit()
        return ch.id


def _seen(device_id, minutes_ago):
    with SessionLocal() as db:
        db.get(Device, device_id).last_seen = now() - dt.timedelta(minutes=minutes_ago)
        db.commit()


def _run(c, cid):
    r = c.post(f"/v1/changes/{cid}/postcheck")
    assert r.status_code == 200, r.text
    return r.json()["postcheck"]


def test_a_computer_that_reported_in_afterwards_passes(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "FILES-01")
    _seen(pc, 2)
    check = _run(c, _change(org_id, [pc]))
    assert check["status"] == "passed" and check["computers"][0]["good"] == ["reported in after the change"]


def test_silence_since_the_change_fails(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "FILES-01")
    _seen(pc, 120)
    check = _run(c, _change(org_id, [pc]))
    assert check["status"] == "failed" and check["computers"][0]["problems"] == ["has not reported in since the change"]
    with SessionLocal() as db:
        raised = db.query(Alert).filter(Alert.org_id == org_id, Alert.kind == "change.postcheck", Alert.acked.is_(False)).all()
    assert len(raised) == 1 and "found a problem on FILES-01" in raised[0].message
    _seen(pc, 0)
    assert _run(c, _change(org_id, [pc]))["status"] == "passed"


def test_a_new_critical_alert_or_failing_monitor_fails(auth_client):
    c, org_id, _ = auth_client
    a, b = _device(c, org_id, "A-01"), _device(c, org_id, "B-01")
    for pc in (a, b):
        _seen(pc, 1)
    with SessionLocal() as db:
        db.add(Alert(org_id=org_id, device_id=a, severity="critical", message="Disk is full", created_at=now() - dt.timedelta(minutes=3)))
        db.add(Alert(org_id=org_id, device_id=a, severity="critical", message="before the change", created_at=now() - dt.timedelta(hours=3)))
        db.add(MonitorCheck(org_id=org_id, device_id=b, kind="tcp", target="10.0.0.9:445", status="critical", created_at=now() - dt.timedelta(minutes=2)))
        db.commit()
    check = _run(c, _change(org_id, [a, b]))
    by = {x["hostname"]: x for x in check["computers"]}
    assert check["status"] == "failed"
    assert by["A-01"]["problems"] == ["a critical alert opened: Disk is full"]
    assert by["B-01"]["problems"] == ["tcp check on 10.0.0.9:445 is failing"]


def test_nothing_measurable_is_not_called_fine(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "PRINTER-01", agent=False)
    check = _run(c, _change(org_id, [pc]))
    assert check["status"] == "unchecked" and "has not been confirmed" in check["summary"]
    assert _run(c, _change(org_id, []))["status"] == "unchecked"


def test_unmeasurable_computers_do_not_hide_in_a_pass(auth_client):
    c, org_id, _ = auth_client
    good, blind = _device(c, org_id, "FILES-01"), _device(c, org_id, "PRINTER-01", agent=False)
    _seen(good, 1)
    check = _run(c, _change(org_id, [good, blind]))
    assert check["status"] == "passed" and check["summary"].endswith("Some could not be measured.")


def test_the_sweep_waits_ten_minutes_then_checks_once(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "FILES-01")
    _seen(pc, 1)
    early, due = _change(org_id, [pc], minutes_ago=4), _change(org_id, [pc], minutes_ago=12)
    with SessionLocal() as db:
        assert change_postcheck.sweep(db) == 1
        assert change_postcheck.sweep(db) == 0
    rows = {x["id"]: x for x in c.get(f"/v1/changes?org_id={org_id}").json()}
    assert rows[early]["postcheck"] is None and rows[early]["postcheck_due_at"] is not None
    assert rows[due]["postcheck"]["status"] == "passed"


def test_it_is_written_to_the_ticket_and_signed(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "FILES-01")
    _seen(pc, 1)
    with SessionLocal() as db:
        t = Ticket(org_id=org_id, title="Patch the file server")
        db.add(t)
        db.commit()
        tid = t.id
    _run(c, _change(org_id, [pc], ticket_id=tid))
    with SessionLocal() as db:
        body = db.query(TicketComment).filter(TicketComment.ticket_id == tid).one().body
    assert "Check after change" in body and "FILES-01: reported in after the change" in body
    with SessionLocal() as db:
        assert db.query(ProofRecord).filter(ProofRecord.org_id == org_id, ProofRecord.what == "change.postcheck").count() == 1


def test_only_an_implemented_change_can_be_checked_and_not_from_another_workspace(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "FILES-01")
    assert c.post(f"/v1/changes/{_change(org_id, [pc], status='approved')}/postcheck").status_code == 409
    done = _change(org_id, [pc])
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    assert c.post(f"/v1/changes/{done}/postcheck", headers={"Authorization": f"Bearer {b['access_token']}"}).status_code in (403, 404)
    assert c.post("/v1/changes/999999/postcheck").status_code == 404
