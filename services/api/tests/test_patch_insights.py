"""Failure reasons, the per-patch catalog, agent check-ins and evidence on an auto-paused rollout."""
import datetime as dt
import json

import pytest

from app.core.db import SessionLocal
from app.models.models import Device, Patch, Rollout, Script, ScriptRun
from app.services import patch_insights, rollouts


@pytest.mark.parametrize("status, output, code", [
    ("completed", "write error: No space left on device", "disk_full"),
    ("completed", "E: Could not get lock /var/lib/dpkg/lock-frontend", "busy"),
    ("completed", "E: dpkg was interrupted, you must manually run dpkg --configure -a", "damaged"),
    ("completed", "Temporary failure resolving 'archive.ubuntu.com'", "network"),
    ("completed", "Installation failed: 0x80070005", "permission"),
    ("completed", "E: Unable to locate package openssl3", "not_found"),
    ("completed", "A reboot is required before this update", "restart"),
    ("completed", "something nobody has seen before", "other"),
    ("expired", "", "no_answer"),
])
def test_classify(status, output, code):
    assert patch_insights.classify(status, output)[0] == code


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _seed(org_id):
    with SessionLocal() as db:
        ok = Device(org_id=org_id, hostname="OK-PC", agent_version="1.4", last_seen=_now())
        bad = Device(org_id=org_id, hostname="FULL-PC", agent_version="1.3", last_seen=_now() - dt.timedelta(days=3))
        bare = Device(org_id=org_id, hostname="NO-AGENT")
        db.add_all([ok, bad, bare])
        db.flush()
        db.add_all([Patch(org_id=org_id, device_id=ok.id, name="KB5050001", status="installed"),
                    Patch(org_id=org_id, device_id=bad.id, name="KB5050001", status="failed"),
                    Patch(org_id=org_id, device_id=bad.id, name="KB5050002", status="pending"),
                    Patch(org_id=org_id, device_id=ok.id, name="KB-old", status="superseded")])
        script = Script(org_id=org_id, name="patch-deploy:1", body="x", version="1.0.0")
        other = Script(org_id=org_id, name="tidy temp files", body="x", version="1.0.0")
        db.add_all([script, other])
        db.flush()
        good_run = ScriptRun(org_id=org_id, device_id=ok.id, script_id=script.id, status="completed", exit_code=0, output="done")
        bad_run = ScriptRun(org_id=org_id, device_id=bad.id, script_id=script.id, status="completed", exit_code=1, output="There is not enough space on the disk")
        unrelated = ScriptRun(org_id=org_id, device_id=bad.id, script_id=other.id, status="completed", exit_code=1, output="Access is denied")
        db.add_all([good_run, bad_run, unrelated])
        db.commit()
        return ok.id, bad.id, good_run.id, bad_run.id


def test_insights_are_counted_from_this_workspace(auth_client):
    c, org_id, _ = auth_client
    empty = c.get("/v1/patching/insights")
    assert empty.status_code == 200, empty.text
    assert empty.json()["failures"]["failed"] == 0 and empty.json()["catalog"] == [] and empty.json()["agents"]["installed"] == 0
    _seed(org_id)
    data = c.get("/v1/patching/insights").json()
    assert data["failures"]["runs"] == 2 and data["failures"]["failed"] == 1
    assert [(r["code"], r["count"], r["endpoints"]) for r in data["failures"]["reasons"]] == [("disk_full", 1, ["FULL-PC"])]
    assert data["catalog"] == [
        {"name": "KB5050001", "installed": 1, "failed": 1, "waiting": 0, "success_percent": 50.0},
        {"name": "KB5050002", "installed": 0, "failed": 0, "waiting": 1, "success_percent": None},
    ]
    assert data["agents"]["installed"] == 2 and data["agents"]["checked_in_24h"] == 1
    assert [d["hostname"] for d in data["agents"]["silent"]] == ["FULL-PC"]


def test_insights_do_not_cross_workspaces(auth_client):
    c, org_id, _ = auth_client
    from app.models.models import Org

    with SessionLocal() as db:
        other = Org(name="Someone else")
        db.add(other)
        db.commit()
        other_id = other.id
    _seed(other_id)
    data = c.get("/v1/patching/insights").json()
    assert data["failures"]["runs"] == 0 and data["catalog"] == [] and data["agents"]["installed"] == 0


def test_an_auto_paused_rollout_says_which_endpoint_and_why(auth_client):
    c, org_id, _ = auth_client
    ok, bad, good_run, bad_run = _seed(org_id)
    with SessionLocal() as db:
        r = Rollout(org_id=org_id, name="December updates", kind="patch", patch_name="KB5050001", status="running", rings=json.dumps([[ok, bad]]),
                    ring_percents="[100]", runs=json.dumps({str(ok): good_run, str(bad): bad_run}), failure_threshold=5, soak_minutes=0, ring_started_at=_now())
        db.add(r)
        db.commit()
        assert rollouts.advance(db, r, {"actor_id": "scheduler", "actor_type": "system"}) == "paused"
        shown = rollouts.out(db, r)["failures"]
    assert [(f["hostname"], f["code"]) for f in shown] == [("FULL-PC", "disk_full")]
    paused = next(p for p in c.get("/v1/proof?limit=50").json() if p["what"] == "rollout.paused")
    import base64

    signed = json.loads(base64.urlsafe_b64decode(paused["canonical_bytes"] + "=="))
    assert [f["reason"] for f in signed["payload"]["failures"]] == ["disk_full"]
