"""iTechSmart Continuum inside ProofOS: Infrastructure DNA, recovery plans, readiness, what-if and drills.

- Infrastructure DNA: a reproducible blueprint per endpoint (continuum.itechsmart.dev/v1alpha1), hashed, versioned
  only when it changes, with drift between versions recorded and alerted.
- Recovery plans: business services with a tier (cold, warm, hot), RTO and RPO targets, endpoints, an optional
  standby endpoint, dependencies and a runbook.
- Readiness: deterministic checks against those targets (no AI needed): blueprint captured, backup age within the
  RPO, restore test proven, standby present and online for warm/hot, runbook written, dependencies ready.
- What-if: which services stop when an endpoint or service fails, and the order to recover them in.
- Drills: restore a sample of each endpoint's latest backup for real, measure time and data age, seal the result.
Changing production (failover, traffic) is never done here automatically.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import (BackupAssignment, BackupPolicy, BackupRepository, BackupRun, ContinuumDrill, ContinuumService, Device,
                               DeviceInventory, DnaSnapshot, MonitorDefinition)
from app.services.monitoring import raise_alert

API_VERSION = "continuum.itechsmart.dev/v1alpha1"
TIERS = {"cold": "Rebuilt from backup when needed", "warm": "Standby ready with recent data", "hot": "Second copy already serving"}
RESTORE_PROOF_DAYS = 30


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def aware(t):
    return t.replace(tzinfo=dt.timezone.utc) if t is not None and t.tzinfo is None else t


def _jl(s: str | None, default):
    try:
        return json.loads(s) if s else default
    except ValueError:
        return default


# ------------------------------------------------------------------ Infrastructure DNA
def manifest_for(db: Session, dev: Device) -> dict:
    inv = db.query(DeviceInventory).filter(DeviceInventory.device_id == dev.id).first()
    p = _jl(inv.payload if inv else None, {})
    hw = p.get("hardware") or {}
    software = sorted({(s.get("name", ""), s.get("version", "")) for s in p.get("software") or [] if s.get("name")})
    monitors = db.query(MonitorDefinition).filter(MonitorDefinition.device_id == dev.id).all()
    backups = (db.query(BackupPolicy, BackupRepository.kind).join(BackupAssignment, BackupAssignment.policy_id == BackupPolicy.id)
               .join(BackupRepository, BackupRepository.id == BackupPolicy.repository_id).filter(BackupAssignment.device_id == dev.id).all())
    return {
        "apiVersion": API_VERSION, "kind": "InfrastructureDNA",
        "metadata": {"name": dev.hostname, "deviceId": dev.id, "type": dev.device_type},
        "spec": {
            "compute": {"cpuCores": hw.get("logical_cores"), "memoryGiB": round((hw.get("memory_bytes") or 0) / 2**30, 1) or None,
                        "architecture": hw.get("architecture"), "hardware": " ".join(x for x in (hw.get("manufacturer"), hw.get("model")) if x)},
            "operatingSystem": {"name": p.get("os") or dev.os, "release": p.get("os_release") or {}},
            "storage": sorted([{"mount": d.get("mountpoint"), "filesystem": d.get("filesystem"), "sizeGiB": round((d.get("total_bytes") or 0) / 2**30)}
                               for d in p.get("disks") or []], key=lambda d: d["mount"] or ""),
            "networking": sorted({(n.get("name"), n.get("address")) for n in p.get("networks") or [] if n.get("address")
                                  and not str(n.get("address")).startswith(("fe80", "127.", "::1"))}),
            "software": [{"name": n, "version": v} for n, v in software],
            "security": {k: v for k, v in (p.get("posture") or {}).items()},
            "monitoring": sorted([{"kind": m.kind, "target": m.url or (f"{m.host}:{m.port}" if m.port else m.host)} for m in monitors],
                                 key=lambda m: (m["kind"], m["target"])),
            "backup": sorted([{"policy": b.name, "paths": _jl(b.paths, []), "everyHours": b.interval_hours, "repository": kind} for b, kind in backups],
                             key=lambda b: b["policy"]),
        },
    }


def _hash(m: dict) -> str:
    return hashlib.sha256(json.dumps(m, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _drift(old: dict, new: dict) -> dict:
    o, n = old.get("spec", {}), new.get("spec", {})
    out = {}
    os_ = {(s["name"], s["version"]) for s in o.get("software", [])}, {(s["name"], s["version"]) for s in n.get("software", [])}
    old_names = {k: v for k, v in os_[0]}
    new_names = {k: v for k, v in os_[1]}
    added = sorted(k for k in new_names if k not in old_names)
    removed = sorted(k for k in old_names if k not in new_names)
    changed = sorted(f"{k} {old_names[k]} → {new_names[k]}" for k in new_names if k in old_names and old_names[k] != new_names[k])
    if added:
        out["software_added"] = added[:50]
    if removed:
        out["software_removed"] = removed[:50]
    if changed:
        out["software_changed"] = changed[:50]
    for key in ("operatingSystem", "compute", "storage", "networking", "security", "monitoring", "backup"):
        if o.get(key) != n.get(key):
            out.setdefault("sections_changed", []).append(key)
    return out


def capture(db: Session, dev: Device) -> DnaSnapshot | None:
    """Record a new blueprint version if anything changed; alert on drift that matters (OS, security, removed software)."""
    m = manifest_for(db, dev)
    digest = _hash(m)
    last = db.query(DnaSnapshot).filter(DnaSnapshot.device_id == dev.id).order_by(DnaSnapshot.id.desc()).first()
    if last is not None and last.sha256 == digest:
        return None
    drift = _drift(_jl(last.manifest, {}), m) if last else {}
    snap = DnaSnapshot(org_id=dev.org_id, device_id=dev.id, sha256=digest, manifest=json.dumps(m, default=str), drift=json.dumps(drift))
    db.add(snap)
    db.commit()
    if last is not None:
        important = set(drift.get("sections_changed", [])) & {"operatingSystem", "security", "backup"} or drift.get("software_removed")
        summary = ", ".join(filter(None, [f"{len(drift.get('software_added', []))} added" if drift.get("software_added") else "",
                                          f"{len(drift.get('software_removed', []))} removed" if drift.get("software_removed") else "",
                                          f"{len(drift.get('software_changed', []))} updated" if drift.get("software_changed") else "",
                                          ("changed: " + ", ".join(drift["sections_changed"])) if drift.get("sections_changed") else ""]))
        if important:
            raise_alert(db, dev.org_id, dev.id, "continuum.drift", "warning", f"{dev.hostname}: configuration drift ({summary}). Review it in Continuum.",
                        f"dna:{dev.id}:{snap.id}")
            db.commit()
        emit(db, "continuum.dna.changed", {"device_id": dev.id, "sha256": digest, "previous": last.sha256, "drift": drift}, {"actor_id": "continuum", "actor_type": "system"},
             {"org_id": dev.org_id, "device_id": dev.id}, {"reason": "infrastructure blueprint changed"})
    else:
        emit(db, "continuum.dna.captured", {"device_id": dev.id, "sha256": digest}, {"actor_id": "continuum", "actor_type": "system"},
             {"org_id": dev.org_id, "device_id": dev.id}, {"reason": "first infrastructure blueprint"})
    return snap


# ------------------------------------------------------------------ readiness
def _device_backup(db: Session, device_id: int) -> dict:
    a = (db.query(BackupAssignment).filter(BackupAssignment.device_id == device_id).order_by(BackupAssignment.last_success_at.desc().nullslast()).first())
    if a is None:
        return {"covered": False}
    test = (db.query(BackupRun).filter(BackupRun.device_id == device_id, BackupRun.kind == "restore_test", BackupRun.status == "success")
            .order_by(BackupRun.id.desc()).first())
    return {"covered": True, "last_success": aware(a.last_success_at), "restore_test_ok": aware(test.finished_at) if test else None}


def readiness(db: Session, svc: ContinuumService, _seen: set | None = None) -> dict:
    now = _now()
    findings, checks = [], 0
    ok = 0
    devices = [db.get(Device, i) for i in _jl(svc.device_ids, [])]
    devices = [d for d in devices if d is not None]
    if not devices:
        findings.append("No endpoints are assigned to this service.")
    for d in devices:
        checks += 3
        if db.query(DnaSnapshot.id).filter(DnaSnapshot.device_id == d.id).first():
            ok += 1
        else:
            findings.append(f"{d.hostname}: no blueprint captured yet (the agent's inventory creates it).")
        b = _device_backup(db, d.id)
        age = (now - b["last_success"]).total_seconds() if b.get("last_success") else None
        if age is not None and age <= svc.rpo_s:
            ok += 1
        elif not b["covered"]:
            findings.append(f"{d.hostname}: not backed up, so its data cannot be recovered.")
        else:
            findings.append(f"{d.hostname}: last good backup is {'never' if age is None else _ago(age)} old; the target is {_dur(svc.rpo_s)} of data loss at most.")
        if b.get("restore_test_ok") and (now - b["restore_test_ok"]).days <= RESTORE_PROOF_DAYS:
            ok += 1
        else:
            findings.append(f"{d.hostname}: no passing restore test in the last {RESTORE_PROOF_DAYS} days.")
    if svc.tier in ("warm", "hot"):
        checks += 1
        sb = db.get(Device, svc.standby_device_id) if svc.standby_device_id else None
        if sb is not None and sb.status == "online":
            ok += 1
        else:
            findings.append("No standby endpoint online, which a warm or hot service needs." if sb is None else f"Standby {sb.hostname} is {sb.status}.")
    checks += 1
    if len(svc.runbook.strip()) >= 40:
        ok += 1
    else:
        findings.append("Write a runbook: the steps to recover this service, in order.")
    seen = (_seen or set()) | {svc.id}
    for dep_id in _jl(svc.depends_on, []):
        dep = db.get(ContinuumService, dep_id)
        if dep is None or dep.id in seen:
            continue
        checks += 1
        r = readiness(db, dep, seen)
        if r["score"] >= 80:
            ok += 1
        else:
            findings.append(f"Depends on {dep.name}, which is not ready ({r['score']}%).")
    score = round(100 * ok / checks) if checks else 0
    return {"score": score, "status": "ready" if score >= 90 else "at risk" if score >= 60 else "not ready", "findings": findings}


def _dur(s: int) -> str:
    return f"{s // 86400} days" if s >= 172800 else f"{s // 3600} h" if s >= 7200 else f"{s // 60} min" if s >= 120 else f"{s} s"


def _ago(s: float) -> str:
    return _dur(int(s))


# ------------------------------------------------------------------ what-if
def services(db: Session, org_id: int) -> list[ContinuumService]:
    return db.query(ContinuumService).filter(ContinuumService.org_id == org_id).order_by(ContinuumService.id).all()


def recovery_order(svcs: list[ContinuumService]) -> list[int]:
    """Dependencies first (topological order); cycles are broken by keeping the original order."""
    ids = {s.id for s in svcs}
    deps = {s.id: [d for d in _jl(s.depends_on, []) if d in ids] for s in svcs}
    out, temp, done = [], set(), set()

    def visit(i):
        if i in done or i in temp:
            return
        temp.add(i)
        for d in deps[i]:
            visit(d)
        temp.discard(i)
        done.add(i)
        out.append(i)

    for s in svcs:
        visit(s.id)
    return out


def what_if(db: Session, org_id: int, device_id: int | None = None, service_id: int | None = None) -> dict:
    svcs = services(db, org_id)
    by_id = {s.id: s for s in svcs}
    hit = {s.id for s in svcs if (device_id and device_id in _jl(s.device_ids, [])) or s.id == service_id}
    changed = True
    while changed:  # everything that depends on something that stopped also stops
        changed = False
        for s in svcs:
            if s.id not in hit and set(_jl(s.depends_on, [])) & hit:
                hit.add(s.id)
                changed = True
    order = [i for i in recovery_order(svcs) if i in hit]
    impacted = []
    for i in order:
        s = by_id[i]
        r = readiness(db, s)
        sb = db.get(Device, s.standby_device_id) if s.standby_device_id else None
        standby_ok = bool(sb and sb.status == "online" and sb.id != device_id)
        path = ("Fail over to the standby " + sb.hostname) if standby_ok else ("Restore from backup onto a replacement endpoint" if s.tier == "cold" or not sb else "Standby unavailable: restore from backup")
        impacted.append({"id": s.id, "name": s.name, "tier": s.tier, "rto": _dur(s.rto_s), "rpo": _dur(s.rpo_s), "readiness": r["score"],
                         "meets_targets": r["score"] >= 90, "recovery": path, "findings": r["findings"][:4]})
    return {"impacted": impacted, "order": [by_id[i].name for i in order],
            "summary": "Nothing depends on it." if not impacted else f"{len(impacted)} service(s) stop; recover them in this order: " + ", ".join(by_id[i].name for i in order)}


# ------------------------------------------------------------------ drills
def start_drill(db: Session, svc: ContinuumService, who: str) -> ContinuumDrill:
    """Queue a restore test for every endpoint in the service: real data is restored to a test folder and checked."""
    started = {}
    for did in _jl(svc.device_ids, []):
        a = db.query(BackupAssignment).filter(BackupAssignment.device_id == did, BackupAssignment.last_success_at.isnot(None)).first()
        if a is not None:
            a.next_restore_test_at = None  # the backup scheduler hands out the restore test next
            started[str(did)] = {"assignment_id": a.id, "data_from": aware(a.last_success_at).isoformat()}
        else:
            started[str(did)] = {"error": "no successful backup to restore"}
    drill = ContinuumDrill(org_id=svc.org_id, service_id=svc.id, requested_by=who, detail=json.dumps({"endpoints": started}))
    db.add(drill)
    db.commit()
    emit(db, "continuum.drill.started", {"drill_id": drill.id, "service": svc.name, "endpoints": list(started)}, {"actor_id": who, "actor_type": "user"},
         {"org_id": svc.org_id}, {"reason": "recovery drill"})
    return drill


def _drill_ticket(db: Session, drill: ContinuumDrill, svc: ContinuumService, problems: list[str], receipt_id: str) -> None:
    """A failed drill is a recovery gap: open one ticket, with the signed result attached, so it is not missed."""
    from app.models.models import Ticket
    if db.query(Ticket.id).filter(Ticket.org_id == drill.org_id, Ticket.title == f"Recovery drill failed: {svc.name}",
                                  Ticket.status != "closed").first():
        return  # already tracked; do not open a second ticket for the same service
    db.add(Ticket(org_id=drill.org_id, title=f"Recovery drill failed: {svc.name}",
                  body=("The recovery drill for this service did not meet its targets:\n- " + "\n- ".join(problems[:10]) +
                        f"\n\nSigned result: proof record {receipt_id} (anyone can check it at /v1/proof/public/{receipt_id}).\n"
                        f"Drill #{drill.id}."),
                  status="open", priority="high", severity="P2", category="general", assignee=""))
    db.commit()


_last_watch = [0.0]


def watch_readiness(db: Session, force: bool = False) -> int:
    """Open a ticket when a service that was ready stops being ready. Checked every 15 minutes."""
    import time

    from app.models.models import Ticket

    if not force and time.monotonic() - _last_watch[0] < 900:
        return 0
    _last_watch[0] = time.monotonic()
    opened = 0
    for svc in db.query(ContinuumService).order_by(ContinuumService.id).all():
        r = readiness(db, svc)
        dropped = svc.last_status == "ready" and r["status"] != "ready"
        svc.last_status = r["status"]
        title = f"Recovery readiness dropped: {svc.name}"[:500]
        if dropped and not db.query(Ticket.id).filter(Ticket.org_id == svc.org_id, Ticket.title == title,
                                                      Ticket.status.notin_(("closed", "resolved", "cancelled"))).first():
            db.add(Ticket(org_id=svc.org_id, title=title, status="open", priority="high", severity="P2", category="general", assignee="",
                          body=f"This service was ready and is now {r['status']} ({r['score']}%).\n- " + "\n- ".join(r["findings"][:10])))
            opened += 1
    db.commit()
    return opened


def follow_drills(db: Session) -> int:
    finished = 0
    for drill in db.query(ContinuumDrill).filter(ContinuumDrill.status == "running").all():
        svc = db.get(ContinuumService, drill.service_id)
        d = _jl(drill.detail, {})
        eps = d.get("endpoints", {})
        pending = False
        for did, info in eps.items():
            if "result" in info or "error" in info:
                continue
            run = (db.query(BackupRun).filter(BackupRun.device_id == int(did), BackupRun.kind == "restore_test",
                                              BackupRun.created_at >= drill.created_at).order_by(BackupRun.id.desc()).first())
            if run is None or run.status in ("queued", "running"):
                pending = True
                continue
            took = (aware(run.finished_at) - aware(run.started_at or run.created_at)).total_seconds() if run.finished_at else None
            data_age = (aware(drill.created_at) - dt.datetime.fromisoformat(info["data_from"])).total_seconds()
            info["result"] = {"status": run.status, "restore_seconds": round(took) if took is not None else None, "data_age_seconds": round(data_age),
                              "error": run.error[:200] if run.error else ""}
        if pending and _now() - aware(drill.created_at) < dt.timedelta(hours=6):
            drill.detail = json.dumps(d)
            continue
        results = [v.get("result") for v in eps.values()]
        problems = [f"endpoint {k}: {v.get('error') or (v.get('result') or {}).get('error') or 'did not finish'}" for k, v in eps.items()
                    if v.get("error") or not v.get("result") or v["result"]["status"] != "success"]
        worst_rto = max([r["restore_seconds"] or 0 for r in results if r] or [0])
        worst_rpo = max([r["data_age_seconds"] for r in results if r] or [0])
        if not problems and worst_rto > svc.rto_s:
            problems.append(f"restore took {_dur(worst_rto)}, over the {_dur(svc.rto_s)} target")
        if not problems and worst_rpo > svc.rpo_s:
            problems.append(f"newest backup was {_dur(worst_rpo)} old, over the {_dur(svc.rpo_s)} target")
        d.update(measured_rto_seconds=worst_rto, measured_rpo_seconds=worst_rpo, problems=problems)
        drill.detail, drill.status, drill.finished_at = json.dumps(d), ("failed" if problems else "passed"), _now()
        db.commit()
        rec = emit(db, f"continuum.drill.{drill.status}", {"drill_id": drill.id, "service": svc.name, "measured_rto_seconds": worst_rto,
                                                           "measured_rpo_seconds": worst_rpo, "problems": problems},
                   {"actor_id": "continuum", "actor_type": "system"}, {"org_id": drill.org_id}, {"reason": "recovery drill result"})
        if problems:
            _drill_ticket(db, drill, svc, problems, rec.id)
        finished += 1
    return finished
