"""Ending a person's access. Their history (time, approvals, signed records) stays; every way in is closed.

Sign-in tokens carry the session number they were issued under. Raising it ends every session at once, on every worker.
"""
from __future__ import annotations

import datetime as dt
import logging
import secrets

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.proof import emit
from app.core.security import hash_password
from app.models.models import AccessGrant, OnCallShift, Org, PushDevice, RemoteSession, ScimGroupMember, Ticket, User, WebPushSubscription
from app.services import passkeys

log = logging.getLogger("proofos.people")
REMOVED_DOMAIN = "removed.invalid"  # .invalid can never receive mail (RFC 2606)
CLOSED_TICKETS = ("resolved", "closed")


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def end_sessions(target: User) -> None:
    """Every sign-in issued so far stops working. The caller commits."""
    target.session_epoch = (target.session_epoch or 0) + 1


def end_privileges(db: Session, target: User, who: dict, by: str) -> list[str]:
    """Take back approved or waiting access and close remote sessions the person opened. Returns notes for the administrator."""
    from app.services import meshcentral, remote_support

    notes = []
    grants = db.query(AccessGrant).filter(AccessGrant.org_id == target.org_id, AccessGrant.requester_id == target.id,
                                          AccessGrant.status.in_(("pending", "approved"))).all()
    for g in grants:
        g.status = "revoked"
    if grants:
        notes.append(f"{len(grants)} temporary access approval(s) taken back.")
    db.commit()
    open_sessions = db.query(RemoteSession).filter(RemoteSession.org_id == target.org_id, RemoteSession.status == "active",
                                                   RemoteSession.opened_by == target.email).all()
    closed = 0
    for s in open_sessions:
        try:
            remote_support.end(db, s, who, by, "the person's access was ended")
            closed += 1
        except meshcentral.MeshError as exc:
            log.warning("remote session %s could not be closed: %s", s.id, exc)
            s.expires_at = _now()  # the sweep retries expired links until they are gone
            db.commit()
            notes.append(f"Remote session {s.id} could not be closed yet; ProofOS keeps trying.")
    if closed:
        notes.append(f"{closed} open remote session(s) closed.")
    return notes


def end_duties(db: Session, target: User) -> list[str]:
    """Stop alerts reaching the person: phone and browser notifications, on-call shifts and the escalation email."""
    notes, now = [], _now()
    db.query(WebPushSubscription).filter(WebPushSubscription.user_id == target.id).delete(synchronize_session=False)
    db.query(PushDevice).filter(PushDevice.user_id == target.id).delete(synchronize_session=False)
    shifts = db.query(OnCallShift).filter(OnCallShift.org_id == target.org_id, OnCallShift.user_id == target.id, OnCallShift.ends_at > now)
    count = shifts.count()
    if count:
        shifts.filter(OnCallShift.starts_at > now).delete(synchronize_session=False)
        shifts.update({OnCallShift.ends_at: now}, synchronize_session=False)
        notes.append(f"{count} on-call shift(s) ended. Put someone else on call.")
    org = db.get(Org, target.org_id)
    if org.escalate_email and org.escalate_email.lower() == target.email.lower():
        org.escalate_email = ""
        notes.append("They received escalated alerts. Choose a new escalation email.")
    db.commit()
    return notes


def deactivate(db: Session, target: User, who: dict, by: str, reason: str = "administrator turned the account off") -> list[str]:
    target.disabled_at = target.disabled_at or _now()
    end_sessions(target)
    db.commit()  # the way in closes first; the clean-up below may talk to other systems
    notes = end_privileges(db, target, who, by) + end_duties(db, target)
    emit(db, "user.deactivated", {"id": target.id, "email": target.email}, who, {"org_id": target.org_id}, {"reason": reason})
    return notes


def activate(db: Session, target: User, who: dict, reason: str = "administrator turned the account back on") -> None:
    target.disabled_at = None
    db.commit()
    emit(db, "user.reactivated", {"id": target.id, "email": target.email}, who, {"org_id": target.org_id}, {"reason": reason})


def change_role(db: Session, target: User, role: str, who: dict, by: str, reason: str = "administrator changed the role") -> list[str]:
    before, target.role = target.role, role
    end_sessions(target)
    db.commit()
    notes = end_privileges(db, target, who, by)
    emit(db, "user.role.changed", {"id": target.id, "email": target.email, "from": before, "to": role}, who, {"org_id": target.org_id},
         {"reason": reason})
    return notes


def remove(db: Session, target: User, who: dict, by: str) -> list[str]:
    """Permanent. The row stays because time entries, changes and approvals point to it; the sign-in details do not."""
    email = target.email
    target.disabled_at = target.disabled_at or _now()
    target.removed_at = _now()
    end_sessions(target)
    db.commit()
    notes = end_privileges(db, target, who, by) + end_duties(db, target)
    tickets = db.query(Ticket).filter(Ticket.org_id == target.org_id, func.lower(Ticket.assignee) == email.lower(),
                                      Ticket.status.notin_(CLOSED_TICKETS)).all()
    for t in tickets:
        t.assignee = ""
    if tickets:
        notes.append(f"{len(tickets)} open ticket(s) are now unassigned.")
    if target.scim_state in ("active", "off"):
        notes.append("Remove them at your identity provider too, or it may add them again.")
    passkeys.remove_all(db, target.id)
    db.query(ScimGroupMember).filter(ScimGroupMember.user_id == target.id).delete(synchronize_session=False)
    target.scim_state = target.scim_external_id = target.display_name = target.given_name = target.family_name = ""
    target.role_from_groups = False
    target.email = f"removed-{target.id}@{REMOVED_DOMAIN}"  # frees the address for a new account
    target.hashed_password = hash_password(secrets.token_urlsafe(32))
    target.totp_enabled, target.totp_secret_enc, target.totp_recovery, target.totp_last_step = False, "", "[]", 0
    db.commit()
    emit(db, "user.removed", {"id": target.id, "email": email, "role": target.role}, who, {"org_id": target.org_id}, {"reason": "administrator removed the person"})
    return notes
