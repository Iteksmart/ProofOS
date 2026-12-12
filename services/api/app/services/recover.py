"""Recover a service onto its standby endpoint, with a person's approval.

For each endpoint of the service, the newest good backup is restored into a NEW folder on the standby (never over anything).
The data is then there for the runbook to bring the service up; ProofOS does not start or switch anything itself.
Everything is approval-gated and recorded in the proof ledger.
"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Approval, BackupAssignment, BackupRun, ContinuumService, Device

KIND = "recover"


def plan(db: Session, svc: ContinuumService) -> dict:
    """What would be restored, and why not if it cannot be."""
    problems, steps = [], []
    standby = db.get(Device, svc.standby_device_id) if svc.standby_device_id else None
    if standby is None or standby.org_id != svc.org_id:
        problems.append("The service has no standby endpoint. Choose one in the recovery plan.")
    elif not standby.agent_version or standby.status != "online":
        problems.append(f"The standby {standby.hostname} is not online with the ProofOS agent.")
    for did in json.loads(svc.device_ids or "[]"):
        dev = db.get(Device, did)
        a = (db.query(BackupAssignment).filter(BackupAssignment.device_id == did, BackupAssignment.org_id == svc.org_id,
                                               BackupAssignment.last_snapshot != "", BackupAssignment.last_status.in_(("success", "warning")))
             .order_by(BackupAssignment.last_success_at.desc()).first())
        if standby is not None and did == standby.id:
            problems.append(f"{dev.hostname if dev else did} is also the standby; it cannot be restored onto itself.")
        elif a is None:
            problems.append(f"{dev.hostname if dev else did} has no successful backup to restore.")
        else:
            steps.append({"source_device_id": did, "source": dev.hostname if dev else str(did), "assignment_id": a.id, "snapshot_id": a.last_snapshot,
                          "backed_up_at": a.last_success_at.isoformat() if a.last_success_at else ""})
    if not steps and not problems:
        problems.append("The service has no endpoints.")
    return {"service": svc.name, "standby": standby.hostname if standby else "", "standby_id": standby.id if standby else None,
            "steps": steps, "problems": problems, "ready": not problems}


def request(db: Session, svc: ContinuumService, who: str, actor: dict) -> tuple[Approval, dict]:
    p = plan(db, svc)
    if not p["ready"]:
        raise ValueError(" ".join(p["problems"]))
    ap = Approval(org_id=svc.org_id, requester_id=who, requester_kind="user", kind=KIND, target_type="continuum_service", target_id=svc.id,
                  description=f"Restore {svc.name} onto standby {p['standby']} ({len(p['steps'])} endpoint backup(s), into a new folder)",
                  payload=json.dumps({"service_id": svc.id, "standby_id": p["standby_id"], "steps": p["steps"]}))
    db.add(ap)
    db.commit()
    emit(db, "continuum.recovery.requested", {"service": svc.name, "standby": p["standby"], "approval_id": ap.id, "steps": len(p["steps"])},
         actor, {"org_id": svc.org_id}, {"reason": "recover to standby"})
    return ap, p


def approved(db: Session, approval: Approval) -> dict:
    body = json.loads(approval.payload or "{}")
    svc = db.get(ContinuumService, body.get("service_id"))
    standby = db.get(Device, body.get("standby_id"))
    if svc is None or standby is None or standby.org_id != approval.org_id:
        return {"skipped": "service or standby no longer exists"}
    queued = []
    for s in body.get("steps", []):
        a = db.get(BackupAssignment, s["assignment_id"])
        if a is None or a.org_id != approval.org_id:
            continue
        run = BackupRun(org_id=approval.org_id, assignment_id=a.id, device_id=standby.id, kind="restore", status="queued",
                        requested_by=f"recovery:{svc.id}", snapshot_id=s["snapshot_id"], include="[]")
        db.add(run)
        db.flush()
        queued.append(run.id)
    db.commit()
    emit(db, "continuum.recovery.approved", {"service": svc.name, "standby": standby.hostname, "run_ids": queued}, {"actor_id": approval.decided_by or "", "actor_type": "user"},
         {"org_id": approval.org_id, "device_id": standby.id}, {"reason": "approved recovery onto standby"})
    return {"queued_runs": queued}


def denied(db: Session, approval: Approval) -> None:
    body = json.loads(approval.payload or "{}")
    emit(db, "continuum.recovery.denied", {"service_id": body.get("service_id"), "approval_id": approval.id},
         {"actor_id": approval.decided_by or "", "actor_type": "user"}, {"org_id": approval.org_id}, {"reason": "recovery denied"})


def status(db: Session, svc: ContinuumService) -> list[dict]:
    rows = db.query(BackupRun).filter(BackupRun.org_id == svc.org_id, BackupRun.requested_by == f"recovery:{svc.id}").order_by(BackupRun.id.desc()).limit(20).all()
    out = []
    for r in rows:
        a = db.get(BackupAssignment, r.assignment_id)
        src = db.get(Device, a.device_id) if a else None
        out.append({"run_id": r.id, "source": src.hostname if src else "?", "status": r.status, "error": r.error,
                    "target": json.loads(r.stats or "{}").get("target", ""), "finished_at": r.finished_at})
    return out
