"""Backups for tenants' endpoints, run by the agent with restic.

The server decides what is due and hands each agent one signed task at a time with the repository credentials
(sent only to that agent, over TLS, never stored with the task). Alerts open and clear by themselves:
  backup.failed        the last backup on an endpoint failed (critical)
  backup.missed        no successful backup for twice the interval plus an hour (warning)
  backup.restore_test  the last restore test could not read the data back (critical)
"""
from __future__ import annotations

import datetime as dt
import json
import secrets

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import BackupAssignment, BackupPolicy, BackupRepository, BackupRun, Device
from app.services import vault
from app.services.monitoring import raise_alert, resolve_alert

KINDS = {
    "s3": {"settings": ("endpoint", "bucket", "prefix", "region"), "secrets": ("access_key_id", "secret_access_key")},
    "b2": {"settings": ("bucket", "prefix"), "secrets": ("account_id", "account_key")},
    "azure": {"settings": ("container", "prefix"), "secrets": ("account_name", "account_key")},
    "local": {"settings": ("path",), "secrets": ()},
}
STUCK_AFTER = dt.timedelta(hours=26)


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def aware(v):
    return v if v is None or v.tzinfo else v.replace(tzinfo=dt.timezone.utc)


def run_duration_seconds(run: BackupRun) -> float | None:
    if run.started_at is None or run.finished_at is None:
        return None
    return round(max(0, (aware(run.finished_at) - aware(run.started_at)).total_seconds()), 3)


def new_password() -> str:
    return secrets.token_urlsafe(32)


def make_repository(org_id: int, name: str, kind: str, settings: dict, keys: dict, password: str | None) -> tuple[BackupRepository, str]:
    if kind not in KINDS:
        raise ValueError("repository kind must be s3, b2, azure or local")
    spec = KINDS[kind]
    clean = {k: str(settings.get(k) or "").strip() for k in spec["settings"]}
    if kind == "s3":
        if not clean["endpoint"].startswith("https://") and not clean["endpoint"].startswith("http://"):
            raise ValueError("the S3 endpoint must be a URL such as https://s3.us-east-1.amazonaws.com")
        if not clean["bucket"]:
            raise ValueError("a bucket is required")
    elif kind in ("b2",) and not clean["bucket"]:
        raise ValueError("a bucket is required")
    elif kind == "azure" and not clean["container"]:
        raise ValueError("a container is required")
    elif kind == "local" and not clean["path"]:
        raise ValueError("a folder path on the endpoint (or a network share) is required")
    secret_vals = {k: str(keys.get(k) or "") for k in spec["secrets"]}
    missing = [k for k, v in secret_vals.items() if not v]
    if missing:
        raise ValueError(f"missing: {', '.join(missing)}")
    pw = password or new_password()
    if len(pw) < 12:
        raise ValueError("the repository password must be at least 12 characters")
    repo = BackupRepository(org_id=org_id, name=name.strip()[:120], kind=kind, location=json.dumps(clean),
                            secret_enc=vault.encrypt(json.dumps({**secret_vals, "password": pw})))
    return repo, pw


def environment(repo: BackupRepository) -> dict:
    """restic's environment for this repository (sent to the agent; never persisted with a task)."""
    s, k = json.loads(repo.location), json.loads(vault.decrypt(repo.secret_enc))
    env = {"RESTIC_PASSWORD": k["password"]}
    prefix = s.get("prefix", "").strip("/")
    if repo.kind == "s3":
        env["RESTIC_REPOSITORY"] = f"s3:{s['endpoint'].rstrip('/')}/{s['bucket']}" + (f"/{prefix}" if prefix else "")
        env.update(AWS_ACCESS_KEY_ID=k["access_key_id"], AWS_SECRET_ACCESS_KEY=k["secret_access_key"])
        if s.get("region"):
            env["AWS_DEFAULT_REGION"] = s["region"]
    elif repo.kind == "b2":
        env["RESTIC_REPOSITORY"] = f"b2:{s['bucket']}:{prefix}"
        env.update(B2_ACCOUNT_ID=k["account_id"], B2_ACCOUNT_KEY=k["account_key"])
    elif repo.kind == "azure":
        env["RESTIC_REPOSITORY"] = f"azure:{s['container']}:/{prefix}"
        env.update(AZURE_ACCOUNT_NAME=k["account_name"], AZURE_ACCOUNT_KEY=k["account_key"])
    else:
        env["RESTIC_REPOSITORY"] = s["path"]
    return env


def repository_password(repo: BackupRepository) -> str:
    return json.loads(vault.decrypt(repo.secret_enc))["password"]


def _task(db: Session, run: BackupRun, a: BackupAssignment, p: BackupPolicy) -> dict:
    repo = db.get(BackupRepository, p.repository_id)
    task = {"run_id": run.id, "kind": run.kind, "policy_id": p.id, "paths": json.loads(p.paths), "excludes": json.loads(p.excludes),
            "keep_daily": p.keep_daily, "keep_weekly": p.keep_weekly, "keep_monthly": p.keep_monthly,
            "snapshot_id": run.snapshot_id, "include": json.loads(run.include or "[]"), "env": environment(repo)}
    if run.kind == "backup":
        from app.models.models import M365Connection
        from app.services import m365
        block = m365.task_block(db.query(M365Connection).filter(M365Connection.policy_id == p.id, M365Connection.org_id == p.org_id).first())
        if block:
            task["m365"] = block
    return task


def next_task(db: Session, device: Device) -> list[dict]:
    """At most one task per call: a queued restore first, then a due backup, then a due restore test."""
    t = now()
    rows = db.query(BackupAssignment, BackupPolicy).join(BackupPolicy, BackupPolicy.id == BackupAssignment.policy_id).filter(
        BackupAssignment.device_id == device.id, BackupAssignment.org_id == device.org_id).all()
    if db.query(BackupRun.id).filter(BackupRun.device_id == device.id, BackupRun.status == "running").first():
        return []  # one at a time per endpoint
    by_id = {a.id: (a, p) for a, p in rows}
    queued = db.query(BackupRun).filter(BackupRun.device_id == device.id, BackupRun.status == "queued").order_by(BackupRun.id).first()
    if queued is not None and queued.assignment_id not in by_id and queued.kind == "restore":
        # a recovery restore onto this endpoint (the standby) of another endpoint's backup: same repository and policy
        src = db.get(BackupAssignment, queued.assignment_id)
        pol = db.get(BackupPolicy, src.policy_id) if src is not None and src.org_id == device.org_id else None
        if pol is not None:
            by_id[queued.assignment_id] = (src, pol)
    if not rows and queued is None:
        return []
    if queued and queued.assignment_id in by_id:
        queued.status, queued.started_at = "running", t
        db.commit()
        return [_task(db, queued, *by_id[queued.assignment_id])]
    for a, p in rows:
        if p.enabled and (a.next_due_at is None or aware(a.next_due_at) <= t):
            run = BackupRun(org_id=a.org_id, assignment_id=a.id, device_id=device.id, kind="backup", status="running",
                            requested_by="schedule", started_at=t, created_at=t)
            a.next_due_at = t + dt.timedelta(hours=max(1, p.interval_hours))
            db.add(run)
            db.commit()
            return [_task(db, run, a, p)]
    for a, p in rows:
        if p.enabled and p.restore_test_days > 0 and a.last_success_at and (a.next_restore_test_at is None or aware(a.next_restore_test_at) <= t):
            run = BackupRun(org_id=a.org_id, assignment_id=a.id, device_id=device.id, kind="restore_test", status="running",
                            requested_by="schedule", started_at=t, created_at=t)
            a.next_restore_test_at = t + dt.timedelta(days=p.restore_test_days)
            db.add(run)
            db.commit()
            return [_task(db, run, a, p)]
    return []


def apply_result(db: Session, run: BackupRun, r: dict) -> dict:
    a = db.get(BackupAssignment, run.assignment_id)
    dev = db.get(Device, run.device_id)
    t = now()
    status = r.get("status") if r.get("status") in ("success", "warning", "failed") else "failed"
    run.status, run.finished_at = ("success" if status in ("success", "warning") else "failed"), t
    run.snapshot_id = str(r.get("snapshot_id") or run.snapshot_id or "")[:80]
    run.stats, run.error = json.dumps(r.get("stats") or {})[:20000], str(r.get("error") or "")[:1000]
    name = dev.hostname if dev else f"#{run.device_id}"
    if run.kind == "backup":
        key = f"backup:{a.id}"
        a.last_status = status
        if run.status == "success":
            a.last_success_at, a.last_snapshot = t, run.snapshot_id
            resolve_alert(db, run.org_id, run.device_id, "backup.failed", key)
            resolve_alert(db, run.org_id, run.device_id, "backup.missed", f"backup-missed:{a.id}")
        else:
            raise_alert(db, run.org_id, run.device_id, "backup.failed", "critical", f"Backup of {name} failed: {run.error or 'unknown error'}", key)
    elif run.kind == "restore_test":
        a.last_restore_test_at, a.last_restore_test_status = t, run.status
        key = f"restoretest:{a.id}"
        if run.status == "success":
            resolve_alert(db, run.org_id, run.device_id, "backup.restore_test", key)
        else:
            raise_alert(db, run.org_id, run.device_id, "backup.restore_test", "critical",
                        f"Restore test for {name} failed: the backup could not be read back ({run.error or 'see the run'})", key)
    db.commit()
    stats = r.get("stats") or {}
    emit(db, f"backup.{run.kind}.{run.status}", {"run_id": run.id, "snapshot_id": run.snapshot_id, "files": stats.get("files_total") or stats.get("files_verified") or stats.get("files_restored"),
         "bytes_added": stats.get("bytes_added"), "duration_seconds": run_duration_seconds(run),
         "error": run.error[:300]}, {"actor_id": run.device_id, "actor_type": "agent"},
         {"org_id": run.org_id, "device_id": run.device_id}, {"reason": run.requested_by or "schedule"})
    return {"run_id": run.id, "status": run.status}


_last_sweep = [0.0]


def sweep(db: Session, force: bool = False) -> int:
    """Missed backups and runs that never reported back. Called by the scheduler; does real work every 5 minutes."""
    import time as _time

    if not force and _time.monotonic() - _last_sweep[0] < 300:
        return 0
    _last_sweep[0] = _time.monotonic()
    t, changed = now(), 0
    for run in db.query(BackupRun).filter(BackupRun.status == "running").all():
        if run.started_at and t - aware(run.started_at) > STUCK_AFTER:
            apply_result(db, run, {"status": "failed", "error": "the endpoint never reported back (offline, or the agent restarted)"})
            changed += 1
    for a, p in db.query(BackupAssignment, BackupPolicy).join(BackupPolicy, BackupPolicy.id == BackupAssignment.policy_id).filter(BackupPolicy.enabled.is_(True)).all():
        limit = dt.timedelta(hours=2 * max(1, p.interval_hours) + 1)
        since = aware(a.last_success_at) or aware(p.created_at)
        key = f"backup-missed:{a.id}"
        if since and t - since > limit:
            dev = db.get(Device, a.device_id)
            hours = int((t - since).total_seconds() // 3600)
            _, outcome = raise_alert(db, a.org_id, a.device_id, "backup.missed", "warning",
                                     f"No successful backup of {dev.hostname if dev else a.device_id} for {hours} hours (policy {p.name})", key, recurring=True)
            changed += outcome == "new"
    db.commit()
    return changed


def overview(db: Session, org_id: int) -> dict:
    devices = {d.id: d for d in db.query(Device).filter(Device.org_id == org_id).all()}
    repos = db.query(BackupRepository).filter(BackupRepository.org_id == org_id).all()
    policies = db.query(BackupPolicy).filter(BackupPolicy.org_id == org_id).all()
    assigns = db.query(BackupAssignment).filter(BackupAssignment.org_id == org_id).all()
    runs = db.query(BackupRun).filter(BackupRun.org_id == org_id).order_by(BackupRun.id.desc()).limit(100).all()
    t = now()

    def a_out(a: BackupAssignment) -> dict:
        p = next(x for x in policies if x.id == a.policy_id)
        overdue = a.last_success_at is None or t - aware(a.last_success_at) > dt.timedelta(hours=2 * p.interval_hours + 1)
        return {"id": a.id, "device_id": a.device_id, "hostname": devices[a.device_id].hostname if a.device_id in devices else "?",
                "last_status": a.last_status, "last_success_at": aware(a.last_success_at), "last_snapshot": a.last_snapshot,
                "next_due_at": aware(a.next_due_at), "last_restore_test_at": aware(a.last_restore_test_at),
                "last_restore_test_status": a.last_restore_test_status, "protected": not overdue and a.last_status in ("success", "warning")}

    return {
        "repositories": [{"id": r.id, "name": r.name, "kind": r.kind, "location": {k: v for k, v in json.loads(r.location).items() if v},
                          "created_at": aware(r.created_at)} for r in repos],
        "policies": [{"id": p.id, "name": p.name, "repository_id": p.repository_id, "paths": json.loads(p.paths), "excludes": json.loads(p.excludes),
                      "interval_hours": p.interval_hours, "keep_daily": p.keep_daily, "keep_weekly": p.keep_weekly, "keep_monthly": p.keep_monthly,
                      "restore_test_days": p.restore_test_days, "enabled": p.enabled,
                      "endpoints": [a_out(a) for a in assigns if a.policy_id == p.id]} for p in policies],
        "runs": [{"id": r.id, "device_id": r.device_id, "hostname": devices[r.device_id].hostname if r.device_id in devices else "?", "kind": r.kind,
                  "status": r.status, "requested_by": r.requested_by, "snapshot_id": r.snapshot_id, "stats": json.loads(r.stats or "{}"),
                  "error": r.error, "created_at": aware(r.created_at), "finished_at": aware(r.finished_at),
                  "duration_seconds": run_duration_seconds(r)} for r in runs],
        "totals": {"endpoints": len(assigns), "protected": sum(1 for a in assigns if a_out(a)["protected"]),
                   "failing": sum(1 for a in assigns if a.last_status == "failed"),
                   "restore_tests_passed": sum(1 for a in assigns if a.last_restore_test_status == "success")},
    }
