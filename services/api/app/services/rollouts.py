"""Staged rollouts: deploy an app change or a patch in rings, with failure thresholds and soak time.

A rollout splits its endpoints into rings (for example 10% → 50% → 100%). Each ring's jobs must
finish with a failure rate at or under the threshold, then the soak period must pass, before the
next ring starts. Too many failures pause the rollout automatically. Every ring start, pause,
promotion and completion is a signed proof record.
"""
from __future__ import annotations

import datetime as dt
import json
import math

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Device, Patch, Rollout, Script, ScriptRun
from app.services import app_catalog, kill_switch, patching
from app.services.execution import queue_command

FINISHED = {"completed", "cancelled", "expired"}


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _aware(value: dt.datetime | None) -> dt.datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def plan_rings(device_ids: list[int], percents: list[int], pilot_ids: list[int] | None = None) -> list[list[int]]:
    """Split endpoints into cumulative rings; pilot endpoints always go first."""
    pilot = [d for d in (pilot_ids or []) if d in device_ids]
    ordered = pilot + sorted(d for d in device_ids if d not in pilot)
    rings, taken = [], 0
    for i, pct in enumerate(percents):
        upto = len(ordered) if i == len(percents) - 1 else max(taken + 1, math.ceil(len(ordered) * pct / 100), len(pilot) if i == 0 else 0)
        upto = min(upto, len(ordered))
        ring = ordered[taken:upto]
        if ring:
            rings.append(ring)
        taken = upto
    return rings


def _queue(db: Session, r: Rollout, device: Device, actor: dict) -> ScriptRun | None:
    if r.kind == "app":
        entry = app_catalog.CATALOG[r.app_key]
        if not app_catalog.supported(entry, device.os):
            return None
        return queue_command(db, r.org_id, device.id, app_catalog.command(entry, device.os, r.action), actor, record=False)
    patches = db.query(Patch).filter(Patch.org_id == r.org_id, Patch.device_id == device.id, Patch.name == r.patch_name,
                                     Patch.status.in_(["pending", "failed"])).all()
    if not patches:
        return None
    try:
        return patching.deploy(db, device, patches, r.reboot, actor, f"staged rollout #{r.id}")
    except ValueError:
        return None


def start_ring(db: Session, r: Rollout, index: int, actor: dict) -> dict:
    kill_switch.require_disengaged(db)
    rings = json.loads(r.rings)
    runs = json.loads(r.runs or "{}")
    devices = {d.id: d for d in db.query(Device).filter(Device.org_id == r.org_id, Device.id.in_(rings[index])).all()}
    queued, skipped = [], []
    for device_id in rings[index]:
        device = devices.get(device_id)
        run = _queue(db, r, device, actor) if device and device.agent_exec_enabled else None
        if run is None:
            skipped.append(device_id)
            runs[str(device_id)] = None
        else:
            queued.append(device_id)
            runs[str(device_id)] = run.id
    r.runs, r.current_ring, r.status, r.ring_started_at = json.dumps(runs), index, "running", _now()
    emit(db, "rollout.ring.started", {"rollout_id": r.id, "ring": index + 1, "of": len(rings), "queued": queued, "skipped": skipped},
         actor, {"org_id": r.org_id}, {"reason": f"staged rollout '{r.name}'"})
    db.commit()
    return {"ring": index + 1, "queued": queued, "skipped": skipped}


def ring_status(db: Session, r: Rollout, index: int) -> dict:
    rings = json.loads(r.rings)
    runs = json.loads(r.runs or "{}")
    ids = [runs.get(str(d)) for d in rings[index]]
    rows = {x.id: x for x in db.query(ScriptRun).filter(ScriptRun.id.in_([i for i in ids if i])).all()}
    done = ok = failed = waiting = skipped = 0
    for run_id in ids:
        if run_id is None:
            skipped += 1
            continue
        run = rows.get(run_id)
        if run is None or run.status not in FINISHED:
            waiting += 1
        elif run.status == "completed" and run.exit_code == 0:
            ok += 1
            done += 1
        else:
            failed += 1
            done += 1
    attempted = ok + failed
    return {"ring": index + 1, "size": len(ids), "succeeded": ok, "failed": failed, "waiting": waiting, "skipped": skipped,
            "failure_rate": round(failed / attempted * 100, 1) if attempted else 0.0, "finished": waiting == 0}


def advance(db: Session, r: Rollout, actor: dict, force: bool = False) -> str:
    """Move a running rollout forward if its current ring is healthy. Returns what happened."""
    if r.status != "running":
        return r.status
    status = ring_status(db, r, r.current_ring)
    if not status["finished"]:
        return "waiting"
    if status["failure_rate"] > r.failure_threshold and not force:
        r.status, r.note = "paused", f"Ring {status['ring']}: {status['failed']} of {status['succeeded'] + status['failed']} failed ({status['failure_rate']}%), above the {r.failure_threshold}% limit."
        emit(db, "rollout.paused", {"rollout_id": r.id, **status}, actor, {"org_id": r.org_id}, {"reason": "failure threshold exceeded"})
        db.commit()
        return "paused"
    soak_ends = _aware(r.ring_started_at) + dt.timedelta(minutes=r.soak_minutes)
    if not force and _now() < soak_ends:
        return "soaking"
    rings = json.loads(r.rings)
    emit(db, "rollout.ring.passed", {"rollout_id": r.id, **status, "promoted_by": actor.get("actor_id"), "forced": force},
         actor, {"org_id": r.org_id}, {"reason": "ring healthy"})
    if r.current_ring + 1 >= len(rings):
        r.status, r.completed_at, r.note = "completed", _now(), "All rings finished within the failure limit."
        emit(db, "rollout.completed", {"rollout_id": r.id}, actor, {"org_id": r.org_id}, {"reason": "staged rollout finished"})
        db.commit()
        return "completed"
    start_ring(db, r, r.current_ring + 1, actor)
    return "promoted"


def sweep(db: Session) -> int:
    """Called by the scheduler: advance every running rollout whose ring is done and soaked."""
    moved = 0
    for r in db.query(Rollout).filter(Rollout.status == "running").all():
        if advance(db, r, {"actor_id": "scheduler", "actor_type": "system"}) in {"promoted", "completed", "paused"}:
            moved += 1
    return moved


def out(db: Session, r: Rollout) -> dict:
    rings = json.loads(r.rings)
    statuses = [ring_status(db, r, i) if i <= r.current_ring and r.status != "draft" else
                {"ring": i + 1, "size": len(ring), "succeeded": 0, "failed": 0, "waiting": 0, "skipped": 0, "failure_rate": 0.0, "finished": False}
                for i, ring in enumerate(rings)]
    target = app_catalog.CATALOG[r.app_key]["name"] if r.kind == "app" and r.app_key in app_catalog.CATALOG else r.patch_name
    soak_ends = _aware(r.ring_started_at) + dt.timedelta(minutes=r.soak_minutes) if r.ring_started_at else None
    return {"id": r.id, "name": r.name, "kind": r.kind, "action": r.action, "target": target, "app_key": r.app_key, "patch_name": r.patch_name,
            "status": r.status, "note": r.note, "current_ring": r.current_ring + 1, "ring_count": len(rings),
            "ring_percents": json.loads(r.ring_percents), "failure_threshold": r.failure_threshold, "soak_minutes": r.soak_minutes,
            "soak_ends_at": soak_ends, "rings": [{**s, "device_ids": ring} for s, ring in zip(statuses, rings)],
            "created_at": _aware(r.created_at), "completed_at": _aware(r.completed_at)}
