"""Next checks on each likely cause, and what can be reversed around an incident."""
import datetime as dt
import json

from app.core.db import SessionLocal
from app.models.models import AlertIncident, ChangeRequest, Rollout, Script, ScriptRun, User
from app.services import incident_causes
from tests.test_incident_story import _add, _fix, _setup, _story, now


def _change(org_id, pc, plan="", status="implemented", hours=1, title="New print driver"):
    with SessionLocal() as db:
        who = db.query(User.id).filter(User.org_id == org_id).first()[0]
    return _add(ChangeRequest(org_id=org_id, title=title, requester_id=who, status=status, rollback_plan=plan,
                              device_ids=json.dumps([pc]), implemented_at=now() - dt.timedelta(hours=hours)))


def _run(org_id, pc, exit_code=0, status="completed"):
    script = _add(Script(org_id=org_id, name="update", body="x"))
    return _add(ScriptRun(org_id=org_id, device_id=pc, script_id=script, status=status, exit_code=exit_code,
                          created_at=now() - dt.timedelta(hours=1)))


def _rollout(org_id, pc, run, **kw):
    kw.setdefault("name", "Chrome update")
    return _add(Rollout(org_id=org_id, kind="app", status="completed", runs=json.dumps({str(pc): run}),
                        ring_started_at=now() - dt.timedelta(hours=1), **kw))


def test_each_cause_says_what_to_check_and_quotes_the_rollback_plan(auth_client):
    c, org_id, _ = auth_client
    pc, inc, _ = _setup(c, org_id)
    _change(org_id, pc, "Reinstall the old driver.")
    with SessionLocal() as db:
        found = incident_causes.rank(db, db.get(AlertIncident, inc))
    assert found[0]["title"] == "Change: New print driver"
    assert "Its rollback plan: Reinstall the old driver." in found[0]["checks"]


def test_changes_show_their_plan_or_say_there_is_none(auth_client):
    c, org_id, _ = auth_client
    pc, inc, _ = _setup(c, org_id)
    _change(org_id, pc, "Reinstall the old driver.")
    _change(org_id, pc, title="Swap the dock")
    _change(org_id, pc, status="rolled_back", title="Firmware")
    _change(org_id, pc, hours=100, title="Long ago")
    assert [(x["state"], x["title"].split(" on ")[0]) for x in _story(c, inc)["rollback"]] == [
        ("manual", "Change \u201cNew print driver\u201d"), ("none", "Change \u201cSwap the dock\u201d"),
        ("done", "Change \u201cFirmware\u201d")]


def test_a_rollout_is_reversible_until_its_rollback_has_run(auth_client):
    c, org_id, _ = auth_client
    pc, inc, _ = _setup(c, org_id)
    first = _rollout(org_id, pc, _run(org_id, pc))
    assert _story(c, inc)["rollback"] == [{"state": "available", "title": "Rollout \u201cChrome update\u201d on FILES-01",
                                           "text": "Can be rolled back under Software."}]
    back = _rollout(org_id, pc, _run(org_id, pc, exit_code=1), action="rollback", rollback_of=first, name="Roll back")
    item = _story(c, inc)["rollback"]
    assert [x["state"] for x in item] == ["failed"] and f"#{back}" in item[0]["text"]


def test_a_rollout_that_did_not_succeed_has_nothing_to_reverse(auth_client):
    c, org_id, _ = auth_client
    pc, inc, _ = _setup(c, org_id)
    _rollout(org_id, pc, _run(org_id, pc, exit_code=1))
    assert _story(c, inc)["rollback"] == []


def test_only_a_firewall_block_can_be_undone(auth_client):
    c, org_id, _ = auth_client
    pc, inc, alert = _setup(c, org_id)
    _fix(org_id, pc, alert, "fixed", {"check_passed": True})
    assert _story(c, inc)["rollback"] == []
    with SessionLocal() as db:
        from app.models.models import AutoFix
        db.query(AutoFix).filter(AutoFix.org_id == org_id).update({"playbook": "firewall_block"})
        db.commit()
    assert [x["state"] for x in _story(c, inc)["rollback"]] == ["available"]
