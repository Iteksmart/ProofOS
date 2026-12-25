from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.core.csv_utils import safe_cell
from app.core.db import get_db
from app.core.proof import decode_canonical, emit, verify, verify_chain
from app.core.security import actor_of, get_current_user
from app.core.workspace import whole_platform
from app.models.models import ProofRecord
from app.schemas.schemas import ProofEmitIn, ProofOut, ProofVerifyOut

router = APIRouter()

FRAMEWORK_DOMAINS: dict[str, dict[str, tuple[str, ...]]] = {
    "soc2": {
        "CC6 Access & Authentication": ("auth.", "user.", "org.", "sso.", "secret.", "access.", "enclave."),
        "CC7 Operations & Monitoring": ("device.", "monitor.", "alert.", "script.", "command.", "patch.", "vuln", "slo."),
        "CC8 Change & Incident Mgmt": ("change.", "ticket.", "automation.", "approval."),
        "C1/A1 Evidence & Anchors": ("proof.", "audit.", "anchor.", "recovery."),
    },
    "iso27001": {
        "A.5/A.8 Access & Secrets": ("auth.", "user.", "org.", "sso.", "secret.", "access.", "enclave."),
        "A.8 Endpoint & Vuln Mgmt": ("device.", "patch.", "vuln", "script.", "command."),
        "A.5/A.8 Incident & Change": ("ticket.", "alert.", "monitor.", "change.", "automation.", "approval."),
        "A.5.33 Audit & Integrity": ("proof.", "audit.", "anchor.", "recovery."),
    },
}


def _framework_prefixes(framework: str) -> tuple[str, ...]:
    domains = FRAMEWORK_DOMAINS.get(framework)
    if not domains:
        return ()
    return tuple(p for prefixes in domains.values() for p in prefixes)


def _framework_counts(recs: list[ProofRecord]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for fw, domains in FRAMEWORK_DOMAINS.items():
        out[fw] = {
            domain: sum(1 for r in recs if r.what.startswith(prefixes))
            for domain, prefixes in domains.items()
        }
    return out


@router.get("", response_model=list[ProofOut])
def list_proofs(limit: int = Query(100, le=500), db: Session = Depends(get_db), user=Depends(get_current_user)):
    # Org-scoped: a tenant can only see its own receipts.
    return db.query(ProofRecord).filter(ProofRecord.org_id == user.org_id).order_by(ProofRecord.created_at.desc()).limit(limit).all()


@router.get("/count")
def count_proofs(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return {"total_records": db.query(ProofRecord.id).filter(ProofRecord.org_id == user.org_id).count()}


@router.get("/chain")
def chain(db: Session = Depends(get_db), user=Depends(get_current_user)):
    # The embedded ledger is one global chain. Verify the latest 500 links using
    # all records, then return only counts and broken IDs belonging to this tenant.
    with whole_platform(db):
        recs = list(reversed(db.query(ProofRecord).order_by(ProofRecord.created_at.desc()).limit(500).all()))
    result = verify_chain(recs)
    own_ids = {rec.id for rec in recs if rec.org_id == user.org_id}
    broken_own = [rid for rid in result["broken_ids"] if rid in own_ids]
    result["count"] = len(own_ids)
    result["broken_ids"] = broken_own
    result["chain_ok"] = len(broken_own) == 0
    return result


@router.get("/verify/{rid}", response_model=ProofVerifyOut)
def verify_proof(rid: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    rec = db.query(ProofRecord).filter(ProofRecord.id == rid).first()
    if not rec:
        raise HTTPException(status_code=404, detail="receipt not found")
    if rec.org_id != user.org_id:
        raise HTTPException(status_code=403, detail="receipt not in your org")
    return verify(rec)


@router.get("/public/{rid}")
def public_verify(rid: str, db: Session = Depends(get_db)):
    """Public, login-free check of one receipt for auditors.

    Returns only the verdict: whether the record's hash and signature recompute and
    whether it links to the record before it. No payload, people, devices or
    organisation are revealed, so the id alone is not a way to read anything.
    """
    rec = db.query(ProofRecord).filter(ProofRecord.id == rid[:64]).first()
    if not rec:
        raise HTTPException(status_code=404, detail="receipt not found")
    res = verify(rec)
    prev = None
    if rec.prev_hash and rec.prev_hash != "0" * 64:
        prev = db.query(ProofRecord.id).filter(ProofRecord.payload_digest == rec.prev_hash).first() is not None
    checks = res.get("checks", {})
    return {
        "id": rec.id,
        "kind": rec.what.split(".")[0],
        "recorded_at": rec.created_at.isoformat() if rec.created_at else "",
        "hash_matches": checks.get("hash_matches_canonical"),
        "signature_valid": checks.get("signature_valid"),
        "links_to_previous_record": prev,
        "signing_key_id": rec.signing_key_id,
        "key_trust": "self-attested; pin the published public key to verify independently",
        "verified": bool(res.get("verified")),
    }


@router.get("/export")
def export_proofs(
    fmt: Literal["csv", "json"] = "csv",
    framework: Literal["all", "soc2", "iso27001"] = "all",
    what: str | None = Query(None, max_length=120),
    days: int | None = Query(None, ge=1, le=3650),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """Export org proof records for audit/compliance (SOC2/ISO evidence)."""
    q = db.query(ProofRecord).filter(ProofRecord.org_id == user.org_id)
    if days is not None:
        since = datetime.now(timezone.utc) - timedelta(days=days)
        q = q.filter(ProofRecord.created_at >= since)
    recs = q.order_by(ProofRecord.created_at.asc()).all()
    prefixes = _framework_prefixes(framework)
    needle = (what or "").strip().lower()
    rows = []
    for r in recs:
        if prefixes and not r.what.startswith(prefixes):
            continue
        if needle and needle not in r.what.lower():
            continue
        body = decode_canonical(r) or {}
        rows.append(
            {
                "id": r.id,
                "what": r.what,
                "when": body.get("when", ""),
                "who": json.dumps(body.get("who", {})),
                "where": json.dumps(body.get("where", {})),
                "why": json.dumps(body.get("why", {})),
                "payload_digest": r.payload_digest,
                "prev_hash": r.prev_hash,
                "signature": r.signature,
                "signing_key_id": r.signing_key_id,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
        )
    if fmt == "json":
        return {"count": len(rows), "framework": framework, "records": rows}
    fieldnames = ["id", "what", "when", "who", "where", "why", "payload_digest", "prev_hash", "signature", "signing_key_id", "created_at"]
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=fieldnames)
    w.writeheader()
    for row in rows:
        w.writerow({k: safe_cell(v) for k, v in row.items()})
    return Response(
        content="\ufeff" + buf.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="proofos-proof-{user.org_id}-{framework}.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/report")
def compliance_report(db: Session = Depends(get_db), user=Depends(get_current_user)):
    # Select the report's receipts first so a concurrent append cannot increase the
    # reported count after the link check. Stream just the global linkage columns.
    recs = db.query(ProofRecord).filter(ProofRecord.org_id == user.org_id).all()
    own_ids = {r.id for r in recs}
    with whole_platform(db):
        ledger = (db.query(ProofRecord.id, ProofRecord.prev_hash, ProofRecord.payload_digest)
                  .order_by(ProofRecord.created_at.asc(), ProofRecord.id.asc()).yield_per(500))
        previous_digest = "0" * 64
        broken_own = []
        for receipt in ledger:
            if receipt.prev_hash != previous_digest and receipt.id in own_ids:
                broken_own.append(receipt.id)
            previous_digest = receipt.payload_digest
    verified = invalid = unchecked = 0
    for r in recs:
        sig = verify(r)["checks"]["signature_valid"]
        if sig is True:
            verified += 1
        elif sig is False:
            invalid += 1
        else:
            unchecked += 1
    return {
        "org_id": user.org_id,
        "checked_at": datetime.now(timezone.utc),
        "total_records": len(recs),
        "chain_ok": len(broken_own) == 0,
        "broken_ids": broken_own,
        "signature_verified": verified,
        "signature_invalid": invalid,
        "signature_unchecked": unchecked,
        "frameworks": _framework_counts(recs),
        "framework_prefixes": {fw: list(_framework_prefixes(fw)) for fw in FRAMEWORK_DOMAINS},
        "key_trust": "self-attested (embedded in receipt) — not pinned to a CA/KMS",
        "note": "Every workspace receipt's link is checked in global ledger order. Independent signature verification requires pinning the signing public key.",
    }


@router.post("/anchor/{rid}")
def anchor_proof(rid: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Seal a receipt with an OpenTimestamps-style commitment (local; full Bitcoin submit is roadmap)."""
    rec = db.query(ProofRecord).filter(ProofRecord.id == rid).first()
    if not rec:
        raise HTTPException(status_code=404, detail="receipt not found")
    if rec.org_id != user.org_id:
        raise HTTPException(status_code=403, detail="receipt not in your org")
    if rec.anchored:
        return {"id": rec.id, "anchored": True, "commitment": rec.anchor_commitment}
    commitment = hashlib.sha256((rec.payload_digest + rec.signature).encode()).hexdigest()
    rec.anchored = True
    rec.anchor_commitment = commitment
    db.commit()
    db.refresh(rec)
    emit(db, "proof.anchored", {"id": rec.id, "commitment": commitment}, actor_of(user), {"org_id": rec.org_id}, {"reason": "timestamp anchor"})
    return {"id": rec.id, "anchored": True, "commitment": commitment}


@router.post("/emit", response_model=ProofOut, status_code=201)
def emit_proof(body: ProofEmitIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "manager"}:  # a hand-written record is signed like any other evidence
        raise HTTPException(status_code=403, detail="admin/manager only")
    where = {**(body.where or {}), "org_id": user.org_id}  # nobody signs into another workspace's record
    return emit(
        db,
        body.what,
        body.payload,
        body.who or actor_of(user),
        where,
        body.why,
    )


@router.get("/evidence")
def evidence_report(days: int = Query(90, ge=7, le=365), db: Session = Depends(get_db), user=Depends(get_current_user)):
    """A one-file PDF for a cyber-insurance broker or auditor, with links anyone can check."""
    if user.role not in {"admin", "manager", "auditor"}:
        raise HTTPException(status_code=403, detail="admin, manager and auditor only")
    from app.core.config import get_settings
    from app.services import evidence

    content = evidence.pdf(evidence.build(db, user.org_id, days), get_settings().web_url.rstrip("/"))
    return Response(content=content, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="proofos-evidence-report.pdf"', "Cache-Control": "no-store"})
