from __future__ import annotations

import datetime as dt
import hmac
import secrets
from urllib.parse import quote

import jwt

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from onelogin.saml2.auth import OneLogin_Saml2_Auth
from onelogin.saml2.idp_metadata_parser import OneLogin_Saml2_IdPMetadataParser
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, create_access_token, get_current_user
from app.models.models import SsoConfig, User
from app.schemas.schemas import SsoConfigIn, SsoConfigOut
from app.services import google_sso

settings = get_settings()
router = APIRouter()


def _saml_settings_dict() -> dict:
    """Build python3-saml settings from SP config + the Okta/IdP metadata URL."""
    if not settings.saml_idp_metadata_url:
        raise ValueError("SAML_IDP_METADATA_URL not configured")
    idp_data = OneLogin_Saml2_IdPMetadataParser.parse_remote(settings.saml_idp_metadata_url)
    return {
        "strict": True,
        "debug": False,
        "sp": {
            "entityId": settings.saml_entity_id,
            "assertionConsumerService": {
                "url": settings.saml_acs_url,
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
            },
            "NameIDFormat": "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress",
        },
        "idp": idp_data.get("idp", {}),
    }


def _scope(user, org_id: int) -> None:
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")


@router.get("/config", response_model=SsoConfigOut)
def get_config(org_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, org_id)
    c = db.query(SsoConfig).filter(SsoConfig.org_id == org_id).first()
    if not c:
        c = SsoConfig(org_id=org_id)
        db.add(c)
        db.commit()
        db.refresh(c)
    return c


@router.post("/config", response_model=SsoConfigOut)
def upsert_config(org_id: int, payload: SsoConfigIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    from app.services.plans import require

    require(db, user.org_id, "sso")
    _scope(user, org_id)
    if user.role != "admin":  # whoever controls single sign-on controls who can sign in
        raise HTTPException(status_code=403, detail="only an administrator can change single sign-on")
    c = db.query(SsoConfig).filter(SsoConfig.org_id == org_id).first()
    if not c:
        c = SsoConfig(org_id=org_id)
        db.add(c)
    c.provider = payload.provider
    c.entity_id = payload.entity_id
    c.metadata_url = payload.metadata_url
    c.enabled = payload.enabled
    db.commit()
    db.refresh(c)
    emit(db, "sso.config.updated", {"org_id": org_id, "provider": c.provider, "enabled": c.enabled}, actor_of(user), {"org_id": org_id}, {"reason": "SSO/SAML config"})
    return c


@router.get("/sp-metadata")
def sp_metadata():
    """Service-provider metadata (ProofOS as the SP). Point your IdP here or paste this XML."""
    entity_id = settings.saml_entity_id
    acs = settings.saml_acs_url
    xml = f"""<?xml version="1.0"?>
<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata" entityID="{entity_id}">
  <md:SPSSODescriptor protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">
    <md:AssertionConsumerService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" Location="{acs}" index="0" isDefault="true"/>
  </md:SPSSODescriptor>
</md:EntityDescriptor>"""
    return Response(content=xml, media_type="application/xml")


@router.post("/acs")
async def acs(request: Request, db: Session = Depends(get_db)):
    """SAML Assertion Consumer Service — validates the Okta/IdP response (python3-saml)."""
    if not settings.saml_idp_metadata_url:
        raise HTTPException(status_code=400, detail="SAML not configured — set SAML_IDP_METADATA_URL (Okta IdP metadata URL)")
    form = await request.form()
    req = {
        "http_host": request.headers.get("host", ""),
        "script_name": "/v1/sso/acs",
        "server_port": request.url.port or (443 if request.url.scheme == "https" else 80),
        "https": "on" if request.url.scheme == "https" else "off",
        "post_data": dict(form),
    }
    try:
        auth = OneLogin_Saml2_Auth(req, _saml_settings_dict())
        auth.process_response()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"SAML validation failed: {e}")
    if not auth.is_authenticated():
        raise HTTPException(status_code=401, detail="SAML response not authenticated")

    email = auth.get_nameid()
    attrs = auth.get_attributes()
    if not email and attrs.get("email"):
        email = attrs["email"][0]
    if not email:
        raise HTTPException(status_code=401, detail="no email in SAML assertion")

    user = db.query(User).filter(User.email == email).first()
    if not user:
        raise HTTPException(status_code=403, detail=f"No ProofOS user for {email} — ask an admin to create it first")
    cfg = db.query(SsoConfig).filter(SsoConfig.org_id == user.org_id).first()
    if cfg is not None and not cfg.enabled:
        raise HTTPException(status_code=403, detail="Single sign-on is turned off for this workspace")
    token = create_access_token(str(user.id), {"email": user.email, "role": user.role, "org_id": user.org_id, "auth_method": "saml"})
    emit(db, "auth.saml_sso", {"email": email, "nameid": auth.get_nameid()}, actor_of(user), {"org_id": user.org_id}, {"reason": "SAML SSO login"})
    if settings.web_url:
        return RedirectResponse(f"{settings.web_url.rstrip('/')}/app?sso_token={token}")
    return {"access_token": token, "token_type": "bearer", "user": {"id": user.id, "email": user.email, "role": user.role, "org_id": user.org_id}}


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
    token = create_access_token(str(user.id), {"email": user.email, "role": user.role, "org_id": user.org_id, "auth_method": "google"})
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
        r = RedirectResponse(f"{settings.web_url.rstrip('/')}/app#sso_error={quote(message)}")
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
    token = create_access_token(str(user.id), {"email": user.email, "role": user.role, "org_id": user.org_id, "auth_method": "google"})
    return {"access_token": token, "org": result["org"], "user": result["user"]}
