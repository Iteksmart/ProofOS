"""Known vulnerabilities in installed software, from OSV."""
from __future__ import annotations

import base64
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Device, Patch, ProofRecord, VulnerabilityFinding, VulnerabilityScan
from app.services import kev, vulnerabilities, vulnerability_jobs

router = APIRouter()


@router.post("/scan")
def run_scan(background: bool = False, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    if background:
        job = vulnerability_jobs.queue(db, user.org_id, actor_of(user))
        response = vulnerability_jobs.out(job)
        vulnerability_jobs.dispatch()
        return response
    try:
        result = vulnerabilities.scan(db, user.org_id)
    except Exception as exc:  # noqa: BLE001 - surface an unreachable OSV as a clear error
        raise HTTPException(status_code=502, detail=f"vulnerability database unavailable: {type(exc).__name__}") from exc
    record = emit(db, "vulnerability.scan.completed", result, actor_of(user), {"org_id": user.org_id}, {"reason": "match installed software to OSV"})
    return {**result, "proof_id": record.id}


@router.get("/scans/{job_id}")
def scan_job(job_id: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    row = db.query(VulnerabilityScan).filter(VulnerabilityScan.id == job_id, VulnerabilityScan.org_id == user.org_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="scan not found")
    return vulnerability_jobs.out(row)


@router.get("")
def list_findings(status: str = Query("open", pattern="^(open|resolved|all)$"), severity: str | None = Query(None, max_length=20),
        device_id: int | None = None, exploited_only: bool = False, limit: int = Query(2000, ge=1, le=2000),
        offset: int = Query(0, ge=0), db: Session = Depends(get_db), user=Depends(get_current_user)):
    known = kev.catalog()
    finding = VulnerabilityFinding
    metadata = db.query(finding.id, finding.device_id, finding.status, finding.severity, finding.package, finding.vuln_id, finding.aliases).filter(
        finding.org_id == user.org_id)
    counts = dict.fromkeys(vulnerabilities.SEVERITIES + ["known_exploited"], 0)
    affected_devices = set()
    matches = []
    for row in metadata.yield_per(500):
        exploited = kev.match(row.vuln_id, json.loads(row.aliases or "[]"), known)
        if row.status == "open":
            counts[row.severity if row.severity in counts else "unknown"] += 1
            counts["known_exploited"] += bool(exploited)
            affected_devices.add(row.device_id)
        if ((status == "all" or row.status == status) and (not severity or row.severity == severity)
                and (not device_id or row.device_id == device_id) and (not exploited_only or exploited)):
            # Apply scope and ordering to every match before taking a page.
            order = (not bool(exploited), vulnerabilities._RANK.get(row.severity, 9), row.package, row.vuln_id, row.id)
            matches.append((order, row.id, exploited))
    matches.sort(key=lambda match: match[0])
    page = matches[offset:offset + limit]
    ranked_ids = [finding_id for _, finding_id, _ in page]
    page_exploited = {finding_id: exploited for _, finding_id, exploited in page}
    by_id = {row.id: row for row in db.query(finding).filter(finding.org_id == user.org_id, finding.id.in_(ranked_ids))} if ranked_ids else {}
    rows = [by_id[finding_id] for finding_id in ranked_ids if finding_id in by_id]
    hosts = {d.id: d.hostname for d in db.query(Device).filter(Device.org_id == user.org_id).all()}
    open_patches = {(p.device_id, p.name) for p in db.query(Patch).filter(Patch.org_id == user.org_id, Patch.status.in_(["pending", "failed"])).all()}
    latest = db.query(ProofRecord).filter(ProofRecord.org_id == user.org_id, ProofRecord.what == "vulnerability.scan.completed").order_by(ProofRecord.created_at.desc()).first()
    last_scan = None
    if latest:
        try:
            last_scan = json.loads(base64.urlsafe_b64decode(latest.canonical_bytes))["payload"]
            last_scan["proof_id"] = latest.id
        except (ValueError, KeyError, TypeError):
            pass
    latest_job = db.query(VulnerabilityScan).filter(VulnerabilityScan.org_id == user.org_id).order_by(VulnerabilityScan.created_at.desc()).first()
    return {"counts": counts, "findings_total": len(matches), "affected_endpoints": len(affected_devices),
        "last_scan": last_scan, "scan_job": vulnerability_jobs.out(latest_job) if latest_job else None, "total_endpoints": len(hosts), "kev_catalog": kev.version() or None, "kev_available": bool(known), "findings": [{"id": r.id, "device_id": r.device_id, "hostname": hosts.get(r.device_id, "?"),
        "package": r.package, "version": r.version, "ecosystem": r.ecosystem, "vuln_id": r.vuln_id, "aliases": json.loads(r.aliases or "[]"),
        "summary": r.summary, "severity": r.severity, "fixed_version": r.fixed_version, "status": r.status,
        "patch_pending": (r.device_id, r.package) in open_patches, "known_exploited": page_exploited[r.id],
        "first_seen": r.first_seen, "last_seen": r.last_seen} for r in rows]}
