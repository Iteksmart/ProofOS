"""Housekeeping with a signed trail: old terminal recordings, and access grants whose time ran out."""
from __future__ import annotations

import datetime as dt

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import AccessGrant, Org, RemoteSession

_SYSTEM = {"actor_id": "retention", "actor_type": "system"}


def sweep(db: Session, now: dt.datetime | None = None) -> None:
    now = now or dt.datetime.now(dt.timezone.utc)
    for org_id, days in db.query(Org.id, Org.recording_retention_days).filter(Org.recording_retention_days > 0).all():
        rows = db.query(RemoteSession).filter(RemoteSession.org_id == org_id, RemoteSession.transcript != "",
            RemoteSession.ended_at.is_not(None), RemoteSession.ended_at < now - dt.timedelta(days=days)).limit(200).all()
        for s in rows:
            s.transcript = ""
            emit(db, "remote.recording.deleted", {"session_id": s.id, "device_id": s.device_id, "transcript_sha256": s.transcript_sha256,
                 "retention_days": days}, _SYSTEM, {"org_id": org_id, "device_id": s.device_id}, {"reason": "workspace recording retention"})
            db.commit()
    over = db.query(AccessGrant).filter(AccessGrant.status == "approved", AccessGrant.expires_at.is_not(None),
        AccessGrant.expires_at <= now).with_for_update(skip_locked=True).limit(500).all()
    for g in over:
        g.status = "expired"
        emit(db, "privileged.grant.expired", {"grant_id": g.id, "requester_id": g.requester_id, "approver_id": g.approver_id,
             "capability": g.capability, "target_id": g.target_id, "expired_at": str(g.expires_at)}, _SYSTEM,
             {"org_id": g.org_id}, {"reason": "time-limited access ended"})
    db.commit()
