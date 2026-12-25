"""Issue a month's client report, and let the client read and verify it with a private link and no account."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import canonical, emit, public_key_hex
from app.core.security import SlidingWindowLimiter, actor_of, get_current_user
from app.core.workspace import bind
from app.models.models import ClientReportIssue, Customer, ProofRecord
from app.services import monthly_report

router = APIRouter()
public_router = APIRouter()
limiter = SlidingWindowLimiter(60, 60)
STAFF = {"admin", "manager", "engineer"}


class IssueIn(BaseModel):
    customer_id: int
    month: str = Field(pattern=r"^20\d{2}-(0[1-9]|1[0-2])$")


def _staff(user) -> None:
    if user.role not in STAFF:
        raise HTTPException(status_code=403, detail="staff only")


def _out(row: ClientReportIssue) -> dict:
    return {"id": row.id, "customer_id": row.customer_id, "month": row.month, "created_at": row.created_at,
            "created_by": row.created_by, "revoked": row.revoked, "totals": json.loads(row.content)["totals"]}


def _own(db: Session, issue_id: int, user) -> ClientReportIssue:
    row = db.query(ClientReportIssue).filter(ClientReportIssue.id == issue_id, ClientReportIssue.org_id == user.org_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="report not found")
    return row


@router.get("")
def listing(customer_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _staff(user)
    rows = (db.query(ClientReportIssue).filter(ClientReportIssue.org_id == user.org_id, ClientReportIssue.customer_id == customer_id)
            .order_by(ClientReportIssue.id.desc()).limit(120).all())
    return [_out(r) for r in rows]


@router.post("", status_code=201)
def issue(payload: IssueIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _staff(user)
    customer = db.query(Customer).filter(Customer.id == payload.customer_id, Customer.org_id == user.org_id).first()
    if customer is None:
        raise HTTPException(status_code=404, detail="customer not found")
    if monthly_report.bounds(payload.month)[0] > dt.datetime.now(dt.timezone.utc):
        raise HTTPException(status_code=422, detail="That month has not started yet.")
    content = canonical(monthly_report.build(db, customer, payload.month)).decode()
    token = secrets.token_urlsafe(32)
    row = ClientReportIssue(org_id=user.org_id, customer_id=customer.id, month=payload.month, content=content,
                            token_hash=hashlib.sha256(token.encode()).hexdigest(), created_by=user.email)
    db.add(row)
    db.commit()
    record = emit(db, "client.report.issued", {"report_id": row.id, "month": row.month, "content_sha256": hashlib.sha256(content.encode()).hexdigest()},
                  actor_of(user), {"org_id": user.org_id}, {"reason": "monthly client report"})
    row.proof_id = record.id
    db.commit()
    return {**_out(row), "path": f"/report#{token}"}


@router.post("/{issue_id}/link")
def new_link(issue_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Replace the private link. The previous one stops working."""
    _staff(user)
    row = _own(db, issue_id, user)
    token = secrets.token_urlsafe(32)
    row.token_hash, row.revoked = hashlib.sha256(token.encode()).hexdigest(), False
    db.commit()
    emit(db, "client.report.link_replaced", {"report_id": row.id}, actor_of(user), {"org_id": user.org_id}, {"reason": "new private link"})
    return {**_out(row), "path": f"/report#{token}"}


@router.post("/{issue_id}/revoke")
def revoke(issue_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _staff(user)
    row = _own(db, issue_id, user)
    row.revoked = True
    db.commit()
    emit(db, "client.report.link_revoked", {"report_id": row.id}, actor_of(user), {"org_id": user.org_id}, {"reason": "private link switched off"})
    return _out(row)


def _by_token(request: Request, x_report_token: str = Header(default="", max_length=128), db: Session = Depends(get_db)) -> ClientReportIssue:
    if not limiter.allow(request.client.host if request.client else "?"):
        raise HTTPException(status_code=429, detail="too many requests")
    row = None
    if x_report_token:
        row = db.query(ClientReportIssue).filter(ClientReportIssue.token_hash == hashlib.sha256(x_report_token.encode()).hexdigest()).first()
    if row is None or row.revoked:
        raise HTTPException(status_code=401, detail="This report link is not valid or has been switched off.")
    bind(db, row.org_id)
    return row


@public_router.get("")
def read(response: Response, row: ClientReportIssue = Depends(_by_token)):
    response.headers["Cache-Control"] = "no-store"
    return {"report": json.loads(row.content), "content_sha256": hashlib.sha256(row.content.encode()).hexdigest(), "receipt_id": row.proof_id}


@public_router.get("/evidence")
def evidence(response: Response, row: ClientReportIssue = Depends(_by_token), db: Session = Depends(get_db)):
    """Everything needed to check the report offline: the exact bytes, and the signed receipt that contains their SHA-256."""
    record = db.get(ProofRecord, row.proof_id)
    if record is None:
        raise HTTPException(status_code=409, detail="This report has no signed receipt.")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Disposition"] = f'attachment; filename="report-{row.month}-evidence.json"'
    return {"report_content": row.content, "content_sha256": hashlib.sha256(row.content.encode()).hexdigest(),
            "receipt": {"id": record.id, "canonical_bytes_base64url": record.canonical_bytes, "previous_hash": record.prev_hash,
                        "signature_base64url": record.signature, "signing_key_id": record.signing_key_id},
            "public_key_hex": public_key_hex(),
            "how_to_check": ["SHA-256 of report_content (UTF-8) must equal payload.content_sha256 inside the decoded canonical bytes.",
                             "The Ed25519 signature must verify over: decoded canonical bytes + previous_hash (ASCII).",
                             "Compare public_key_hex with the key your provider publishes, obtained separately from this file."]}
