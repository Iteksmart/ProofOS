"""The one-screen incident: affected services, actions with who allowed them, checks and signed receipts."""
import datetime as dt
import json

from app.core.db import SessionLocal
from app.core.proof import emit
from app.core.security import create_access_token
from app.models.models import (AccessGrant, Alert, AlertIncident, Approval, AutoFix, Script, ScriptRun, Ticket, User)


def now():
    return dt.datetime.now(dt.timezone.utc)


def _add(row):
    with SessionLocal() as db:
        db.add(row)
        db.commit()
        return row.id


def _setup(c, org_id, status="open"):
    client = c.post("/v1/customers", json={"name": "Harbor Dental"}).json()["id"]
    r = c.post("/v1/devices", json={"org_id": org_id, "hostname": "FILES-01", "os": "Windows Server 2022", "customer_id": client})
    assert r.status_code == 201, r.text
    pc = r.json()["id"]
    inc = _add(AlertIncident(org_id=org_id, scope=f"customer:{client}", title="Several problems at Harbor Dental", status=status,
                             resolved_at=now() if status == "resolved" else None))
    alert = _add(Alert(org_id=org_id, device_id=pc, incident_id=inc, message="service stopped", severity="critical",
                       acked=status == "resolved", created_at=now() - dt.timedelta(minutes=20)))
    return pc, inc, alert


def _story(c, inc):
    r = c.get(f"/v1/incidents/{inc}")
    assert r.status_code == 200, r.text
    return r.json()["story"]


def _fix(org_id, pc, alert, status, detail=None, **kw):
    return _add(AutoFix(org_id=org_id, alert_id=alert, device_id=pc, playbook="service_restart", status=status, detail=json.dumps(detail or {}), **kw))


def test_names_the_client_and_affected_service(auth_client):
    c, org_id, _ = auth_client
    pc, inc, _ = _setup(c, org_id)
    assert c.post("/v1/topology/services", json={"name": "QuickBooks", "device_id": pc, "people": 6}).status_code == 201
    s = _story(c, inc)
    assert s["affected"]["clients"] == ["Harbor Dental"]
    assert s["affected"]["summary"] == "If FILES-01 goes down, QuickBooks (6 people at Harbor Dental) is affected."
    assert s["verdict"] == {"state": "open", "text": "Still open. 1 alert has not cleared."}


def test_a_checked_automatic_fix_with_its_receipt(auth_client):
    c, org_id, _ = auth_client
    pc, inc, alert = _setup(c, org_id, "resolved")
    fix = _fix(org_id, pc, alert, "fixed", {"check_passed": True, "check_result": "the service is running"})
    with SessionLocal() as db:
        emit(db, "autofix.fixed", {"autofix_id": fix}, {}, {"org_id": org_id}, {})
        emit(db, "autofix.fixed", {"autofix_id": fix + 999}, {}, {"org_id": org_id}, {})
        emit(db, "incident.resolved", {"incident_id": inc}, {}, {"org_id": org_id}, {})
    s = _story(c, inc)
    assert s["actions"][0]["state"] == "checked"
    assert s["actions"][0]["result"] == "Checked afterwards: the service is running."
    assert "automatically" in s["actions"][0]["allowed"]
    assert s["verdict"]["text"] == "Resolved. 1 fix was checked afterwards and passed."
    assert [(r["what"], r["verified"]) for r in s["receipts"]] == [("autofix.fixed", True), ("incident.resolved", True)]


def test_resolved_without_a_check_does_not_claim_it_is_fixed(auth_client):
    c, org_id, _ = auth_client
    pc, inc, _ = _setup(c, org_id, "resolved")
    script = _add(Script(org_id=org_id, name="Restart print spooler", body="x"))
    _add(ScriptRun(org_id=org_id, device_id=pc, script_id=script, status="completed", exit_code=0, created_at=now() - dt.timedelta(minutes=5)))
    s = _story(c, inc)
    assert s["actions"][0]["state"] == "ran" and "No separate check" in s["actions"][0]["result"]
    assert s["verdict"]["state"] == "unchecked"


def test_a_failed_check_is_shown_as_failed(auth_client):
    c, org_id, _ = auth_client
    pc, inc, alert = _setup(c, org_id)
    _fix(org_id, pc, alert, "failed", {"check_passed": False, "check_result": "the service is stopped"})
    a = _story(c, inc)["actions"][0]
    assert a["state"] == "failed" and "the service is stopped" in a["result"]


def test_who_approved_and_who_declined(auth_client):
    c, org_id, _ = auth_client
    pc, inc, alert = _setup(c, org_id)
    yes = _add(Approval(org_id=org_id, status="approved", decided_by="sam@msp.test"))
    no = _add(Approval(org_id=org_id, status="denied", decided_by="lee@msp.test"))
    _fix(org_id, pc, alert, "running", mode="approval", approval_id=yes)
    _fix(org_id, pc, alert, "declined", mode="approval", approval_id=no)
    assert sorted(a["allowed"] for a in _story(c, inc)["actions"]) == ["Approved by sam@msp.test", "Declined by lee@msp.test"]


def test_the_fixs_own_runs_are_not_listed_twice(auth_client):
    c, org_id, _ = auth_client
    pc, inc, alert = _setup(c, org_id)
    script = _add(Script(org_id=org_id, name="internal", body="x"))
    run = _add(ScriptRun(org_id=org_id, device_id=pc, script_id=script, status="completed", exit_code=0, created_at=now()))
    check = _add(ScriptRun(org_id=org_id, device_id=pc, script_id=script, status="completed", exit_code=0, created_at=now()))
    _fix(org_id, pc, alert, "fixed", {"check_run_id": check, "check_passed": True}, run_id=run)
    assert [a["kind"] for a in _story(c, inc)["actions"]] == ["autofix"]


def test_access_grants_and_tickets_on_the_affected_computer(auth_client):
    c, org_id, _ = auth_client
    pc, inc, _ = _setup(c, org_id)
    a = _add(User(org_id=org_id, email="tech@msp.test", role="engineer", hashed_password="not-a-login"))
    b = _add(User(org_id=org_id, email="boss@msp.test", role="manager", hashed_password="not-a-login"))
    _add(AccessGrant(org_id=org_id, requester_id=a, approver_id=b, capability="desktop", target_id=pc, reason="See the error", status="approved"))
    _add(Ticket(org_id=org_id, device_id=pc, title="QuickBooks will not open"))
    s = _story(c, inc)
    assert s["actions"][0]["title"] == "Remote desktop for 15 minutes"
    assert s["actions"][0]["allowed"] == "Asked for by tech@msp.test. Approved by boss@msp.test"
    assert [t["title"] for t in s["tickets"]] == ["QuickBooks will not open"]


def test_work_on_other_computers_and_before_the_incident_is_left_out(auth_client):
    c, org_id, _ = auth_client
    pc, inc, _ = _setup(c, org_id)
    other = c.post("/v1/devices", json={"org_id": org_id, "hostname": "OTHER-01", "os": "Windows 11"}).json()["id"]
    script = _add(Script(org_id=org_id, name="Something else", body="x"))
    _add(ScriptRun(org_id=org_id, device_id=other, script_id=script, status="completed", created_at=now()))
    _add(ScriptRun(org_id=org_id, device_id=pc, script_id=script, status="completed", created_at=now() - dt.timedelta(days=2)))
    assert _story(c, inc)["actions"] == []


def test_only_staff_get_the_story(auth_client):
    c, org_id, _ = auth_client
    _, inc, _ = _setup(c, org_id)
    uid = _add(User(org_id=org_id, email="reader@msp.test", role="viewer", hashed_password="not-a-login"))
    token = create_access_token(str(uid), {"email": "reader@msp.test", "role": "viewer", "org_id": org_id})
    r = c.get(f"/v1/incidents/{inc}", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json()["story"] is None


def test_another_workspace_is_refused(auth_client):
    c, org_id, _ = auth_client
    _, inc, _ = _setup(c, org_id)
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    r = c.get(f"/v1/incidents/{inc}", headers={"Authorization": f"Bearer {b['access_token']}"})
    assert r.status_code == 404 and "Harbor" not in r.text
