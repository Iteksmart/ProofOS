from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Approval, Device, Ticket
from app.schemas.schemas import AiAsk, AiSummarise
from app.services.ai import answer_query, propose_action, summarise, triage_ticket

router = APIRouter()


def _scope(user, org_id: int) -> None:
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")


@router.post("/ask")
def ask(payload: AiAsk, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, payload.org_id)
    result = answer_query(db, payload.org_id, payload.query)
    emit(
        db,
        "ai.ask",
        {"query": payload.query[:200], "org_id": payload.org_id},
        actor_of(user),
        {"org_id": payload.org_id},
        {"reason": "copilot query"},
    )
    return {"query": payload.query, **result}


@router.post("/summarise")
def summarise_ep(payload: AiSummarise, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, payload.org_id)
    result = summarise(db, payload.org_id, payload.scope)
    emit(
        db,
        "ai.summarise",
        {"scope": payload.scope, "org_id": payload.org_id},
        actor_of(user),
        {"org_id": payload.org_id},
        {"reason": "copilot summarise"},
    )
    return result


@router.get("/triage/{ticket_id}")
def triage(ticket_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    t = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="ticket not found")
    _scope(user, t.org_id)
    return {"ticket_id": t.id, **triage_ticket(t)}


@router.post("/propose")
def propose(payload: AiAsk, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Propose a remediation action; creates a pending Approval for a human to approve."""
    _scope(user, payload.org_id)
    proposal = propose_action(db, payload.org_id, payload.query)
    if proposal.get("device_id") is None:
        return {"proposed": None, "reason": proposal.get("reason"), "requires_approval": False}

    approval = Approval(
        org_id=payload.org_id,
        requester_kind="ai",
        requester_id="ai",
        kind="command",
        description=proposal["reason"],
        target_type="device",
        target_id=proposal["device_id"],
        payload=json.dumps({"device_id": proposal["device_id"], "body": proposal["command"]}),
    )
    db.add(approval)
    db.commit()
    db.refresh(approval)
    emit(
        db,
        "ai.proposed",
        {"query": payload.query[:200], "approval_id": approval.id, "action": proposal.get("action")},
        actor_of(user),
        {"org_id": payload.org_id},
        {"reason": "AI remediation proposal (awaiting human approval)"},
    )
    return {"proposed": proposal, "approval_id": approval.id, "status": "pending", "requires_approval": True}


@router.get("/security/monitor")
def security_monitor_status(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """24/7 monitoring: whether it is on for this workspace, the latest review in full, and recent history."""
    from app.models.models import SecurityReview
    from app.services import plans, security_monitor

    on = plans.includes(plans.org_plan(db, user.org_id), "security")
    rows = db.query(SecurityReview).filter(SecurityReview.org_id == user.org_id).order_by(SecurityReview.id.desc()).limit(20).all()
    return {"enabled": on, "interval_minutes": security_monitor_interval(), "plan_needed": None if on else "Professional",
            "latest": security_monitor.out(rows[0], full=True) if rows else None, "history": [security_monitor.out(r) for r in rows]}


def security_monitor_interval() -> int:
    import os

    return int(float(os.getenv("PROOFOS_SECURITY_MONITOR_MINUTES", "60")))


class SecurityAssessIn(BaseModel):
    device_id: int | None = Field(default=None, gt=0)


@router.post("/security/assess")
def security_assess(payload: SecurityAssessIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Nemotron reviews posture, vulnerabilities, alerts, patches, exposed services and AD hygiene. Read-only."""
    from app.services import plans, security_ai

    plans.require(db, user.org_id, "security")
    if payload.device_id and not db.query(Device).filter(Device.id == payload.device_id, Device.org_id == user.org_id).first():
        raise HTTPException(status_code=404, detail="device not found")
    if not payload.device_id:
        # A whole-workspace review joins the 24/7 history (and raises alerts for new risks) like a scheduled one.
        from app.services import security_monitor

        row = security_monitor.review(db, user.org_id, trigger="manual", force=True)
        return {"scope": "fleet", "engine": row.engine or None, "model": row.model or None,
                "facts_sha256": row.facts_sha256, "risk_level": row.risk_level, "summary": row.summary,
                "findings": json.loads(row.findings), "new_signals": json.loads(row.new_signals), "review_id": row.id,
                "counts": security_ai.counts(security_ai.gather(db, user.org_id))}  # gathered again: cheap, and the review row stores no counts
    result = security_ai.assess(db, user.org_id, payload.device_id)
    emit(db, "ai.security.assessed", {"scope": result["scope"], "engine": result["engine"], "model": result["model"],
         "risk_level": result["risk_level"], "findings": len(result["findings"]), "facts_sha256": result["facts_sha256"]},
         actor_of(user), {"org_id": user.org_id, "device_id": payload.device_id}, {"reason": "AI security review"})
    return result

