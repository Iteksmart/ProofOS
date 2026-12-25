"""Staged rollouts: deploy an app change or a patch in rings, with failure thresholds and soak time.

A rollout splits its endpoints into rings (for example 10% → 50% → 100%). Each ring's jobs must
finish with a failure rate at or under the threshold, then the soak period must pass, before the
next ring starts. Too many failures pause the rollout automatically. Every ring start, pause,
promotion and completion is a signed proof record.

Rollback: the version on each endpoint is recorded before an app update, and patch records keep
the version that was installed. "Roll back" stops the rollout and runs the reverse change, as its own
single-ring rollout, on every endpoint where the change succeeded.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import shlex

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Device, DeviceInventory, Patch, Rollout, Script, ScriptRun
from app.services import app_catalog, kill_switch, patch_insights, patching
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


ROLLBACK_STATUSES = {"running", "paused", "completed", "cancelled"}
_SAFE_VERSION = re.compile(r"^[A-Za-z0-9.+:~_-]{1,100}$")
_KB = re.compile(r"KB(\d{6,8})", re.IGNORECASE)


def installed_version(db: Session, device_id: int, entry: dict) -> str:
    """The app's version on this endpoint from its latest inventory, or "" if not installed or unknown."""
    snap = db.query(DeviceInventory).filter(DeviceInventory.device_id == device_id).first()
    if not snap:
        return ""
    try:
        software = json.loads(snap.payload or "{}").get("software", [])
    except ValueError:
        return ""
    pattern = re.compile(entry["match"], re.IGNORECASE)
    hit = next((p for p in software if pattern.search(p.get("name", ""))), None)
    return str(hit.get("version", "")) if hit else ""


def rollback_command(db: Session, r: Rollout, device: Device) -> tuple[str | None, str]:
    """The command that reverses rollout r's change on this endpoint, or (None, why not)."""
    family = app_catalog.os_family(device.os)
    before = json.loads(r.before or "{}").get(str(device.id), "")
    if r.kind == "app":
        entry = app_catalog.CATALOG.get(r.app_key)
        if not entry or not app_catalog.supported(entry, device.os):
            return None, "app not supported on this OS"
        if r.action == "install":
            return app_catalog.command(entry, device.os, "remove"), "removed the app that was installed"
        if r.action == "remove":
            return app_catalog.command(entry, device.os, "install"), "reinstalled the app that was removed"
        if not before or not _SAFE_VERSION.match(before):
            return None, "the version before the update is unknown"
        if family == "windows":
            return (f"winget install --id {entry['winget']} --exact --version {shlex.quote(before)} --force --silent "
                    "--accept-source-agreements --accept-package-agreements --disable-interactivity"), f"reinstalled {before}"
        if family == "linux":
            pkg = entry["apt"]
            return (f"sudo apt-get install -y --allow-downgrades {pkg}={shlex.quote(before)} 2>/dev/null || "
                    f"sudo dnf downgrade -y {pkg}-{shlex.quote(before)}"), f"downgraded to {before}"
        return None, "Homebrew cannot install an older version"
    patch = db.query(Patch).filter(Patch.org_id == r.org_id, Patch.device_id == device.id, Patch.name == r.patch_name).first()
    if patch is None:
        return None, "no patch record"
    kb = _KB.search(patch.name)
    if family == "windows" and kb:
        return f"wusa.exe /uninstall /kb:{kb.group(1)} /quiet /norestart", f"uninstalled KB{kb.group(1)}"
    if family == "linux" and patch.current_version and _SAFE_VERSION.match(patch.current_version) and re.match(r"^[a-z0-9][a-z0-9+.-]*$", patch.name):
        v = shlex.quote(patch.current_version)
        command = f"sudo apt-get install -y --allow-downgrades {patch.name}={v} 2>/dev/null || sudo dnf downgrade -y {patch.name}-{v}"
        return command, f"downgraded to {patch.current_version}"
    return None, "this update cannot be uninstalled automatically on this OS"


def _queue(db: Session, r: Rollout, device: Device, actor: dict) -> ScriptRun | None:
    if r.action == "rollback":
        command, _why = rollback_command(db, db.get(Rollout, r.rollback_of), device)
        return queue_command(db, r.org_id, device.id, command, actor, record=False) if command else None
    if r.kind == "app":
        entry = app_catalog.CATALOG[r.app_key]
        if not app_catalog.supported(entry, device.os):
            return None
        before = json.loads(r.before or "{}")
        before[str(device.id)] = installed_version(db, device.id, entry)  # what to go back to
        r.before = json.dumps(before)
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
    kill_switch.require_disengaged(db, r.org_id)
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
        why = [{"device_id": f["device_id"], "run_id": f["run_id"], "reason": f["code"]} for f in patch_insights.ring_failures(db, r, r.current_ring)[:100]]
        emit(db, "rollout.paused", {"rollout_id": r.id, **status, "failures": why}, actor, {"org_id": r.org_id}, {"reason": "failure threshold exceeded"})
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


def succeeded_devices(db: Session, r: Rollout) -> list[int]:
    runs = {int(k): v for k, v in json.loads(r.runs or "{}").items() if v}
    ok = {x.id for x in db.query(ScriptRun).filter(ScriptRun.id.in_(list(runs.values())), ScriptRun.status == "completed",
                                                   ScriptRun.exit_code == 0).all()}
    return sorted(d for d, run_id in runs.items() if run_id in ok)


def rollback(db: Session, r: Rollout, actor: dict) -> Rollout:
    """Stop rollout r and reverse its change on every endpoint where it succeeded, in one ring."""
    if r.action == "rollback" or r.status not in ROLLBACK_STATUSES:
        raise ValueError(f"a {r.status} rollout cannot be rolled back")
    if db.query(Rollout).filter(Rollout.rollback_of == r.id).first():
        raise ValueError("this rollout has already been rolled back")
    targets = succeeded_devices(db, r)
    if not targets:
        raise ValueError("no endpoint finished this change, so there is nothing to roll back")
    devices = {d.id: d for d in db.query(Device).filter(Device.org_id == r.org_id, Device.id.in_(targets)).all()}
    plan = {d: rollback_command(db, r, devices[d]) for d in targets if d in devices}
    previous = r.status
    r.status, r.note = "cancelled", f"Rolled back by {actor.get('actor_id', 'someone')}."
    back = Rollout(org_id=r.org_id, name=f"Roll back: {r.name}"[:200], kind=r.kind, app_key=r.app_key, action="rollback",
                   patch_name=r.patch_name, reboot=r.reboot, rings=json.dumps([targets]), ring_percents=json.dumps([100]),
                   failure_threshold=100.0, soak_minutes=0, status="draft", rollback_of=r.id, before=r.before,
                   created_by=actor.get("user_id"))
    db.add(back)
    db.flush()
    emit(db, "rollout.rollback.started", {"rollout_id": r.id, "rollback_rollout_id": back.id, "was": previous,
         "endpoints": [{"device_id": d, "action": why, "possible": cmd is not None} for d, (cmd, why) in plan.items()]},
         actor, {"org_id": r.org_id}, {"reason": f"roll back '{r.name}'"})
    start_ring(db, back, 0, actor)
    return back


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
            "created_at": _aware(r.created_at), "completed_at": _aware(r.completed_at), "rollback_of": r.rollback_of,
            "rolled_back_by": next((x.id for x in db.query(Rollout.id).filter(Rollout.rollback_of == r.id).limit(1)), None),
            "failures": patch_insights.ring_failures(db, r, r.current_ring)[:50] if r.status == "paused" else [],
            "can_roll_back": r.action != "rollback" and r.status in ROLLBACK_STATUSES}
