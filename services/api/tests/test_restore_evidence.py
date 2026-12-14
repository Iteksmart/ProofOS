"""The insurer's report says which computers had a restore actually tested."""
from __future__ import annotations


def test_restore_tests_appear_with_their_signed_record(auth_client):
    client, org_id, _ = auth_client
    device = client.post("/v1/devices", json={"org_id": org_id, "hostname": "Files-01", "os": "Windows 11"}).json()

    from app.core.db import SessionLocal
    from app.models.models import BackupAssignment, BackupPolicy, BackupRepository, BackupRun
    from app.services import backups, evidence

    with SessionLocal() as db:
        repo = BackupRepository(org_id=org_id, name="nas", kind="local", location="{}", secret_enc="x")
        db.add(repo)
        db.flush()
        policy = BackupPolicy(org_id=org_id, repository_id=repo.id, name="daily")
        db.add(policy)
        db.flush()
        a = BackupAssignment(org_id=org_id, policy_id=policy.id, device_id=device["id"])
        db.add(a)
        db.flush()
        assert evidence.restore_tests(db, org_id)[0]["result"] == "Never tested"
        run = BackupRun(org_id=org_id, assignment_id=a.id, device_id=device["id"], kind="restore_test", status="running", requested_by="schedule")
        db.add(run)
        db.commit()
        backups.apply_result(db, run, {"status": "success", "stats": {"files_sampled": 20, "files_verified": 20}})
        row = evidence.restore_tests(db, org_id)[0]
        assert (row["device"], row["result"], row["files"]) == ("Files-01", "Passed", "20 of 20")
        assert row["record"]
        assert evidence.restore_tests(db, org_id + 1) == []
