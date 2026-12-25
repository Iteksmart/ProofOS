from __future__ import annotations

import datetime as dt
import hmac
import json
import secrets
import uuid
from urllib.parse import quote
from xml.sax.saxutils import quoteattr

import jwt

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.proof import emit
from app.core.security import SlidingWindowLimiter, actor_of, get_current_user, user_token
from app.models.models import Org, SsoConfig, SsoLogin, User
from app.services import google_sso, people, plans, saml

settings = get_settings()
router = APIRouter()


# ------------------------------------------------------------------ SAML: each workspace has its own provider
_SSO_COOKIE = "proofos_sso"
_start_limiter = SlidingWindowLimiter(max_calls=60, window_seconds=300.0)  # an office can share one address
_find_limiter = SlidingWindowLimiter(max_calls=30, window_seconds=300.0)
_reply_limiter = SlidingWindowLimiter(max_calls=120, window_seconds=300.0)
SSO_NOT_FOUND = "Single sign-on is not set up for this address. Use your password or Google, or ask your administrator."


class MetadataIn(BaseModel):
    metadata_url: str = Field(default="", max_length=500)
    metadata_xml: str = Field(default="", max_length=saml.MAX_XML)


class ConnectionChange(BaseModel):
    enabled: bool | None = None
    required: bool | None = None


class FindIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)


def _limit(limiter: SlidingWindowLimiter, request: Request) -> None:
    if not limiter.allow(request.client.host if request.client else "unknown"):
        raise HTTPException(status_code=429, detail="Too many sign-in attempts. Try again in a few minutes.")


def _admin(user=Depends(get_current_user)):
    if user.role != "admin":  # whoever controls single sign-on controls who can sign in
        raise HTTPException(status_code=403, detail="Only an administrator can manage single sign-on.")
    return user


def _connection(db: Session, org_id: int) -> SsoConfig:
    cfg = db.query(SsoConfig).filter(SsoConfig.org_id == org_id).first()
    if cfg is None:
        raise HTTPException(status_code=404, detail="Single sign-on is not set up.")
    return cfg


@router.get("/connection")
def get_connection(db: Session = Depends(get_db), user=Depends(_admin)):
    available = plans.includes(plans.org_plan(db, user.org_id), "sso")
    cfg = db.query(SsoConfig).filter(SsoConfig.org_id == user.org_id).first()
    if cfg is None:
        return {"connected": False, "available": available}
    dates = saml.certificate_dates(json.loads(cfg.certificates))
    return {"connected": True, "available": available, **saml.addresses(cfg), "provider": cfg.entity_id, "metadata_url": cfg.metadata_url,
            "certificate_expires_at": max(dates) if dates else None, "enabled": cfg.enabled, "required": cfg.required, "tested_at": cfg.tested_at,
            "tested_by": cfg.tested_by, "last_used_at": cfg.last_used_at, "problem": cfg.problem, "problem_at": cfg.problem_at}


@router.post("/connection", status_code=201)
def create_connection(db: Session = Depends(get_db), user=Depends(_admin)):
    """Give the workspace its own addresses, which the administrator enters at the provider."""
    plans.require(db, user.org_id, "sso")
    if db.get(Org, user.org_id).kind == "home":
        raise HTTPException(status_code=400, detail="Single sign-on is for business workspaces.")
    if db.query(SsoConfig).filter(SsoConfig.org_id == user.org_id).first() is None:
        db.add(SsoConfig(org_id=user.org_id, key=uuid.uuid4().hex))
        try:
            db.commit()
        except IntegrityError:  # a second click, or another administrator, was first
            db.rollback()
        else:
            emit(db, "sso.setup.started", {}, actor_of(user), {"org_id": user.org_id}, {"reason": "single sign-on"})
    return get_connection(db, user)


@router.put("/connection/provider")
def set_provider(payload: MetadataIn, db: Session = Depends(get_db), user=Depends(_admin)):
    plans.require(db, user.org_id, "sso")
    cfg = _connection(db, user.org_id)
    url, xml = payload.metadata_url.strip(), payload.metadata_xml.strip()
    if bool(url) == bool(xml):
        raise HTTPException(status_code=422, detail="Enter the metadata address, or paste the metadata XML.")
    try:
        changed = saml.save_metadata(db, cfg, url, xml)
    except saml.SsoError as exc:
        raise HTTPException(status_code=422, detail=f"The provider was not saved: {exc}.") from exc
    emit(db, "sso.provider.saved", {"provider": cfg.entity_id, "new_provider": changed}, actor_of(user), {"org_id": user.org_id}, {"reason": "single sign-on"})
    return get_connection(db, user)


@router.post("/connection/test")
def test_connection(db: Session = Depends(get_db), user=Depends(_admin)):
    plans.require(db, user.org_id, "sso")
    cfg = _connection(db, user.org_id)
    if not cfg.entity_id:
        raise HTTPException(status_code=409, detail="Save your provider's metadata first.")
    return {"url": f"/v1/sso/saml/{cfg.key}/login?test={saml.new_test(db, cfg, user)}"}


@router.patch("/connection")
def change_connection(payload: ConnectionChange, db: Session = Depends(get_db), user=Depends(_admin)):
    cfg = _connection(db, user.org_id)
    if payload.enabled or payload.required:
        plans.require(db, user.org_id, "sso")
    before = {"enabled": cfg.enabled, "required": cfg.required}
    if payload.enabled is not None:
        if payload.enabled and cfg.tested_at is None:
            raise HTTPException(status_code=409, detail="Test the sign-in first, so nobody is sent to a provider that does not work.")
        cfg.enabled = payload.enabled
        cfg.required = cfg.required and cfg.enabled
    if payload.required is not None:
        if payload.required and not cfg.enabled:
            raise HTTPException(status_code=409, detail="Turn single sign-on on first.")
        cfg.required = payload.required
    if cfg.required and not before["required"]:  # sessions from a password or Google end too
        for person in db.query(User).filter(User.org_id == user.org_id, User.role != "admin", User.removed_at.is_(None)):
            people.end_sessions(person)
    db.commit()
    emit(db, "sso.changed", {"from": before, "to": {"enabled": cfg.enabled, "required": cfg.required}}, actor_of(user), {"org_id": user.org_id}, {"reason": "single sign-on"})
    return get_connection(db, user)


@router.delete("/connection/problem")
def clear_problem(db: Session = Depends(get_db), user=Depends(_admin)):
    cfg = _connection(db, user.org_id)
    cfg.problem, cfg.problem_at = "", None
    db.commit()
    return {"ok": True}


@router.delete("/connection")
def delete_connection(db: Session = Depends(get_db), user=Depends(_admin)):
    cfg = _connection(db, user.org_id)
    provider = cfg.entity_id
    db.query(SsoLogin).filter(SsoLogin.org_id == user.org_id).delete(synchronize_session=False)
    db.delete(cfg)
    db.commit()
    emit(db, "sso.disconnected", {"provider": provider}, actor_of(user), {"org_id": user.org_id}, {"reason": "single sign-on"})
    return {"connected": False}


@router.post("/saml/find")
def saml_find(payload: FindIn, request: Request, db: Session = Depends(get_db)):
    """Where someone signs in, from their email address. An unknown address gets the same answer as one without single sign-on."""
    _limit(_find_limiter, request)
    cfg = saml.for_email(db, payload.email)
    if cfg is None:
        raise HTTPException(status_code=404, detail=SSO_NOT_FOUND)
    return {"url": f"/v1/sso/saml/{cfg.key}/login"}


@router.get("/saml/finish")
def saml_finish(id: str, request: Request, db: Session = Depends(get_db)):  # noqa: A002
    """The browser comes back here by itself after a reply was accepted. Only the one that started the sign-in gets the session."""
    try:
        login, cfg, user = saml.finish(db, id, request.cookies.get(_SSO_COOKIE, ""))
    except saml.SsoError as exc:
        return _sso_error(str(exc))
    if login.tester_id is not None:
        tester = db.get(User, login.tester_id)
        cfg.tested_at, cfg.tested_by = saml.now(), tester.email if tester else ""
        cfg.problem, cfg.problem_at = "", None
        db.commit()
        emit(db, "sso.tested", {"signed_in_as": user.email}, actor_of(tester or user), {"org_id": cfg.org_id}, {"reason": "single sign-on"})
        return RedirectResponse(f"{saml.base()}/app#sso_test={quote(user.email)}", status_code=303)
    cfg.last_used_at = saml.now()
    db.commit()
    emit(db, "auth.saml_sso", {"email": user.email}, actor_of(user), {"org_id": user.org_id}, {"reason": "SAML sign-in"})
    return RedirectResponse(f"{saml.base()}/app#sso_token={user_token(user, 'saml')}", status_code=303)


@router.get("/saml/{key}/metadata")
def saml_metadata(key: str, db: Session = Depends(get_db)):
    """What the provider needs to know about this workspace. Public by design; it holds no secret."""
    cfg = saml.config_by_key(db, key)
    if cfg is None:
        raise HTTPException(status_code=404, detail="Unknown sign-in address.")
    here = saml.addresses(cfg)
    xml = f"""<?xml version="1.0"?>
<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata" entityID={quoteattr(here["entity_id"])}>
  <md:SPSSODescriptor WantAssertionsSigned="true" protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">
    <md:AssertionConsumerService Binding="{saml.POST}" Location={quoteattr(here["acs_url"])} index="0" isDefault="true"/>
  </md:SPSSODescriptor>
</md:EntityDescriptor>"""
    return Response(content=xml, media_type="application/samlmetadata+xml")


@router.get("/saml/{key}/login")
def saml_login(key: str, request: Request, test: str = "", db: Session = Depends(get_db)):
    """Send the browser to the workspace's provider. Works as a bookmark or a tile."""
    _limit(_start_limiter, request)
    cfg = saml.config_by_key(db, key)
    tester_id = saml.take_test(db, cfg, test) if cfg is not None and test else None
    if tester_id is None and (test or not saml.active(db, cfg)):
        return _sso_error("This test link was already used. Start the test again." if test else "Single sign-on is not turned on for this address.")
    browser = request.cookies.get(_SSO_COOKIE, "")
    browser = browser if len(browser) >= 32 else secrets.token_urlsafe(32)  # keep it, so two tabs can sign in at once
    response = RedirectResponse(saml.start(db, cfg, browser, tester_id), status_code=303)
    response.set_cookie(_SSO_COOKIE, browser, max_age=60 * (saml.LOGIN_MINUTES + saml.FINISH_MINUTES), httponly=True,
                        secure=saml.base().startswith("https://"), samesite="lax", path="/v1/sso/saml")
    return response


@router.post("/saml/{key}/acs")
def saml_reply(key: str, request: Request, db: Session = Depends(get_db), SAMLResponse: str = Form("", max_length=2 * saml.MAX_XML),  # noqa: N803
               RelayState: str = Form("", max_length=2000)):  # noqa: N803
    """The provider's reply, brought by the browser."""
    _limit(_reply_limiter, request)
    cfg = saml.config_by_key(db, key)
    if cfg is None or not cfg.entity_id:
        raise HTTPException(status_code=404, detail="Unknown sign-in address.")
    try:
        if not SAMLResponse:
            raise saml.SsoError("The sign-in reply was empty. Start again.")
        try:
            unasked = not saml.in_response_to(SAMLResponse)
        except saml.SsoError as exc:
            raise saml.SsoError("The sign-in reply could not be read. Start again.") from exc
        if unasked and RelayState != saml.RELAY:
            # Opened from the provider's own app list. Never accept that: anyone could replay one. Ask for a reply of our own
            # instead; the person is already signed in there, so they notice nothing.
            return RedirectResponse(saml.addresses(cfg)["login_url"], status_code=303)
        login = saml.accept(db, cfg, SAMLResponse)
    except saml.SsoError as exc:
        return _sso_error(str(exc))
    # The provider's page sent this request, so our cookie is not in it. The browser brings it on the next step.
    return RedirectResponse(f"{saml.base()}/v1/sso/saml/finish?id={quote(login.id)}", status_code=303)


@router.get("/google")
def google_status():
    return {"configured": google_sso.configured(), "client_id_set": bool(settings.google_client_id)}


_GOOGLE_STATE_COOKIE = "proofos_google_oauth_state"


@router.get("/google/login")
def google_login(request: Request):
    if not google_sso.configured():
        raise HTTPException(status_code=400, detail="Google SSO not configured — set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET")
    state = secrets.token_urlsafe(32)
    response = RedirectResponse(google_sso.build_auth_url(state))
    response.set_cookie(
        _GOOGLE_STATE_COOKIE,
        state,
        max_age=600,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path="/v1/sso/google/callback",
    )
    return response


@router.get("/google/callback")
def google_callback(request: Request, code: str | None = None, state: str | None = None, db: Session = Depends(get_db)):
    if not code:
        raise HTTPException(status_code=400, detail="missing authorization code")
    if not google_sso.configured():
        raise HTTPException(status_code=400, detail="Google SSO not configured")
    # Google redirects to this API endpoint in the same browser. Bind the callback
    # to the login request so a forged callback cannot sign a victim in as another user.
    expected_state = request.cookies.get(_GOOGLE_STATE_COOKIE, "")
    if not state or not expected_state or not hmac.compare_digest(state, expected_state):
        raise HTTPException(status_code=400, detail="invalid or expired Google OAuth state; try signing in again")
    try:
        tokens = google_sso.exchange_code(code)
    except Exception:
        raise HTTPException(status_code=400, detail="failed to exchange authorization code")
    id_token = tokens.get("id_token")
    if not id_token:
        raise HTTPException(status_code=400, detail="no id_token returned")
    try:
        claims = google_sso.verify_id_token(id_token)
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"invalid Google id_token: {e}")

    email = claims.get("email")
    if not email:
        raise HTTPException(status_code=401, detail="no email in Google claims")
    if claims.get("email_verified") is not True:
        raise HTTPException(status_code=401, detail="Google account email is not verified")
    email = email.strip().lower()

    user = db.query(User).filter(User.email == email).first()
    if not user:
        if settings.allow_bootstrap and settings.web_url:
            offer = _signup_offer(email)
            redirect = RedirectResponse(f"{settings.web_url.rstrip('/')}/app#google_signup={offer}&email={quote(email)}")
            redirect.delete_cookie(_GOOGLE_STATE_COOKIE, path="/v1/sso/google/callback")
            return redirect
        return _sso_error(f"There is no ProofOS account for {email}. Ask your administrator to add you.")
    if user.disabled_at is not None:
        return _sso_error("This account is turned off. Ask your administrator.")
    if saml.must_use(db, user):
        return _sso_error("Your workspace signs in with single sign-on. Choose Continue with single sign-on.")
    token = user_token(user, "google")
    emit(db, "auth.google_sso", {"email": email, "sub": claims.get("sub")}, actor_of(user), {"org_id": user.org_id}, {"reason": "Google SSO login"})
    if settings.web_url:
        redirect = RedirectResponse(f"{settings.web_url.rstrip('/')}/app#sso_token={token}")
        redirect.delete_cookie(_GOOGLE_STATE_COOKIE, path="/v1/sso/google/callback")
        return redirect
    return {"access_token": token, "token_type": "bearer", "user": {"id": user.id, "email": user.email, "role": user.role, "org_id": user.org_id}}


SIGNUP_MINUTES = 15


def _signup_offer(email: str) -> str:
    """A short-lived, signed offer to create a workspace for a Google-verified email. Not a login token."""
    now = dt.datetime.now(dt.timezone.utc)
    return jwt.encode({"sub": f"google-signup:{email}", "email": email, "purpose": "google_signup",
                       "iat": now, "exp": now + dt.timedelta(minutes=SIGNUP_MINUTES)}, settings.jwt_secret, algorithm=settings.jwt_algo)


def _sso_error(message: str):
    """Send the person back to the sign-in page with a readable message instead of a JSON error page."""
    if settings.web_url:
        r = RedirectResponse(f"{settings.web_url.rstrip('/')}/app#sso_error={quote(message)}", status_code=303)  # 303: a reply that was posted continues as a GET
        r.delete_cookie(_GOOGLE_STATE_COOKIE, path="/v1/sso/google/callback")
        return r
    raise HTTPException(status_code=403, detail=message)


class GoogleSignupIn(BaseModel):
    signup_token: str = Field(min_length=20, max_length=2000)
    workspace_name: str = Field(min_length=2, max_length=255)
    kind: str = Field(default="business", pattern="^(business|home)$")


@router.post("/google/signup", status_code=201)
def google_signup(payload: GoogleSignupIn, db: Session = Depends(get_db)):
    """Create a workspace for a Google-verified person who had no account, and sign them in (no password needed)."""
    try:
        claims = jwt.decode(payload.signup_token, settings.jwt_secret, algorithms=[settings.jwt_algo])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="This sign-up link has expired. Choose Continue with Google again.")
    if claims.get("purpose") != "google_signup" or not claims.get("email"):
        raise HTTPException(status_code=401, detail="Invalid sign-up link.")
    from app.api.auth import bootstrap
    from app.schemas.schemas import WorkspaceBootstrap

    # The person signs in with Google; the random password is never shown and can be reset by email later.
    result = bootstrap(WorkspaceBootstrap(name=payload.workspace_name, kind=payload.kind, email=claims["email"], password=secrets.token_urlsafe(32)), db)
    user = db.query(User).filter(User.email == claims["email"]).first()
    emit(db, "auth.google_signup", {"email": claims["email"], "org_id": user.org_id}, actor_of(user), {"org_id": user.org_id},
         {"reason": "new workspace created with Google sign-in"})
    token = user_token(user, "google")
    return {"access_token": token, "org": result["org"], "user": result["user"]}
