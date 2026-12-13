from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import canonical, decode_canonical, emit, public_key_hex, verify
from app.core.security import actor_of, get_current_user
from app.models.models import Audit, AuditFinding, Org, ProofRecord
from app.schemas.schemas import AuditFindingOut, AuditOut, AuditRunOut
from app.services.audit import create_audit
from app.services.report import build_audit_pdf

router = APIRouter()


def _scope(user, org_id: int) -> None:
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")


def _findings(db: Session, audit_id: int) -> list[AuditFinding]:
    return db.query(AuditFinding).filter(AuditFinding.audit_id == audit_id).order_by(AuditFinding.id.asc()).all()


def _ai_summary(db: Session, org_id: int, findings: list[AuditFinding]) -> str | None:
    try:
        from app.services.llm import get_llm_client

        client = get_llm_client(org_id)
        if client and client.is_configured():
            titles = [f.title for f in findings[:10]]
            return client.chat(
                [{"role": "user", "content": f"Write a 2-3 sentence executive summary of these audit findings for an IT client: {titles}"}]
            )
    except Exception:
        pass
    return None


@router.post("/run", response_model=AuditRunOut, status_code=201)
def run(db: Session = Depends(get_db), user=Depends(get_current_user), org_id: int = 0, kind: str = "full"):
    org_id = org_id or user.org_id
    _scope(user, org_id)
    if kind not in {"security", "compliance", "governance", "full"}:
        raise HTTPException(status_code=400, detail="kind must be security|compliance|governance|full")
    audit = create_audit(db, org_id, kind)
    findings = _findings(db, audit.id)
    finding_data = [AuditFindingOut.model_validate(f).model_dump(mode="json") for f in findings]
    emit(db, "audit.run", {
        "audit_id": audit.id, "kind": kind, "score": audit.score,
        "findings_sha256": hashlib.sha256(canonical(finding_data)).hexdigest(),
    }, actor_of(user), {"org_id": org_id, "audit_id": audit.id}, {"reason": "infrastructure audit"})
    return {"audit": audit, "findings": findings, "score": audit.score}


@router.get("", response_model=list[AuditOut])
def list_audits(org_id: int, limit: int = Query(100, le=500), db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, org_id)
    return db.query(Audit).filter(Audit.org_id == org_id).order_by(Audit.created_at.desc()).limit(limit).all()


@router.get("/{audit_id}")
def get_audit(audit_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    audit = db.query(Audit).filter(Audit.id == audit_id).first()
    if not audit:
        raise HTTPException(status_code=404, detail="audit not found")
    _scope(user, audit.org_id)
    return {"audit": audit, "findings": _findings(db, audit.id)}


@router.get("/{audit_id}/report.pdf")
def report_pdf(audit_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    audit = db.query(Audit).filter(Audit.id == audit_id).first()
    if not audit:
        raise HTTPException(status_code=404, detail="audit not found")
    _scope(user, audit.org_id)
    org = db.query(Org).filter(Org.id == audit.org_id).first()
    findings = _findings(db, audit.id)
    summary = _ai_summary(db, audit.org_id, findings) or audit.summary
    pdf = build_audit_pdf(audit, findings, org.name if org else "Unknown", summary)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="proofos-audit-{audit.id}.pdf"'},
    )


@router.get("/{audit_id}/evidence.json")
def export_evidence(audit_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    result = get_audit(audit_id, db, user)
    receipts = []
    records = db.query(ProofRecord).filter(
        ProofRecord.org_id == user.org_id, ProofRecord.what == "audit.run"
    ).order_by(ProofRecord.created_at, ProofRecord.id).yield_per(100)
    for record in records:
        event = decode_canonical(record) or {}
        if (event.get("payload") or {}).get("audit_id") != audit_id:
            continue
        receipts.append({
            "id": record.id,
            "canonical_bytes": record.canonical_bytes,
            "payload_digest": record.payload_digest,
            "prev_hash": record.prev_hash,
            "signature": record.signature,
            "signing_key_id": record.signing_key_id,
            "verification": verify(record),
        })
    return JSONResponse(
        content={
            "schema_version": 1,
            "workspace_signing_public_key_hex": public_key_hex(),
            "audit": AuditOut.model_validate(result["audit"]).model_dump(mode="json"),
            "findings": [AuditFindingOut.model_validate(f).model_dump(mode="json") for f in result["findings"]],
            "audit_run_receipts": receipts,
        },
        headers={"Content-Disposition": f'attachment; filename="proofos-audit-{audit_id}.json"'},
    )
