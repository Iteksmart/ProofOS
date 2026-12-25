from __future__ import annotations

import json

import logging
import secrets as _secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.proof import emit
from app.core.workspace import whole_platform
from app.core.security import (
    SlidingWindowLimiter,
    actor_of,
    decode_token,
    get_current_user,
    hash_password,
    rate_limit_password_reset,
    rate_limit_login,
    user_token,
    verify_password_reset_token,
    verify_password,
)
from app.models.models import Org, User
from app.schemas.schemas import (
    LoginIn,
    OrgCreate,
    OrgRename,
    OrgOut,
    PasswordChangeIn,
    PasswordResetConfirmIn,
    PasswordResetRequestIn,
    TokenOut,
    UserCreate,
    UserOut,
    WorkspaceBootstrap,
)

settings = get_settings()
from app.services import passkeys, people, saml, totp, vault

TURNED_OFF = "This account is turned off. Ask your administrator."

router = APIRouter()


def _default_plan() -> str:
    from app.services.plans import default_plan

    return default_plan()
log = logging.getLogger(__name__)


def _user_out(u: User) -> dict:
    return {"id": u.id, "org_id": u.org_id, "email": u.email, "role": u.role, "disabled_at": u.disabled_at,
            "display_name": u.display_name, "scim_state": u.scim_state, "role_from_groups": u.role_from_groups}


@router.post("/orgs", response_model=OrgOut, status_code=201)
def create_org(payload: OrgCreate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Authenticated self-service org creation. Existing names return 409 to prevent enumeration."""
    name = payload.name.strip()
    if len(name) < 2:
        raise HTTPException(status_code=422, detail="workspace name must contain at least 2 characters")
    with whole_platform(db):
        existing = db.query(Org.id).filter(func.lower(Org.name) == name.lower()).first()
    if existing:
        raise HTTPException(status_code=409, detail="workspace name is already in use")
    org = Org(name=name, plan=_default_plan())
    with whole_platform(db):  # the new workspace is not the caller's own
        db.add(org)
        db.commit()
        db.refresh(org)
        emit(
            db,
            "org.created",
            {"name": org.name, "id": org.id},
            actor_of(user),
            {"org_id": org.id},
            {"reason": "org register"},
        )
    return org


@router.get("/orgs/{org_id}", response_model=OrgOut)
def get_org(org_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    org = db.query(Org).filter(Org.id == org_id).first()
    if not org:
        raise HTTPException(status_code=404, detail="org not found")
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")
    return org


@router.patch("/orgs/{org_id}", response_model=OrgOut)
def rename_org(payload: OrgRename, org_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="admin only")
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")
    org = db.query(Org).filter(Org.id == org_id).first()
    if not org:
        raise HTTPException(status_code=404, detail="org not found")
    name = payload.name.strip()
    with whole_platform(db):
        existing = db.query(Org.id).filter(func.lower(Org.name) == name.lower(), Org.id != org_id).first()
    if existing:
        raise HTTPException(status_code=409, detail="workspace name is already in use")
    old_name = org.name
    org.name = name
    emit(
        db,
        "org.renamed",
        {"old_name": old_name, "new_name": name, "id": org.id},
        actor_of(user),
        {"org_id": org.id},
        {"reason": "workspace renamed"},
    )
    db.commit()
    db.refresh(org)
    return org


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(payload: UserCreate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Admin/manager creates users in their own org only."""
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    if user.org_id != payload.org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")
    email = str(payload.email).strip().lower()
    with whole_platform(db):
        taken = db.query(User.id).filter(func.lower(User.email) == email).first()
    if taken:
        raise HTTPException(status_code=400, detail="email exists")
    org = db.query(Org).filter(Org.id == payload.org_id).first()
    if not org:
        raise HTTPException(status_code=404, detail="org not found")
    if payload.role not in {"admin", "manager", "engineer", "auditor", "viewer"}:
        raise HTTPException(status_code=400, detail=f"invalid role: {payload.role}")
    if payload.role == "admin" and user.role != "admin":
        raise HTTPException(status_code=403, detail="Only an admin can add another admin.")
    new_user = User(
        org_id=payload.org_id,
        email=email,
        hashed_password=hash_password(payload.password),
        role=payload.role,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    emit(
        db,
        "user.created",
        {"email": new_user.email, "id": new_user.id, "role": new_user.role},
        actor_of(user),
        {"org_id": new_user.org_id},
        {"reason": "user register"},
    )
    return _user_out(new_user)


@router.post("/login", response_model=TokenOut)
def login(payload: LoginIn, db: Session = Depends(get_db), _rl: None = Depends(rate_limit_login)):
    email = str(payload.email).strip().lower()
    user = db.query(User).filter(func.lower(User.email) == email).first()
    if not user or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="bad credentials")
    if user.disabled_at is not None:
        raise HTTPException(status_code=403, detail=TURNED_OFF)
    if saml.must_use(db, user):
        raise HTTPException(status_code=403, detail="Your workspace signs in with single sign-on. Choose Continue with single sign-on.")
    if user.totp_enabled:
        _second_factor(db, user, payload.code)
    token = user_token(user, "password")
    emit(
        db,
        "auth.login",
        {"email": user.email, "id": user.id},
        actor_of(user),
        {"org_id": user.org_id},
        {"reason": "login"},
    )
    return {"access_token": token, "token_type": "bearer"}


@router.post("/password")
def change_password(payload: PasswordChangeIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Allow verified SSO/first-run sessions to set a local password; password sessions must re-authenticate."""
    authorization = request.headers.get("authorization", "")
    access_token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else authorization.strip()
    try:
        auth_method = decode_token(access_token).get("auth_method", "password")
    except Exception:
        auth_method = "password"
    if auth_method not in {"google", "saml", "bootstrap"}:
        if not payload.current_password or not verify_password(payload.current_password, user.hashed_password):
            raise HTTPException(status_code=400, detail="current password is incorrect")
    user.hashed_password = hash_password(payload.new_password)
    people.end_sessions(user)
    db.commit()
    emit(db, "auth.password.changed", {"user_id": user.id}, actor_of(user), {"org_id": user.org_id}, {"reason": "user changed password"})
    # Every other device is signed out; this one goes on with a new token.
    return {"ok": True, "detail": "password updated", "access_token": user_token(user, auth_method)}


@router.get("/me", response_model=UserOut)
def me(user=Depends(get_current_user)):
    return _user_out(user)


@router.get("/users", response_model=list[UserOut])
def list_users(org_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")
    return db.query(User).filter(User.org_id == org_id, User.removed_at.is_(None)).order_by(User.id.asc()).all()


# ------------------------------------------------------------------ changing and ending a colleague's access
class RoleIn(BaseModel):
    role: str = Field(pattern="^(admin|manager|engineer|auditor|viewer)$")


def _colleague(db: Session, user: User, user_id: int) -> User:
    """The person to change, for an admin of the same workspace. Changes in one workspace run one at a time, so two
    admins cannot turn each other off and leave nobody in charge."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="admin only")
    db.query(Org).filter(Org.id == user.org_id).with_for_update().one()
    db.refresh(user)
    if user.role != "admin" or user.disabled_at is not None:
        raise HTTPException(status_code=403, detail="admin only")
    target = db.query(User).filter(User.id == user_id, User.org_id == user.org_id, User.removed_at.is_(None)).first()
    if target is None:
        raise HTTPException(status_code=404, detail="user not found")
    if target.id == user.id:
        raise HTTPException(status_code=400, detail="You cannot change your own access. Ask another admin.")
    return target


@router.patch("/users/{user_id}/role")
def set_role(user_id: int, payload: RoleIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    target = _colleague(db, user, user_id)
    if target.role_from_groups:
        raise HTTPException(status_code=409, detail="Their role comes from a group at your identity provider. Change the group there, or its role under Provisioning.")
    notes = [] if target.role == payload.role else people.change_role(db, target, payload.role, actor_of(user), user.email)
    return {**_user_out(target), "notes": notes}


@router.post("/users/{user_id}/deactivate")
def deactivate_user(user_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Turn the account off at once. It can be turned back on."""
    target = _colleague(db, user, user_id)
    notes = [] if target.disabled_at else people.deactivate(db, target, actor_of(user), user.email)
    return {**_user_out(target), "notes": notes}


@router.post("/users/{user_id}/activate")
def activate_user(user_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    target = _colleague(db, user, user_id)
    if target.disabled_at and target.scim_state == "off":
        raise HTTPException(status_code=409, detail="Your identity provider turned this person off. Turn them on there.")
    if target.disabled_at:
        if target.scim_state in ("deleted", "gone"):  # no longer known to the identity provider: managed by hand from now on
            target.scim_state = ""
        people.activate(db, target, actor_of(user))
    return {**_user_out(target), "notes": []}


@router.post("/users/{user_id}/end-sessions")
def end_user_sessions(user_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Sign a colleague out everywhere, for example after a lost laptop. They can sign in again."""
    target = _colleague(db, user, user_id)
    people.end_sessions(target)
    db.commit()
    notes = people.end_privileges(db, target, actor_of(user), user.email)
    emit(db, "user.sessions.ended", {"id": target.id, "email": target.email}, actor_of(user), {"org_id": user.org_id}, {"reason": "signed out everywhere by an administrator"})
    return {**_user_out(target), "notes": notes}


@router.delete("/users/{user_id}")
def remove_user(user_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Permanent: closes every way in and frees the email address. Their work history stays."""
    target = _colleague(db, user, user_id)
    return {"removed": target.id, "notes": people.remove(db, target, actor_of(user), user.email)}


@router.post("/bootstrap", response_model=dict, status_code=201)
def bootstrap(payload: WorkspaceBootstrap, db: Session = Depends(get_db)):
    """Create a new workspace once; never issue an existing tenant's admin token."""
    if not settings.allow_bootstrap:
        raise HTTPException(status_code=403, detail="workspace setup is disabled")
    name = payload.name.strip()
    if len(name) < 2:
        raise HTTPException(status_code=422, detail="workspace name must contain at least 2 characters")
    # Workspace names are labels, not identities: two companies may both be "Acme IT". The admin email is unique.
    if payload.email and db.query(User).filter(func.lower(User.email) == str(payload.email).lower()).first():
        raise HTTPException(status_code=409, detail="That email already has a ProofOS account. Sign in instead, or use another email.")

    # A home starts on the free tier; its device limit is in services/plans.py.
    org = Org(name=name, kind=payload.kind, plan="community" if payload.kind == "home" else _default_plan())
    db.add(org)
    db.flush()
    # Random one-time password is returned only for this newly-created workspace.
    initial_password = payload.password or _secrets.token_urlsafe(24)
    admin_email = str(payload.email) if payload.email else f"admin-{org.id}@proofos.dev"
    user = User(org_id=org.id, email=admin_email, hashed_password=hash_password(initial_password), role="admin")
    db.add(user)
    db.flush()
    emit(
        db,
        "org.created",
        {"name": org.name, "id": org.id},
        {"actor_id": "bootstrap", "actor_type": "system"},
        {"org_id": org.id},
        {"reason": "first-run workspace setup"},
    )
    emit(
        db,
        "user.created",
        {"email": user.email, "id": user.id, "role": user.role},
        {"actor_id": "bootstrap", "actor_type": "system"},
        {"org_id": org.id},
        {"reason": "first-run workspace administrator"},
    )
    db.commit()
    db.refresh(org)
    db.refresh(user)
    try:
        from app.services import sales

        sales.link_signup(db, org, user.email)  # a lead who signs up becomes a customer; their sales emails stop
    except Exception:  # noqa: BLE001 - sign-up must never fail because of sales bookkeeping
        db.rollback()
    token = user_token(user, "bootstrap")
    result: dict = {"org": {"id": org.id, "name": org.name}, "user": _user_out(user), "access_token": token}
    if not payload.password:
        result["initial_password"] = initial_password  # returned once; UI must show it immediately
    return result


@router.post("/password/reset-request")
def request_password_reset(
    payload: PasswordResetRequestIn,
    db: Session = Depends(get_db),
    _rl: None = Depends(rate_limit_password_reset),
):
    from app.services.password_reset import email_delivery_configured, send_password_reset_email

    if not email_delivery_configured():
        raise HTTPException(status_code=503, detail="Password reset email is unavailable until SMTP is configured.")
    user = db.query(User).filter(func.lower(User.email) == str(payload.email).lower()).first()
    if user and user.disabled_at is None:
        try:
            send_password_reset_email(user)
        except Exception:
            # Keep the response identical for known and unknown addresses.
            log.exception("Password reset email delivery failed")
    return {"detail": "If an account matches that email, a password reset link will be sent."}


@router.post("/password/reset")
def reset_password(
    payload: PasswordResetConfirmIn,
    db: Session = Depends(get_db),
    _rl: None = Depends(rate_limit_password_reset),
):
    from jwt import PyJWTError
    from app.core.security import decode_token

    try:
        claims = decode_token(payload.token)
    except PyJWTError:
        raise HTTPException(status_code=400, detail="Password reset link is invalid or expired.")
    if claims.get("purpose") != "password_reset" or not str(claims.get("sub", "")).isdigit():
        raise HTTPException(status_code=400, detail="Password reset link is invalid or expired.")
    user = db.query(User).filter(User.id == int(claims["sub"])).first()
    if not user or user.disabled_at is not None or not verify_password_reset_token(payload.token, user):
        raise HTTPException(status_code=400, detail="Password reset link is invalid or expired.")

    user.hashed_password = hash_password(payload.new_password)
    people.end_sessions(user)
    emit(
        db,
        "auth.password.reset",
        {"user_id": user.id},
        {"actor_id": "password-reset", "actor_type": "system"},
        {"org_id": user.org_id},
        {"reason": "password reset via email"},
    )
    db.commit()
    return {"ok": True, "detail": "Password updated. You can now sign in."}


# ------------------------------------------------------------------ authenticator app (multi-factor sign-in)
mfa_limiter = SlidingWindowLimiter(8, 300)


class MfaEnableIn(BaseModel):
    password: str = Field(max_length=200)
    code: str = Field(max_length=20)


def _second_factor(db: Session, user: User, code: str) -> None:
    """Called only after the password was right. Accepts a current authenticator code or an unused recovery code."""
    code = code.strip().replace(" ", "")
    if not code:
        raise HTTPException(status_code=401, detail="mfa_required")
    if not mfa_limiter.allow(f"user:{user.id}"):
        raise HTTPException(status_code=429, detail="too many codes tried; wait a few minutes")
    step = totp.match(vault.decrypt(user.totp_secret_enc), code, user.totp_last_step)
    if step is not None:
        user.totp_last_step = step
        db.commit()
        return
    left = json.loads(user.totp_recovery or "[]")
    if totp.digest(code) in left:
        left.remove(totp.digest(code))
        user.totp_recovery = json.dumps(left)
        db.commit()
        emit(db, "auth.mfa.recovery_used", {"user_id": user.id, "codes_left": len(left)}, actor_of(user), {"org_id": user.org_id}, {"reason": "recovery code sign-in"})
        return
    raise HTTPException(status_code=401, detail="mfa_invalid")


@router.get("/mfa")
def mfa_status(request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    org = db.get(Org, user.org_id)
    claims = decode_token(request.headers.get("authorization", "")[7:].strip())
    must = bool(org.require_mfa) and not user.totp_enabled and claims.get("auth_method", "password") == "password"
    return {"enabled": bool(user.totp_enabled), "required": bool(org.require_mfa), "must_enrol": must, "recovery_codes_left": len(json.loads(user.totp_recovery or "[]"))}


@router.get("/mfa/coverage")
def mfa_coverage(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Who in the workspace has multi-factor sign-in on, for the people who decide whether to require it."""
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    rows = db.query(User.email, User.totp_enabled).filter(User.org_id == user.org_id, User.disabled_at.is_(None)).order_by(User.email).all()
    return [{"email": email, "enabled": bool(on)} for email, on in rows]


class MfaRequireIn(BaseModel):
    required: bool


@router.post("/mfa/require")
def mfa_require(payload: MfaRequireIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Require it for every password sign-in in this workspace. Applies to open sessions too."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="admin only")
    if payload.required and not user.totp_enabled:
        raise HTTPException(status_code=409, detail="turn it on for your own account first, so you are not locked out")
    org = db.get(Org, user.org_id)
    org.require_mfa = payload.required
    db.commit()
    emit(db, "auth.mfa.requirement", {"required": payload.required}, actor_of(user), {"org_id": org.id}, {"reason": "workspace sign-in policy"})
    return {"required": org.require_mfa}


@router.post("/mfa/setup")
def mfa_setup(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """A new secret for the authenticator app. Nothing changes at sign-in until a code from it is confirmed."""
    if user.totp_enabled:
        raise HTTPException(status_code=409, detail="already on; turn it off first")
    secret = totp.new_secret()
    user.totp_secret_enc = vault.encrypt(secret)
    db.commit()
    return {"secret": secret, "uri": totp.uri(secret, user.email)}


@router.post("/mfa/enable")
def mfa_enable(payload: MfaEnableIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.totp_enabled or not user.totp_secret_enc:
        raise HTTPException(status_code=409, detail="start the setup first")
    if not verify_password(payload.password, user.hashed_password):
        raise HTTPException(status_code=400, detail="password is incorrect")
    step = totp.match(vault.decrypt(user.totp_secret_enc), payload.code.strip().replace(" ", ""), 0)
    if step is None:
        raise HTTPException(status_code=400, detail="that code is not right; check the clock on your phone")
    codes = totp.new_recovery_codes()
    user.totp_enabled, user.totp_last_step, user.totp_recovery = True, step, json.dumps([totp.digest(c) for c in codes])
    db.commit()
    emit(db, "auth.mfa.enabled", {"user_id": user.id}, actor_of(user), {"org_id": user.org_id}, {"reason": "multi-factor sign-in turned on"})
    return {"enabled": True, "recovery_codes": codes}


def _clear_mfa(db: Session, target: User, actor, reason: str) -> None:
    target.totp_enabled, target.totp_secret_enc, target.totp_recovery, target.totp_last_step = False, "", "[]", 0
    db.commit()
    emit(db, "auth.mfa.disabled", {"user_id": target.id}, actor_of(actor), {"org_id": target.org_id}, {"reason": reason})


@router.post("/mfa/disable")
def mfa_disable(payload: MfaEnableIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if not user.totp_enabled:
        return {"enabled": False}
    if db.get(Org, user.org_id).require_mfa:
        raise HTTPException(status_code=409, detail="your workspace requires it")
    if not verify_password(payload.password, user.hashed_password):
        raise HTTPException(status_code=400, detail="password is incorrect")
    try:
        _second_factor(db, user, payload.code)
    except HTTPException as exc:  # 400, not 401: the person is still signed in
        raise HTTPException(status_code=400 if exc.status_code == 401 else exc.status_code, detail="that code is not right") from exc
    _clear_mfa(db, user, user, "turned off by the account holder")
    return {"enabled": False}


@router.post("/users/{user_id}/mfa-reset")
def mfa_reset(user_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """For a lost phone: an administrator turns a colleague's second factor off and removes their passkeys, so they can set both up again."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="admin only")
    target = db.query(User).filter(User.id == user_id, User.org_id == user.org_id, User.removed_at.is_(None)).first()
    if target is None:
        raise HTTPException(status_code=404, detail="user not found")
    if target.id == user.id:
        raise HTTPException(status_code=400, detail="turn your own off with your password and a code")
    removed = passkeys.remove_all(db, target.id)
    _clear_mfa(db, target, user, "reset by an administrator")
    if removed:
        emit(db, "auth.passkey.removed", {"user_id": target.id, "count": removed}, actor_of(user), {"org_id": target.org_id}, {"reason": "reset by an administrator"})
    return {"enabled": False, "notes": [f"{removed} passkey(s) removed."] if removed else []}
