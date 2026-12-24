"""Resource-scoped, expiring authorization for otherwise non-privileged users."""
from datetime import datetime, timezone
import hashlib
import hmac
from fastapi import HTTPException
from app.core.proof import emit
from app.core.security import actor_of
from app.models.models import AccessGrant, User


CAPABILITY_NAMES = {"terminal": "terminal", "desktop": "screen", "files": "file transfer"}


def terminal_approval(db, org_id, user_id, device_id):
    return session_approval(db, org_id, user_id, device_id, "terminal")


def session_approval(db, org_id, user_id, device_id, capability, ticket_id=None):
    """Dual control for interactive access. Terminal, screen and file transfer are approved separately.

    Returns (mode, grant). "approved": a second person approved a live grant. "single_operator": the
    organization has no other admin/manager who could approve, which is recorded in the proof.
    Raises 403 when a second approver exists and no live grant does.
    """
    rows = db.query(AccessGrant).filter(AccessGrant.org_id == org_id, AccessGrant.requester_id == user_id,
        AccessGrant.capability == capability, AccessGrant.target_id == device_id, AccessGrant.status == "approved").all()
    for grant in rows:
        if grant.ticket_id is not None and grant.ticket_id != ticket_id:
            continue
        if grant.expires_at and utc(grant.expires_at) > datetime.now(timezone.utc):
            return "approved", grant
    role = db.query(User.role).filter(User.id == user_id).scalar()
    other = db.query(User.id).filter(User.org_id == org_id, User.disabled_at.is_(None), User.id != user_id, User.role.in_(["admin", "manager"])).first()
    if role in {"admin", "manager"} and not other:
        return "single_operator", None
    raise HTTPException(status_code=403, detail=f"{CAPABILITY_NAMES[capability]} access needs a time-limited grant approved by a second admin or manager")


def grant_is_live(db, grant_id):
    grant = db.get(AccessGrant, grant_id)
    return bool(grant and grant.status == "approved" and grant.expires_at and utc(grant.expires_at) > datetime.now(timezone.utc))


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def authorize(db, user, capability, target_id, command=""):
    if user.role in {"admin", "manager"}:
        return
    grants = db.query(AccessGrant).filter(AccessGrant.org_id == user.org_id, AccessGrant.requester_id == user.id,
        AccessGrant.capability == capability, AccessGrant.target_id == target_id, AccessGrant.status == "approved").all()
    for grant in grants:
        if not grant.expires_at or utc(grant.expires_at) <= datetime.now(timezone.utc):
            continue
        if capability == "device_command" and not hmac.compare_digest(hashlib.sha256(command.encode()).digest(), hashlib.sha256(grant.command.encode()).digest()):
            continue
        emit(db, "privileged.grant.used", {"grant_id": grant.id, "capability": capability, "target_id": target_id}, actor_of(user), {"org_id": user.org_id}, {"reason": grant.reason})
        return
    raise HTTPException(status_code=403, detail="requires admin/manager or an active scoped access grant")
